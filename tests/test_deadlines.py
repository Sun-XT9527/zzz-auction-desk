import asyncio
import httpx
import pytest
from pydantic import ValidationError

from auction.cloud import Client, Scheduler, validate
from auction.config import Settings,settings
from auction.state import Game, compact
from test_core import BUY,FINAL,SKIP


@pytest.mark.parametrize("changes",[
    {"fps":0},{"fps":11},{"room":"富豪场","entry_fee":50000},{"timeout":-1},
    {"reserve":-1},{"min_request_seconds":12},{"max_requests":-1},
    {"endpoint":"http://example.com/api"},{"endpoint":"https://example.com/api?key=unsafe"},
    {"endpoint":"https://" + "u:p" + "@example.com/chat"},{"max_connect_retries":3}
])
def test_config(changes):
    with pytest.raises(ValidationError):
        Settings(**dict(settings(),**changes))


class Clock:
    def __init__(self):
        self.at=100.

    def __call__(self):
        return self.at


def simulated(monkeypatch,respond,**overrides):
    monkeypatch.setenv("UNIT_KEY","unit")
    cfg=dict(settings(),key_env="UNIT_KEY",**overrides)
    g=Game(cfg)
    s=Scheduler(Client(cfg,httpx.MockTransport(respond)),Clock())
    return g,s


def ok():
    return httpx.Response(200,json={"choices":[{"message":{"content":compact(SKIP)}}],"usage":{"total_tokens":7}})


def test_never_extend(monkeypatch):
    async def run():
        g,s=simulated(monkeypatch,lambda req:ok())
        g.update(dict(BUY,remaining_s=6))
        s.tick(g,100)
        await asyncio.gather(*s.tasks)
        assert g.latest and s.deadline==104.5
        s.now.at=101
        g.update(dict(BUY,remaining_s=20))
        s.tick(g,101)
        assert g.latest and s.deadline==104.5
        s.now.at=104.6
        s.tick(g,104.6)
        assert g.latest is None and s.requests==1
        g.update(dict(BUY,round=2))
        s.tick(g,104.6)
        await asyncio.gather(*s.tasks)
        assert g.latest and s.deadline>105 and s.requests==2
        await s.close()
    asyncio.run(run())


def test_shrinking_window(monkeypatch):
    async def run():
        release=asyncio.Event()
        async def wait(req):
            await release.wait()
            return ok()
        g,s=simulated(monkeypatch,wait)
        g.update(BUY)
        s.tick(g,100)
        await asyncio.sleep(0)
        g.update(dict(BUY,remaining_s=1))
        s.tick(g,100.2)
        release.set()
        await asyncio.gather(*s.tasks)
        assert not g.latest and s.events[0]["status"]=="已过期"
        await s.close()
    asyncio.run(run())


@pytest.mark.parametrize("retries,limit,expected",[(0,10,1),(1,1,1),(1,2,2)])
def test_retry_budget(monkeypatch,retries,limit,expected):
    async def run():
        calls=[]
        def respond(req):
            calls.append(1)
            if len(calls)==1:
                raise httpx.ConnectError("unit")
            return ok()
        g,s=simulated(monkeypatch,respond,max_connect_retries=retries,max_requests=limit)
        g.update(BUY)
        s.tick(g,100)
        await asyncio.gather(*s.tasks)
        assert s.requests==len(calls)==expected
        assert bool(g.latest)==(expected==2)
        await s.close()
    asyncio.run(run())


def test_insufficient_time_and_budget(monkeypatch):
    async def run():
        g,s=simulated(monkeypatch,lambda req:ok(),max_requests=0)
        g.update(dict(BUY,remaining_s=3))
        s.tick(g,100)
        assert s.status=="时间不足" and not s.tasks
        g.update(dict(BUY,round=2))
        s.tick(g,100)
        assert s.status=="已达本局请求上限" and not s.tasks
        await s.close()
    asyncio.run(run())


def test_ranking_reversal():
    g=Game(settings())
    g.update(FINAL)
    g.update(dict(FINAL,bids=[0,0,0,0],attempts=4))
    assert not g.key and g.errors and g.history==[FINAL["bids"]]
    g.update(FINAL)
    assert g.key and not g.errors
    g.update(dict(FINAL,attempts=5))
    assert not g.key


def test_maximum_must_be_legal_tick():
    g=Game(settings())
    g.update(dict(FINAL,balance=1000000))
    invalid=dict(SKIP,decision="bid_lot",
                 valuation=dict(conservative=0,expected=800000,optimistic=1000000),
                 lot_bid=dict(initial=500000,recommended=500000,maximum=670000))
    with pytest.raises(ValueError,match="加价幅度"):
        validate(compact(invalid),g.payload())


def test_pause_discards_pending_response(monkeypatch):
    async def run():
        gate=asyncio.Event()
        async def respond(req):
            await gate.wait()
            return ok()
        g,s=simulated(monkeypatch,respond)
        g.update(BUY)
        s.tick(g,100)
        await asyncio.sleep(0)
        s.suspend(g)
        g.update(BUY)
        s.tick(g,101)
        gate.set()
        await asyncio.gather(*s.tasks)
        assert not g.latest and s.events[0]["status"]=="已过期"
        g.update(dict(BUY,new_game=True))
        s.tick(g,102)
        await asyncio.gather(*s.tasks)
        assert g.latest and s.tokens==7 and s.requests==1
        await s.close()
    asyncio.run(run())

def test_history_overlay_keeps_decision_key():
    game=Game(settings())
    game.update(BUY)
    key=game.key
    phase=game.g["phase_id"]
    game.update({"phase":"history","clues":[]})
    assert not game.key and not game.payload()["available_actions"]
    game.update(dict(BUY,remaining_s=12))
    assert game.key==key and game.g["phase_id"]==phase
    game.update({"phase":"history","clues":[{"text":"已揭示珠宝饰品","source":"history"}]})
    game.update(dict(BUY,remaining_s=10))
    assert game.key!=key and game.g["phase_id"]==phase


def test_four_rounds_reset(monkeypatch):
    async def run():
        def respond(req):
            import json
            p=json.loads(json.loads(req.content)["messages"][1]["content"])
            decision="pass" if p["game_state"]["phase"]=="final" else "skip"
            return httpx.Response(200,json={"choices":[{"message":{"content":compact(dict(SKIP,decision=decision))}}]})
        g,s=simulated(monkeypatch,respond)
        for rnd in range(1,5):
            for phase in ["buy","public","clue_bid"]:
                obs=dict(BUY,phase=phase,round=rnd)
                if phase=="public":
                    obs.update(actions=[],clues=[dict(text=f"线索{rnd}",source="public")])
                if phase=="clue_bid":
                    obs.update(actions=[dict(action="bid_clue",id=1,cost=1400),dict(action="skip")])
                for sec in [15,14,13]:
                    g.update(dict(obs,remaining_s=sec))
                    s.tick(g,s.now())
                    await asyncio.gather(*s.tasks)
                    s.now.at+=1
                assert (g.latest is not None)==(phase!="public")
            assert s.requests==2*rnd
            assert len(g.known)==rnd
        g.update(FINAL)
        s.tick(g,s.now())
        await asyncio.gather(*s.tasks)
        assert s.requests==9 and g.latest["decision"]=="pass" and len(g.known)==4
        g.update(dict(phase="settlement"))
        assert not g.latest and g.settled
        g.update(BUY)
        assert not g.known and not g.previous and not g.history
        s.tick(g,s.now())
        await asyncio.gather(*s.tasks)
        assert s.requests==1 and g.latest["decision"]=="skip"
        await s.close()
    asyncio.run(run())


def test_invalid_final_does_not_poison_next_frame():
    g=Game(settings())
    g.update(dict(FINAL,seat_bids={"1":0,"2":250000}))
    g.update(dict(FINAL,bids=[9500000,0,0,0],errors=["玩家标记不明"]))
    assert not g.key and len(g.history)==1
    g.update(dict(FINAL,seat_bids={"1":500000,"2":0},bids=[500000,0,0,0]))
    assert not g.key and len(g.history)==1
    g.update(dict(FINAL,seat_bids={"1":500000,"2":250000},bids=[500000,250000,0,0]))
    assert g.key and len(g.history)==2
