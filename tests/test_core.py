import asyncio
import json
import httpx
import pytest
from auction.catalog import amount, ROOT, candidates
from auction.cloud import validate, Scheduler, Client, instructions
from auction.state import Game,compact

CFG=json.loads((ROOT/"config/settings.json").read_text("utf8"))
SKIP=dict(decision="skip",confidence="low",reason="等待",risk="未知")
BUY=dict(phase="buy",round=1,remaining_s=15,balance=4000,actions=[
    dict(action="buy_clue",id=i,cost=3000) for i in range(1,4)]+[dict(action="skip")])
FINAL=dict(phase="final",remaining_s=10,balance=500000,bids=[250000,0,0,0],step=250000,
    leading=False,attempts=3,actions=[dict(action="pass"),dict(action="bid_lot")])


def test_catalog():
    assert amount("1.25万")==12500 and amount("1,250,000")==1250000
    assert amount("10,00") is None and amount("3O00") is None
    assert candidates(dict(q="S",cat="收藏纪念",w=3,h=3))["prices"]==[420000,900000,980000,1800000]


def test_persistent():
    g=Game(CFG)
    g.update(dict(BUY,clues=[dict(text="一",source="buy")],items=[dict(cells=[1],complete=False)]))
    assert g.items[1]["w"] is None
    g.update(dict(BUY,round=2,items=[dict(cells=[1,2],q="S",w=2,h=1,complete=True)]))
    assert len(g.items)==len(g.known)==1 and g.items[1]["q"]=="S"
    g.update(dict(phase="early",initiator=3))
    assert g.g["initiator"]==3 and g.key is None
    g.update(FINAL)
    assert g.g["attempts"]==3 and g.g["initiator"]==3
    old=g.g["game_id"]
    g.update(dict(phase="settlement"))
    g.update(BUY)
    assert g.g["game_id"]!=old and not g.items and not g.known


def test_quote():
    g=Game(CFG)
    g.update(FINAL)
    p=g.payload()
    value=dict(conservative=0,expected=500000,optimistic=600000)
    bid=dict(initial=500000,recommended=500000,maximum=500000)
    valid=dict(SKIP,decision="bid_lot",valuation=value,lot_bid=bid)
    assert validate(compact(valid),p)["decision"]=="bid_lot"
    for raw in ["garbage",compact(dict(valid,clue_bid=dict(recommended=1,maximum=2))),
                compact(dict(valid,lot_bid=dict(bid,maximum=500001))),compact(dict(valid,lot_bid=dict(bid,initial=True)))]:
        with pytest.raises(ValueError):
            validate(raw,p)
    g.update(dict(BUY,balance=2900))
    with pytest.raises(ValueError):
        validate(compact(dict(SKIP,decision="buy_clue",target=1)),g.payload())


def test_guard_real_invalid_results():
    game=Game(CFG)
    game.update(dict(BUY,phase="clue_bid",actions=[dict(action="bid_clue",id=3,cost=1400)]))
    with pytest.raises(ValueError):
        validate(compact(dict(SKIP,decision="bid_clue",target=3,
                              clue_bid=dict(recommended=1400,maximum=1400))),game.payload())
    game.update(dict(FINAL,balance=1600000,bids=[0]*4))
    invalid=dict(SKIP,decision="bid_lot",target=11,
        valuation=dict(conservative=420000,expected=980000,optimistic=1800000),
        lot_bid=dict(initial=505050,recommended=505050,maximum=8200000))
    with pytest.raises(ValueError):
        validate(compact(invalid),game.payload())
    with pytest.raises(ValueError):
        validate(compact(dict(invalid,target=None)),game.payload())
    with pytest.raises(ValueError):
        validate(compact(dict(invalid,target=None,lot_bid=dict(invalid["lot_bid"],maximum=1000000))),game.payload())


def test_followup_purchase_is_fixed_price():
    g=Game(CFG)
    g.update(BUY)
    p=g.payload()
    assert "clue_bid" not in instructions(p) and "lot_bid" not in instructions(p)
    purchase=dict(SKIP,decision="buy_clue",target=2)
    with pytest.raises(ValueError,match="报价类型错误"):
        validate(compact(dict(purchase,clue_bid=dict(recommended=3000,maximum=3000))),p)
    assert validate(compact(purchase),p)["target"]==2


def test_followup_clue_auction():
    g=Game(CFG)
    g.update(dict(BUY,phase="clue_bid",actions=[dict(action="bid_clue",id=3,cost=1400)]))
    p=g.payload()
    assert '"3":1400' in instructions(p) and "lot_bid" not in instructions(p)
    bid=dict(SKIP,decision="bid_clue",target=3,clue_bid=dict(recommended=1400,maximum=1400),
             valuation=dict(conservative=25000,expected=100000,optimistic=600000))
    assert validate(compact(bid),p)["clue_bid"]["recommended"]==1400


def test_followup_final_ticks():
    g=Game(CFG)
    g.update(dict(FINAL,balance=1600000,bids=[0]*4))
    p=g.payload()
    assert "[250000,500000,750000,1000000,1250000,1500000]" in instructions(p)
    assert "clue_bid" not in instructions(p)
    bid=dict(SKIP,decision="bid_lot",lot_bid=dict(initial=250000,recommended=750000,maximum=1000000),
             valuation=dict(conservative=500000,expected=1200000,optimistic=3000000))
    assert validate(compact(bid),p)["lot_bid"]["maximum"]==1000000
    g.update(FINAL)
    assert "[500000]" in instructions(g.payload())


@pytest.mark.parametrize("scenario",["dedup","late","timeout","invalid","offline"])
def test_async(scenario,monkeypatch):
    monkeypatch.setenv("TEST_SECRET","unit")
    async def run():
        calls=[]
        async def respond(req):
            calls.append(req)
            assert b"unit" not in req.content and b"image" not in req.content
            if scenario=="timeout":
                raise httpx.ReadTimeout("timeout")
            if scenario=="offline":
                raise httpx.ConnectError("offline")
            return httpx.Response(200,json={"choices":[{"message":{"content":"x" if scenario=="invalid" else compact(SKIP)}}]})
        g=Game(dict(CFG,key_env="TEST_SECRET"))
        s=Scheduler(Client(g.cfg,httpx.MockTransport(respond)))
        import time
        for t in range(15,10,-1):
            g.update(dict(BUY,remaining_s=t))
            s.tick(g,time.monotonic())
        if scenario=="late":
            g.update(dict(BUY,new_game=True))
        await asyncio.gather(*s.tasks)
        assert len(calls)==1 and bool(g.latest)==(scenario=="dedup")
        await s.close()
    asyncio.run(run())
