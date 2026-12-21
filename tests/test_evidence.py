import pytest
from auction.catalog import clue
from auction.evidence import coverage
from auction.replay import settings
from auction.state import Game


@pytest.mark.parametrize("text,kind,scope,value",[
    ("所有A级藏品的总占格数为23格。","总占格数","A",23),
    ("公共线索：所有B级藏品的总占格数为31格。","总占格数","B",31),
    ("收藏纪念类藏品的总价值为1.5万。","总价值","收藏纪念",15000),
    ("服饰日用类藏品的总价值为123,000。","总价值","日用服饰",123000),
    ("所有占格恰好为6格的藏品，其平均单件价值为5,166.67。","平均单件价值","6格",5166.67),
    ("所有藏品占格每格的均价为4,599.99。","每格均价","全箱",4599.99),
    ("所有藏品的总数量为32件。","总数量","全箱",32),
    ("所有S级藏品的平均单件价值为11.23万。","平均单件价值","S",112300),
    ("本场藏品的最高品质为S。","最高品质","全箱","S"),
    ("随机1件最高品质藏品的占格数为9格。","占格数","随机最高品质单件",9),
])
def test_templates(text,kind,scope,value):
    parsed=clue(text,"history",None)
    assert parsed.get("template")
    assert (parsed["type"],parsed["scope"],parsed["value"])==(kind,scope,value)


def test_no_double_count():
    items=[dict(cells=list(range(8)),q="B"),dict(cells=list(range(8,14))),
           dict(cells=list(range(14,27)),q="C"),dict(cells=list(range(27,37)),q="S")]
    clues=[clue("所有A级藏品的总占格数为23格。","buy",2),clue("所有B级藏品的总占格数为31格。","public",1)]
    facts,excluded,errors=coverage(items,clues)
    assert not errors and not excluded
    assert facts["visible_cells"]==37 and facts["visible_quality_unknown"]==6
    assert facts["unassigned_by_quality"]==dict(B=23,A=23)
    assert facts["min_additional_cells"]==40


def test_conflict_blocks_advice():
    g=Game(settings())
    obs=dict(phase="buy",round=1,remaining_s=10,balance=3000,actions=[dict(action="skip")])
    g.update(dict(obs,clues=[clue("所有S级藏品的总占格数为9格。","public",1)]))
    assert g.key
    g.update(dict(obs,clues=[clue("所有S级藏品总占格数为9格","history",None)]))
    assert len(g.known)==1 and g.key
    g.update(dict(obs,clues=[clue("所有S级藏品总占格数为8格","history",None)]))
    assert g.errors and not g.key
    g.update(obs)
    assert not g.key


def test_grade_coverage_not_applied_to_known_item():
    g=Game(settings())
    g.update(dict(phase="buy",round=1,items=[dict(cells=[0],q="S",complete=True,w=1,h=1),
                    dict(cells=[4],complete=True,w=1,h=1)],
                  clues=[clue("所有S级藏品的总占格数为1格。","history",None),
                         clue("本场藏品的最高品质为S。","history",None)]))
    assert set(g.excluded)=={"S","Z"}
    p=g.payload()["candidate_items"]["by_id"]
    assert p["1"]["count"]>0 and p["2"]["bounds"][1]<p["1"]["bounds"][1]


def test_impossible_counts():
    facts,excluded,errors=coverage([], [clue(f"所有{q}级藏品的总占格数为61格。","public",1) for q in "AB"])
    assert "已知占格超出棋盘容量" in errors
