"""Exercise real single-window capture using only our own synthetic color windows."""
import ctypes
import json
import os
from pathlib import Path
import threading
import time
from unittest.mock import patch
from uuid import uuid4

import cv2
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from auction import runtime
from auction.recording import Recorder


def main():
    app=QApplication.instance() or QApplication([])
    dest=Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"/"video-check"/uuid4().hex
    dest.mkdir(parents=True,exist_ok=False)
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=ctypes.c_void_p
    initial=user.GetForegroundWindow()
    screen=min((s.geometry() for s in app.screens()),key=lambda r:r.x())
    flags=Qt.Tool|Qt.WindowDoesNotAcceptFocus|Qt.WindowTransparentForInput
    base=QWidget(None,flags|Qt.FramelessWindowHint|Qt.WindowStaysOnBottomHint)
    cover=QWidget(None,flags|Qt.FramelessWindowHint)
    for w,name,color in ((base,"AuctionDesk color test","#185eb2"),(cover,"AuctionDesk red overlay","#fc2020")):
        w.setWindowTitle(name)
        w.setAttribute(Qt.WA_ShowWithoutActivating)
        w.setStyleSheet("background:"+color)
        w.setGeometry(screen.x()-795,screen.y()-445,800,450)
        w.show()
    app.processEvents()
    hw=int(base.winId())
    area=runtime.client_area(hw,base.windowTitle())
    if not area:
        raise RuntimeError("Missing test target")
    def own_target(title):
        return (hw,area) if title==base.windowTitle() else None
    stop,paused=threading.Event(),threading.Event()
    recorder=Recorder(dest,5)
    buf=runtime.CaptureBuffer(recorder)
    cfg=dict(window=base.windowTitle(),fps=5,frame_ttl=1.5)
    thread=threading.Thread(target=runtime.capture,args=(cfg,stop,paused,buf))
    def paint(seconds):
        start=time.monotonic()
        i=0
        while time.monotonic()-start<seconds:
            base.setStyleSheet("background:"+("#185eb2" if i%2 else "#2067b9"))
            app.processEvents()
            time.sleep(.045)
            i+=1
    try:
        with patch.object(runtime,"foreground",own_target):
            thread.start()
            try:
                paint(2.4)
                paused.set()
                paint(.65)
                paused.clear()
                paint(1.6)
            finally:
                stop.set()
                thread.join(4)
                recorder.close()
    finally:
        base.close()
        cover.close()
    paths=list(dest.glob("*.mp4"))
    counts=[]
    for path in paths:
        cap=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
        count=0
        try:
            while True:
                ok,img=cap.read()
                if not ok:
                    break
                b,g,r=img[img.shape[0]//2,img.shape[1]//2]
                if not (b>130 and r<65 and 50<g<145):
                    raise RuntimeError("Unexpected pixels in target")
                count+=1
        finally:
            cap.release()
        counts.append(count)
    report=dict(frames=counts,error=recorder.error,alive=thread.is_alive(),status=buf.reason,
                dropped=recorder.dropped,focus_unchanged=initial==user.GetForegroundWindow())
    (dest/"result.json").write_text(json.dumps(report,ensure_ascii=False),encoding="utf8")
    if len(counts)!=2 or min(counts)<3 or recorder.error or thread.is_alive():
        raise RuntimeError(str(report))
    return report


if __name__=="__main__":
    print(main())
