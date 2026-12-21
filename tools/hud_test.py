"""Windows HUD smoke test on our own test window only. No capture or input."""
import ctypes
from ctypes import wintypes as wt
import time
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication,QLabel
from auction.runtime import client_area
from auction.hud import GameHud,hud_rect


def main():
    app=QApplication([])
    title="AuctionDesk local overlay test"
    base=QLabel("  拍卖观察台  /  窗口跟随测试  ")
    base.setWindowTitle(title)
    base.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
    base.setAttribute(Qt.WA_ShowWithoutActivating)
    base.setStyleSheet("background:#263749;color:white;font-size:18px")
    base.setGeometry(40,80,800,450)
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=wt.HWND
    user.WindowFromPoint.argtypes=[wt.POINT]
    user.WindowFromPoint.restype=wt.HWND
    hud=GameHud(title,.96)
    def tick():
        for i in range(7):
            app.processEvents()
            time.sleep(.018)
    try:
        base.show()
        tick()
        handle=int(base.winId())
        before=user.GetForegroundWindow()
        with patch("auction.hud.region",lambda t:client_area(handle,t) if base.isVisible() else None):
            assert hud.begin(),"display protection"
            hud.accept_frame(dict(phase="buy",status="离线",seconds=21,
                                  fresh_until=time.monotonic()+3,captured=time.monotonic()))
            for x,y,w,h in [(40,80,800,450),(110,150,960,540)]:
                base.setGeometry(x,y,w,h)
                tick()
                area=client_area(handle,title)
                expected=hud_rect(area)
                rect=wt.RECT()
                hwnd=wt.HWND(int(hud.winId()))
                assert user.GetWindowRect(hwnd,ctypes.byref(rect))
                actual=rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top
                print("rect",actual,"expected",expected,flush=True)
                assert hud.isVisible() and actual==expected
                flags=user.GetWindowLongW(hwnd,-20)
                print("styles",hex(flags),flush=True)
                assert flags & 0x20 and flags & 0x80000
                affinity=wt.DWORD()
                assert user.GetWindowDisplayAffinity(hwnd,ctypes.byref(affinity)) and affinity.value==0x11
                assert user.GetForegroundWindow()!=int(hud.winId())
                hit=user.WindowFromPoint(wt.POINT(rect.left+20,rect.top+10))
                print("pointer reaches test window",hit==handle,flush=True)
                assert hit==handle
            base.hide()
            tick()
            assert not hud.isVisible() and not hud.data
            base.show()
            tick()
            assert hud.isVisible() and not hud.content[-1]
            print("foreground unchanged",before==user.GetForegroundWindow())
            print("OK move, resize, pass-through, affinity, hide and restore")
    finally:
        hud.timer.stop()
        hud.close()
        base.close()


if __name__=="__main__":
    main()
