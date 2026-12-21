"""Decision lifetime through short OCR gaps and confirmed state changes."""
import asyncio
from copy import deepcopy

import httpx
import pytest

from auction.cloud import Scheduler
from auction.replay import Pipeline, settings
from auction.state import compact
from test_core import BUY, FINAL, SKIP
from test_deadlines import Clock


TILE=dict(pos=[0,0],cells=[0,1,2,12,13,14],w=3,h=2,complete=True,q="B",cat=None)
FRAME=dict(BUY,round=2,items=[TILE],errors=[],spent=4000,bounds=[1200000,5000000],
           balance=3700000,remaining_s=26)
GAP=dict(phase="unknown",errors=[],actions=[])


class Scene:
    def __init__(self,monkeypatch,**cfg):
        monkeypatch.setattr("auction.replay.Vision",lambda:None)
        self.pipe=Pipeline(dict(settings(),**cfg))
        self.game=self.pipe.game
        self.initial_id=self.game.g["game_id"]
        self.clock=Clock()
        self.scheduler=Scheduler(self,self.clock)
        self.gate=asyncio.Event()
        self.failure=None

    async def ask(self,payload):
        await self.gate.wait()
        if self.failure=="invalid":
            return "{}",41
        if self.failure=="timeout":
            raise httpx.ReadTimeout("simulated")
        if payload["game_state"]["phase"]=="final":
            return compact(dict(SKIP,decision="pass")),20
        target=2 if payload["game_state"]["game_id"]==self.initial_id else 3
        return compact(dict(SKIP,decision="buy_clue",target=target)),20

    def frame(self,t,frame=FRAME):
        self.clock.at=100+t
        self.pipe.apply(deepcopy(frame),self.clock())
        self.scheduler.tick(self.game,self.clock())

    async def finish(self):
        self.gate.set()
        await asyncio.gather(*self.scheduler.tasks)


def test_second_round_known_tile_reappears(monkeypatch):
    async def run():
        x=Scene(monkeypatch)
        x.game.merge_board([TILE])
        for t in (0,.2):
            x.frame(t,dict(FRAME,items=[]))
        key=x.game.key
        await asyncio.sleep(0)
        for t in (1.64,1.84):
            x.frame(t,dict(FRAME,remaining_s=25))
            assert x.game.key==key
        await x.finish()
        for t in range(3,20):
            x.frame(t,dict(FRAME,items=[] if t%2 else [TILE],remaining_s=26-t))
            assert x.game.latest["target"]==2
        assert x.scheduler.requests==1
    asyncio.run(run())


@pytest.mark.parametrize("change",["same","purchase","round","clue","tile","pause","new_game"])
def test_response_during_gap(monkeypatch,change):
    async def run():
        x=Scene(monkeypatch,max_requests=1)
        x.frame(0)
        x.frame(.2)
        await asyncio.sleep(0)
        x.frame(1,GAP)
        x.gate.set()
        await asyncio.sleep(0)
        assert not x.game.latest and not x.scheduler.events
        after={"same":{},"pause":{},"purchase":dict(balance=3697000,actions=[]),
               "round":dict(round=3),"new_game":dict(new_game=True),
               "clue":dict(clues=[dict(text="新线索",source="buy")]),
               "tile":dict(items=[dict(TILE,cat="战术装备")])}[change]
        if change=="pause":
            x.scheduler.suspend(x.game)
        for t in (1.2,1.4):
            x.frame(t,dict(FRAME,**after))
        await x.finish()
        if change=="new_game":
            assert x.game.latest["target"]==3
        else:
            assert bool(x.game.latest)==(change=="same")
        old,=[e for e in x.scheduler.events if e["payload"]["game_state"]["game_id"]==x.initial_id]
        assert old["status"]==("已返回" if change=="same" else "已过期")
    asyncio.run(run())


@pytest.mark.parametrize("failure,limit,seconds,count",[
    ("invalid",15,20,2),("timeout",15,20,2),("invalid",1,20,1),("invalid",15,3,1)])
def test_single_bounded_retry(monkeypatch,failure,limit,seconds,count):
    async def run():
        x=Scene(monkeypatch,max_requests=limit)
        x.failure=failure
        x.frame(0)
        x.frame(.2)
        await x.finish()
        for t in (1,2,3,4):
            x.frame(t,dict(FRAME,remaining_s=seconds))
            await x.finish()
        assert x.scheduler.requests==count
        assert [e["reissued"] for e in x.scheduler.events]==[False,True][:count]
        assert not x.game.latest
    asyncio.run(run())


def test_recover_after_gap_too_long(monkeypatch):
    async def run():
        x=Scene(monkeypatch)
        x.frame(0)
        x.frame(.2)
        await asyncio.sleep(0)
        x.frame(.6,GAP)
        x.frame(2.5,GAP)
        await x.finish()
        assert not x.game.latest
        x.frame(3)
        x.frame(3.2)
        await x.finish()
        assert x.game.latest and x.scheduler.requests==2
    asyncio.run(run())


def test_bid_change_drops_prior_result(monkeypatch):
    async def run():
        x=Scene(monkeypatch,max_requests=1)
        f=dict(FINAL,errors=[],spent=3000,bounds=[1,2000000])
        x.frame(0,f)
        x.frame(.2,f)
        await asyncio.sleep(0)
        for t in (1,1.2):
            x.frame(t,dict(f,bids=[500000,0,0,0]))
        await x.finish()
        assert not x.game.latest and x.scheduler.events[0]["status"]=="已过期"
    asyncio.run(run())
