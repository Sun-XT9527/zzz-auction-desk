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
    assert "ocr" not in rows[0][0] and "image" not in rows[0][0]
