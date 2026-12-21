import asyncio
import pytest
from auction.state import Game,compact
from auction.cloud import Scheduler,validate,instructions
from auction.catalog import clue
from auction.replay import Pipeline,settings
from auction.history import rank_rows
from auction.hud import lines
from test_core import BUY,FINAL,SKIP
from test_deadlines import Clock


def auction(cost=2600,ids=(1,2,3),**overrides):
    obs=dict(BUY,phase="clue_bid",balance=1000000,spent=3000,bounds=[1,100000],errors=[],
             actions=[dict(action="bid_clue",id=i,text=f"线索{i}",cost=cost if i==1 else 1800) for i in ids]
                     +[dict(action="skip")])
    return dict(obs,**overrides)


def ranking(values=(18000,8200,0)):
    return dict(SKIP,decision="rank_clues",
                ranking=[dict(id=i,expected=v) for i,v in zip([2,1,3],values)])


@pytest.mark.parametrize("values",[(10000,5000,2300),(9000,0,0),(18000,8200,0),(0,0,0)])
def test_optional_clues(values):
    g=Game(settings())
    g.update(auction())
    assert "rank_clues" in instructions(g.payload())
    result=validate(compact(ranking(values)),g.payload())
    rows=rank_rows(result,g.options)
    assert [i for i,*_ in rows]==[2,1,3]
    assert [s=="不拍" for *_,s in rows]==[v==0 for v in values]
    head,_,main,note,active=lines(dict(g=g.g,result=result,ttl=2,actions=g.options),1)
    assert active and ("全部不拍" in head)==(not any(values))
    assert all(f"#{i}" in main for i in (1,2,3))


@pytest.mark.parametrize("bad",[SKIP,ranking((1,2)),ranking((-1,2,3)),ranking((1000001,2,3)),
                                dict(ranking(),ranking=[{"id":1,"expected":2000}]*3),
                                dict(ranking(),target=1),dict(ranking(),clue_bid=dict(recommended=1,maximum=2))])
def test_invalid_rank(bad):
    g=Game(settings())
    g.update(auction())
    with pytest.raises(ValueError):
        validate(compact(bad),g.payload())


def test_price_race_and_overtime(monkeypatch):
    monkeypatch.setattr("auction.replay.Vision",lambda:None)
    async def test():
        gate=asyncio.Event()
        class Mock:
            async def ask(self,payload):
                await gate.wait()
                return compact(ranking()),1
        p=Pipeline(settings())
        g=p.game
        clock=Clock()
        s=Scheduler(Mock(),clock)
        def push(elapsed,o):
            clock.at=100+elapsed
            p.apply(o,clock())
            s.tick(g,clock())
        push(0,auction())
        push(.2,auction(5200))
        await asyncio.sleep(0)
        assert s.requests==1
        push(1,auction(10400))
        gate.set()
        await asyncio.gather(*s.tasks)
        assert g.latest and rank_rows(g.latest,g.options)[1][-1]=="超价"
        for sec in range(11,45):
            push(sec,auction(10400+sec*100,ids=(1,),remaining_s=5))
            assert s.requests==1 and g.latest
        assert [r[-1] for r in rank_rows(g.latest,g.options)]==["不可拍","超价","不拍"]
        push(46,dict(FINAL,errors=[]))
        assert not g.latest
    asyncio.run(test())


def test_rank_invalidated_by_changed_clue_or_round():
    g=Game(settings())
    g.update(auction())
    key=g.key
    o=auction()
    o["actions"][0]["text"]="其他内容"
    g.update(o)
    assert g.key!=key
    g.update(auction(round=2))
    assert g.key!=key


def test_broken_clue_cannot_poison_later_rounds():
    g=Game(settings())
    text="珠宝饰品类藏品的平均单件价值为23,"
    g.update(dict(phase="public",round=2,clues=[clue(text,"public",2)]))
    assert not g.known and g.unread
    g.update(auction(round=2))
    assert g.key and g.ranking and text not in compact(g.payload())
    g.update(dict(BUY,round=4))
    assert g.key and not g.errors
    g.update(dict(phase="history",clues=[clue(text+"414.29。","history",None)]))
    assert not g.unread and list(g.known.values())[0]["value"]==23414.29
    g.update(dict(phase="early",initiator=4))
    g.update(FINAL)
    assert g.key and not g.errors and g.g["initiator"]==4


def test_final_reserve(monkeypatch):
    async def test():
        class Mock:
            async def ask(self,payload):
                return compact(dict(SKIP,decision="pass")),1
        g=Game(settings())
        s=Scheduler(Mock(),Clock())
        g.update(BUY)
        s._reset(g.g["game_id"])
        s.requests=13
        s.tick(g,100)
        assert not s.tasks
        g.update(FINAL)
        s.tick(g,100)
        await asyncio.gather(*s.tasks)
        assert g.latest and s.requests==14
    asyncio.run(test())
