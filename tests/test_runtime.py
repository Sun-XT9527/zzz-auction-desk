import asyncio
import threading
import time
import sqlite3
import json
from pathlib import Path
import pytest
from auction import runtime
from auction.replay import settings
from auction.state import compact
from auction.cloud import Client
from test_core import BUY
from test_video import frame


def test_live_trace_deduplicates_and_preserves_round(monkeypatch):
    from auction.history import details, games
    from types import SimpleNamespace
    monkeypatch.setattr("auction.replay.Vision", lambda: None)
    pipe = runtime.Pipeline(settings())
    path = Path(".research/mock") / str(time.time_ns()) / "history.sqlite3"
    db = runtime.Journal(path)
    trace = runtime.DecisionTrace(db)
    ob = dict(BUY, round=2, errors=[], spent=0, bounds=[0, 100000])
    scheduler = SimpleNamespace(status="时间不足")
    try:
        for i in range(4):
            pipe.apply(ob, i)
            trace.record(pipe.game, runtime.decision_status(pipe, scheduler), ob)
        assert runtime.decision_status(pipe, None) == "离线"
        for msg in ("已预留两次终拍请求", "请求超时", "已过期", "已暂停"):
            trace.record(pipe.game, msg)
    finally:
        db.close()
    gid, _, kind = games(path)[0]
    assert kind == "live"
    _, body = details(path, gid)
    assert body.count("时间不足") == 1 and "第 2 轮 · 个人线索" in body
    assert "等待连续帧确认" in body and "已暂停" in body and "请求超时" in body
    assert "已预留两次终拍请求" in body and "已过期" in body


def test_replay_cannot_call_cloud_even_if_requested(monkeypatch):
    home = Path(".research/mock") / str(time.time_ns())
    monkeypatch.setenv("LOCALAPPDATA", str(home))

    def no_client(*args):
        pytest.fail("Replay must never create a cloud client")

    def synthetic_frames(path, fps):
        yield 0, object()
        yield .2, object()

    class SyntheticVision:
        def scan(self, frame):
            return dict(BUY, errors=[], spent=0, bounds=[0, 100000])

    monkeypatch.setattr(runtime, "Client", no_client)
    monkeypatch.setattr(runtime, "frames", synthetic_frames)
    monkeypatch.setattr("auction.replay.Vision", SyntheticVision)
    shown = []
    asyncio.run(runtime.run(settings(), "sample.mp4", True, threading.Event(),
                            threading.Event(), shown.append))
    assert shown[-1]["actions"] and shown[-1]["status"] == "离线"
    assert all(frame["result"] is None and frame["tokens"] == 0 for frame in shown)
    db = sqlite3.connect(home / "AuctionDesk/history.sqlite3")
    try:
        rows = db.execute("SELECT kind, data FROM log").fetchall()
    finally:
        db.close()
    assert len(rows) == 1 and rows[0][0] == "replay"
    assert json.loads(rows[0][1])["request"] is True


def test_offline_reason_and_no_invalid_board_update(monkeypatch):
    monkeypatch.setattr("auction.replay.Vision", lambda: None)
    pipe = runtime.Pipeline(settings())
    o = dict(BUY, balance=None, remaining_s=None, obstructed=True, actions=[],
             items=[dict(cells=[1], complete=False)], errors=["互动消息区遮挡"])
    pipe.apply(o, 0)
    event = pipe.apply(o, .2)
    assert "遮挡" in runtime.decision_status(pipe, None)
    assert not pipe.game.items and not pipe.game.key and not event["request"]
    assert not event["state"]["available_actions"]


def test_live_simulated(monkeypatch):
    sent=[]
    img=frame(6)  # Skip before starting a worker if private samples are absent.
    def simulate(cfg,stop,paused,buf):
        while not stop.is_set():
            if not buf.full():
                buf.put((time.monotonic(),img))
            stop.wait(.1)

    async def request(self,payload):
        sent.append(payload)
        await asyncio.sleep(.05)
        return compact(dict(decision="buy_clue",target=3,confidence="medium",reason="测试",risk="测试")),100

    home=Path(".research/mock")/str(time.time_ns())
    monkeypatch.setenv("LOCALAPPDATA",str(home))
    monkeypatch.setattr(runtime,"capture",simulate)
    monkeypatch.setattr(runtime,"region",lambda t:(0,0,1920,1080))
    monkeypatch.setattr(Client,"ask",request)
    stop=threading.Event()
    shown=[]
    def update(d):
        if d.get("result"):
            shown.append(d)
            stop.set()

    asyncio.run(asyncio.wait_for(runtime.run(settings(),None,True,stop,threading.Event(),update),12))
    assert len(sent)==1 and shown[0]["result"]["target"]==3
    db=sqlite3.connect(home/"AuctionDesk/history.sqlite3")
    rows=db.execute("SELECT data FROM log WHERE kind='cloud'").fetchall()
    db.close()
    assert len(rows)==1 and json.loads(rows[0][0])["tokens"]==100
    assert shown[0]["advice_id"]==json.loads(rows[0][0])["advice_id"]
    assert "ocr" not in rows[0][0] and "image" not in rows[0][0]
