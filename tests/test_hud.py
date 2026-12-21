import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from auction.hud import GameHud, hud_rect, lines
from auction import hud


def data():
    return dict(phase="final",status="已返回",g=dict(round=2,balance=1600000,bids=[0]*4),
                captured=50,fresh_until=57,ttl=55,seconds=29,
                result=dict(decision="bid_lot",confidence="medium",risk="部分藏品尚未揭示",
                            lot_bid=dict(initial=250000,recommended=750000,maximum=1000000)))


def test_hud_coordinates():
    assert hud_rect((-1920,120,0,1200))==(-1750,140,490,92)
    for w in [1280,1600,1920,2560,3840]:
        x,y,width,height=hud_rect((0,0,w,w*9//16))
        assert x>w*.082 and x+width<w*.35 and y+height<w*.06


def test_hud_quote_and_expiry():
    d=data()
    head,timer,action,note,active=lines(d,54)
    assert active and "云端" in head and timer=="29 s"
    assert "750,000" in action and "1,000,000" in action and "250,000" in note
    for content in [lines(d,55),lines(dict(d,errors=["报价冲突"]),54)]:
        assert not content[-1] and "750,000" not in str(content)
    d.update(result=dict(decision="buy_clue",target=2,risk="未知",confidence="low"),
             actions=[dict(action="buy_clue",id=2,cost=3000)])
    assert "#2" in lines(d,54)[2] and "3,000" in lines(d,54)[2]


def test_follow_clears_after_move_and_focus_loss(monkeypatch):
    app=QApplication.instance() or QApplication([])
    h=GameHud("Test",.9)
    assert h.windowFlags() & Qt.WindowTransparentForInput
    assert h.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert h.testAttribute(Qt.WA_ShowWithoutActivating)
    placements=[]
    area=(0,0,1920,1080)
    now=51
    monkeypatch.setattr(hud,"region",lambda _:area)
    monkeypatch.setattr(hud,"time",type("Clock",(),{"monotonic":lambda:now}))
    monkeypatch.setattr(h,"place",lambda r:placements.append(r))
    h.accept_frame(data())
    assert h.content[-1] and placements==[area]
    assert not h.grab().isNull()
    now=52
    area=(-1280,100,0,820)
    h.follow()
    assert not h.content[-1] and placements[-1]==area
    h.accept_frame(dict(data(),captured=52.5))
    assert h.content[-1]
    now=53
    area=None
    h.follow()
    assert not h.data and not h.isVisible()
    area=(0,0,1920,1080)
    h.accept_frame(data())
    assert not h.content[-1]
    now=58
    h.accept_frame(dict(data(),captured=54))
    assert not h.data and "750,000" not in str(h.content)
    h.close()
