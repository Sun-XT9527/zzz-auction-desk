import os
import time
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import pytest
from app import Panel, QApplication
from auction.cloud import validate
from auction.state import Game, compact
from auction.replay import settings
from test_core import FINAL, SKIP


@pytest.fixture(scope="module")
def panel():
    app=QApplication.instance() or QApplication([])
    widget=Panel()
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def sample(ttl):
    game=Game(settings())
    game.update(dict(FINAL,balance=1600000,bids=[0]*4))
    decision=dict(SKIP,decision="bid_lot",reason="整箱价值仍然不确定。"*5,risk="当前线索覆盖范围有限，未揭示的物品可能价值偏低。"*2,
        lot_bid=dict(initial=250000,recommended=750000,maximum=1000000),
        valuation=dict(conservative=500000,expected=1200000,optimistic=3000000))
    return dict(status="已返回",phase="final",g=game.g,coverage=game.coverage,
                ttl=ttl,result=validate(compact(decision),game.payload()))


def test_long_advice_never_overlaps(panel):
    panel.show_data(sample(time.monotonic()+10))
    panel.grab()
    widgets=[panel.board,panel.coverage,panel.advice,panel.detail,panel.details,panel.model]
    for upper,lower in zip(widgets,widgets[1:]):
        assert upper.geometry().bottom()<lower.geometry().top()
    assert panel.detail.height()>=panel.detail.heightForWidth(panel.detail.width())
    assert panel.history.geometry().bottom()<panel.height()
    assert "750,000" in panel.detail.text()


def test_delayed_ui_signal(panel):
    panel.show_data(sample(time.monotonic()-1))
    assert "750,000" not in panel.detail.text()
    assert "过期" in panel.status.text()


def test_video_requested_for_one_live_session_only(panel,monkeypatch):
    import app
    from types import SimpleNamespace
    from pathlib import Path
    from uuid import uuid4
    target=Path(".research/recording-tests")/uuid4().hex
    monkeypatch.setattr(panel,"video_dir",target)
    monkeypatch.setattr(app.Recorder,"reserve",0)
    monkeypatch.setattr(app.Worker,"start",lambda self:None)
    monkeypatch.setattr(app.ctypes,"windll",SimpleNamespace(user32=SimpleNamespace(
        SetWindowDisplayAffinity=lambda *args:True)))
    assert not panel.record.isChecked()
    panel.record.setChecked(True)
    panel.capture_mode.setCurrentIndex(1)
    assert not panel.record.isChecked() and not panel.record.isEnabled()
    panel.capture_mode.setCurrentIndex(0)
    panel.record.setChecked(True)
    panel.follow_game.setChecked(False)
    panel.start(None)
    assert panel.job.args[0]["record_dir"]==str(target)
    assert not panel.job.args[2] and not panel.record.isEnabled()
    panel.show_data(dict(record_summary="已保存 1 段无声视频"))
    panel.finished()
    assert "已保存" in panel.video_info.text() and not panel.record.isChecked()
    panel.follow_game.setChecked(True)
    panel.record.setChecked(True)
    panel.start("sample.mp4")
    assert "record_dir" not in panel.job.args[0]
    panel.finished()
    panel.record.setChecked(False)


def test_expiry_clears_quote_without_frames(panel):
    panel.show_data(sample(time.monotonic()+10))
    panel.expiry=time.monotonic()-1
    panel.expire()
    assert not panel.detail.text()
    assert "失效" in panel.advice.text()


def test_attached_control_lifecycle(panel,monkeypatch):
    import app
    import auction.hud
    from types import SimpleNamespace
    user=SimpleNamespace(SetWindowDisplayAffinity=lambda *args:True)
    monkeypatch.setattr(app.ctypes,"windll",SimpleNamespace(user32=user))
    monkeypatch.setattr(auction.hud,"region",lambda name:None)
    monkeypatch.setattr(app.Worker,"start",lambda self:None)
    assert panel.follow_game.isChecked()
    panel.start(None)
    assert panel.hud and panel.hud.timer.isActive() and panel.isMinimized()
    assert not panel.job.args[2] and not panel.follow_game.isEnabled()
    panel.showNormal()
    panel.toggle()
    assert not panel.hud.timer.isActive() and not panel.hud.data
    panel.toggle()
    assert panel.isMinimized() and panel.hud.timer.isActive()
    panel.halt()
    assert not panel.hud.timer.isActive()
    panel.finished()
    assert not panel.hud and not panel.isMinimized() and panel.follow_game.isEnabled()
    panel.start("sample.mp4")
    assert not panel.hud and not panel.isMinimized()
    panel.finished()
