import pytest

from auction.catalog import candidates, DB
from auction.cloud import instructions
from auction.replay import settings
from auction.state import Game


def test_truncated_ranges_match_catalog():
    tile = dict(w=2,h=1,cells=[34,35])
    result = candidates(tile)
    rows = [r for r in DB["items"] if (r["w"],r["h"])==(2,1)]
    assert result["count"]==len(rows)==76 and result["truncated"]
    assert result["prices"] is None
    for q in "CBASZ":
        values = [r["price"] for r in rows if r["q"]==q]
        assert result["by_quality"][q]==[len(values),min(values),max(values)]


def test_gray_item_cannot_exceed_unassigned_cells():
    tile = dict(w=2,h=1,cells=[34,35])
    result = candidates(tile,unassigned={"A":1,"B":2})
    assert "A" not in result["by_quality"] and "B" in result["by_quality"]
    # A known item's visible cells were already deducted from the total.
    assert candidates(dict(tile,q="A"),unassigned={"A":0})["count"]>0
    partial = dict(cells=[12,13,24],complete=False)
    assert candidates(partial,unassigned={q:2 for q in "CBASZ"})["count"]==0
    assert candidates(dict(partial,q="A"),unassigned={"A":1})["count"]>0


@pytest.mark.parametrize("initiator,me,expected",[(3,1,False),(2,2,True),(None,1,None),(1,None,None)])
def test_early_offer_attribution_and_reset(initiator,me,expected):
    g=Game(settings())
    g.update(dict(phase="buy",round=2,early_cost=150000,balance=1500000,remaining_s=10,
                  actions=[dict(action="early_auction",cost=150000),dict(action="hold")]))
    prompt=instructions(g.payload())
    assert "buy_clue" not in prompt and "skip" not in prompt
    g.update(dict(phase="early",initiator=initiator))
    g.update(dict(phase="final",self_seat=me))
    state=g.payload()["game_state"]
    assert "early_cost" not in state and state["last_early_offer"]==dict(round=2,cost=150000)
    assert state["self_initiated"] is expected and state["balance"]==1500000
    g.update(dict(phase="buy",round=1))
    assert not ({"last_early_offer","self_initiated","initiator"} & g.g.keys())
