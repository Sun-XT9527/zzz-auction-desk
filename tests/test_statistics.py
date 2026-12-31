import asyncio
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from auction.cloud import Client, Scheduler
from auction.history import History, details
from auction.replay import Journal, settings
from auction.state import Game, compact
from auction.statistics import Match, matches
from test_core import BUY, SKIP


def test_real_only_and_partial_settlement():
    path=Path(".research/test-stats")/uuid4().hex/"data.sqlite3"
    assert matches(path)==[] and not path.exists()
    j=Journal(path)
    def save(gid,profit,value,kind="live"):
        s=dict(self_profit=profit,value=value)
        j.save(gid,1,kind,dict(observation=dict(phase="settlement",settlement=s),
                               state=dict(game_state=dict(settlement=s))))
    try:
        save("a",None,100)
        save("a",10,200)
        save("a",10,200)
        save("b",None,300)
        save("c",0,400)
        save("d",-5,500)
        save("e",5,600)
        save("e",7,600)
        save("r",1000,900,"replay")
        j.save("a",2,"cloud",dict(model="qwen3.8-flash",tokens=1000,attempts=2))
        j.save("r",3,"cloud",dict(tokens=100))
    finally:
        j.close()
    rows=matches(path)
    assert [r.profit for r in rows]==[10,None,0,-5,None]
    assert sum(r.tokens for r in rows)==1000
    assert (rows[0].attempts,rows[0].unpriced)==(2,1)
    assert rows[0].low==pytest.approx(.0001) and rows[0].high==pytest.approx(.0027)
    assert "读数冲突" in details(path,"a")[1]
    app=QApplication.instance() or QApplication([])
    h=History(None,path)
    h.show()
    app.processEvents()
    v=h.overview
    assert v.chart.points==[0,10,10,5]
    assert [label.text() for label in v.values]==["+5","+2","33.3%","3 / 5"]
    v.rows=[Match(profits={x}) for x in range(15)]
    v.scope.setCurrentIndex(1)
    assert v.chart.points[-1]==sum(range(5,15))
    h.refresh()
    assert len(v.rows)==5 and h.picker.count()==6
    h.grab()
    h.close()


def test_usage_and_beijing_estimate(monkeypatch):
    async def run():
        monkeypatch.setenv("MOCK_KEY","fake")
        async def respond(request):
            return httpx.Response(200,json=dict(choices=[dict(message=dict(content=compact(SKIP)))],
                usage=dict(prompt_tokens=800,completion_tokens=200,total_tokens=1000,
                           prompt_tokens_details=dict(cached_tokens=300))))
        cfg=dict(settings(),key_env="MOCK_KEY",model="qwen3.8-flash",
                 endpoint="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions")
        game=Game(cfg)
        game.update(BUY)
        scheduler=Scheduler(Client(cfg,httpx.MockTransport(respond)))
        scheduler.tick(game,scheduler.now())
        await asyncio.gather(*scheduler.tasks)
        event=scheduler.events[0]
        await scheduler.close()
        assert scheduler.tokens==event["tokens"]==1000 and event["beijing"]
        m=Match()
        m.charge(1,True,1000,event["model"],True,event["input_tokens"],event["output_tokens"],event["cached_tokens"])
        assert m.low==m.high==pytest.approx(.00097)
        m.charge(1,False,1000,"other",False,None,None,None)
        assert m.unpriced==1 and m.high==pytest.approx(.00097)
    asyncio.run(run())
