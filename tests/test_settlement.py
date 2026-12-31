from auction.settlement import Totals
from auction.state import Game
from auction.config import settings
from tools.export_valuation import samples
import pytest


def reading(value=800,profit=25):
    return dict(value=value,winner_cost=1000,winner_profit=value-1000,self_profit=profit,
                other_profits={"1":profit,"2":-5,"4":15})


def test_animated_totals_even_when_arithmetic_is_consistent():
    early=dict(reading(300),other_profits={"1":None,"2":None,"4":None},self_profit=None)
    g=Game(settings())
    g.update(dict(phase="settlement",settlement=early))
    assert not g.g["settlement"]
    g.update(dict(phase="settlement",settlement=reading()))
    assert g.g["settlement"]["value"]==800 and g.totals.skipped==1
    g.update(dict(phase="settlement",settlement=early))
    assert g.g["settlement"]["value"]==800
    g.update(dict(phase="buy",round=1))
    assert not g.totals.values


def test_late_confirmed_conflicts_are_not_hidden():
    t=Totals()
    t.add(reading())
    t.add(reading(900,30))
    assert t.profit is None and t.value is None and len(t.values)==2
    t=Totals()
    t.add(dict(reading(),winner_profit=50))
    assert t.value is None and t.profit==25 and t.invalid


@pytest.mark.parametrize("text,score,price", [("800",.85,800),("800",.2,None),
                                             ("810",.85,None),("80O",.85,None)])
def test_cross_check_requires_matching_text_and_other_fields(text,score,price):
    t=Totals()
    t.add(dict(reading(),value=None),dict(cost=["1,000",.99],gain=["-200",.99],value=[text,score]))
    assert t.value==price
    assert t.cross_checked==(price is not None)


def test_allow_verified_final_only_in_sample_export():
    def event(at,phase,s=None):
        return dict(at=at,request=phase=="buy",observation=dict(phase=phase,settlement=s),
                    state=dict(game_state=dict(phase=phase,game_id="test")))
    events=[event(1,"buy"),event(2,"settlement",dict(reading(50),other_profits={}))]
    with pytest.raises(ValueError):
        samples(events,"match","test",50)
    events.append(event(3,"settlement",reading()))
    assert len(samples(events,"match","test",800))==1
    events.append(event(4,"settlement",reading(900)))
    with pytest.raises(ValueError):
        samples(events,"match","test",800)
