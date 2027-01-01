from pathlib import Path
from uuid import uuid4

from auction.advice_log import AdvicePresentation
from auction.history import details
from auction.player_actions import PlayerActions, adoption, advice_for_action
from auction.replay import Journal, Pipeline, settings

TITLE = "已揭示全部藏品轮廓"


def observation(phase="buy", **changes):
    action = "buy_clue" if phase=="buy" else "bid_clue"
    return dict(dict(phase=phase, round=2, remaining_s=15, balance=100000,
                     spent=0, bounds=[0,250000], errors=[], actions=[
                         dict(action=action,id=1,text=TITLE,cost=4000)]), **changes)


def state(phase="buy", **changes):
    return dict(dict(game_id="trial", phase_id=1, phase=phase, round=2, state_version=2), **changes)


def test_purchase_and_price_change_need_different_evidence():
    tracker = PlayerActions()
    old = observation()
    own = observation(acquired=[dict(slot=1,text=TITLE)], actions=[], balance=96000,spent=4000)
    assert not tracker.observe(state(),old,1)
    event, = tracker.observe(state(),own,1.4,(own,1.2))
    assert event["kind"]=="buy_clue" and event["amount"]==4000
    assert event["observed_after"]==1 and event["observed_by"]==1.2 and event["confirmed_at"]==1.4
    assert not tracker.observe(state(),old,1.6)
    assert not tracker.observe(state(),own,1.8)
    auction = state("clue_bid",phase_id=2)
    assert not tracker.observe(auction,observation("clue_bid"),2)
    assert not tracker.observe(auction,observation("clue_bid",actions=[
        dict(action="bid_clue",id=1,text=TITLE,cost=7000)]),2.2)
    event, = tracker.observe(auction,observation("clue_bid",acquired=own["acquired"],actions=[]),2.4)
    assert event["kind"]=="clue_acquired" and event["amount"] is None


def test_competing_bids_draft_and_visibility_gap():
    tracker = PlayerActions()
    final = state("final")
    o = observation("final",seat_bids={"1":0,"2":30000},self_seat=1,attempts=5,actions=[])
    assert not tracker.observe(final,o,1)
    assert not tracker.observe(final,dict(o,seat_bids={"1":0,"2":50000},draft=60000),1.2)
    assert not tracker.observe(final,dict(o,attempts=4),1.4)
    o = dict(o,seat_bids={"1":70000,"2":50000})
    event, = tracker.observe(final,o,1.6)
    assert event["amount"]==70000 and event["kind"]=="lot_bid"
    tracker.interrupt()
    assert not tracker.observe(final,dict(o,seat_bids={"1":90000,"2":50000}),4)
    assert not tracker.observe(state("final",game_id="next"),o,4.2)


def test_early_only_if_identified_and_remains_separate_from_quote():
    for who in (1,2):
        tracker = PlayerActions()
        assert not tracker.observe(state(),observation(),1)
        assert not tracker.observe(state("early",phase_id=2),observation("early",initiator=who),1.2)
        events=tracker.observe(state("final",phase_id=3),observation("final",self_seat=1),1.4)
        assert [e["kind"] for e in events] == (["early_auction"] if who==1 else [])
        if events:
            assert events[0]["advice_phase_id"]==1 and events[0]["amount"] is None


def test_pipeline_to_history_with_displayed_advice(monkeypatch):
    monkeypatch.setattr("auction.replay.Vision",lambda:None)
    pipeline = Pipeline(settings())
    old = observation()
    new = observation(acquired=[dict(slot=1,text=TITLE)],actions=[],balance=96000,spent=4000)
    path = Path(".research/player-actions-test") / uuid4().hex / "data.sqlite3"
    journal = Journal(path)
    try:
        display=AdvicePresentation(journal.save)
        assert pipeline.apply(old,10) is None
        frame=pipeline.apply(old,10.2)
        game=frame["state"]["game_state"]
        gid=game["game_id"]
        journal.save_frame(gid,10.2,"live",frame)
        suggestion=dict(result=dict(decision="buy_clue",target=1),g=game,ttl=11,advice_id="test-advice")
        display.update(suggestion,10.3)
        display.update(dict(suggestion,ttl=12),10.6)
        pipeline.apply(old,11.1)
        assert pipeline.apply(new,11.3) is None
        display.update({},11.31)
        frame=pipeline.apply(new,11.5)
        assert frame["player_actions"][0]["observed_by"]==11.3
        journal.save_frame(gid,11.5,"live",frame)
        assert pipeline.apply(new,11.7) is None
    finally:
        journal.close()
    _, body=details(path,gid)
    assert body.count("建议已展示")==1
    assert body.count("本人操作")==1 and "实付 4,000 · 与建议一致" in body


def test_late_expired_and_incomplete_advice_matching():
    advice=dict(advice_id="first",phase_id=1,start=2,until=4,
                result=dict(decision="bid_lot",lot_bid=dict(initial=30000,maximum=80000)))
    action=dict(phase_id=1,observed_after=2.5,observed_by=3.5,kind="lot_bid",amount=80000)
    assert adoption(action,advice_for_action(action,[advice])) is True
    assert adoption(dict(action,amount=90000),advice) is False
    for changed in (dict(observed_after=1.9),dict(observed_after=None),dict(observed_by=4),dict(phase_id=2)):
        assert advice_for_action(dict(action,**changed),[advice]) is None
    assert adoption(dict(action,kind="clue_acquired"),dict(result=dict(decision="rank_clues"))) is None
