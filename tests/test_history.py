from pathlib import Path
import uuid
from auction.history import games,details
from auction.replay import Journal
from auction.vision import signed_amount


def test_signed():
    assert signed_amount("-12,340")==-12340
    assert signed_amount("＋3,000")==3000
    assert signed_amount("30,00") is None
    assert signed_amount("--4") is None


def test_journal_readonly():
    path=Path(".research/history-test")/uuid.uuid4().hex/"records.sqlite3"
    assert not games(path) and not path.exists()
    j=Journal(path)
    try:
        j.save("idle",1,"replay",dict(observation=dict(phase="idle")))
        j.save("a",3,"replay",dict(observation=dict(phase="settlement"),state=dict(
            game_state=dict(room="新贵场",settlement=dict(value=2310000,winner_cost=2460000,
                         winner_profit=-150000,self_profit=-12340),last_visible_high=2250000))))
        j.save("b",4,"live",dict(observation=dict(phase="final"),state=dict(
            game_state=dict(room="新贵场",seat_bids={"3":2250000,"1":1250000}))))
        j.save("b",5,"cloud",dict(status="已返回",ms=1900,tokens=841,result=dict(
            decision="pass",reason="余额不足")))
        assert [x[0] for x in games(path)]==["b","a"]
        first,body=details(path,"a")
        assert "-12,340" in first and "2,310,000" in first and "-150,000" in body
        assert "2,460,000" in body and "余额不足" not in body
        second,body=details(path,"b")
        assert "未识别" in second and "841 tokens" in body and "余额不足" in body
        assert "1P 1,250,000" in body and "3P 2,250,000" in body
    finally:
        j.close()
