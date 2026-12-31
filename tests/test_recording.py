"""Synthetic local video and capture-boundary checks. No desktop reads."""
import asyncio
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import cv2
import numpy as np
import pytest

from auction import runtime
from auction.recording import Recorder, video_size
from auction.window_capture import WindowGeometryError, crop_rect


def folder():
    return Path(".research/recording-tests") / uuid4().hex / "录像"


def test_window_and_client_dimensions():
    assert crop_rect((800,450),(-15,50,785,500),[])==(0,0,800,450)
    assert crop_rect((802,482),(-15,50,785,500),[(-16,19,786,501)])==(1,31,801,481)
    with pytest.raises(WindowGeometryError):
        crop_rect((810,500),(-15,50,785,500),[(0,0,810,500)])
    assert video_size(3840,2160)==(1920,1080)
    assert video_size(1280,720)==(1280,720)
    assert video_size(1365,769)==(1364,768)


def test_mp4_replay_split_and_no_overwrite(monkeypatch):
    path=folder()
    path.mkdir(parents=True)
    existing=path/"old.mp4"
    existing.write_bytes(b"unchanged")
    monkeypatch.setattr(Recorder,"reserve",0)
    video=Recorder(path,10)
    blue=np.full((450,800,3),(212,35,35),np.uint8)
    green=np.full((450,800,3),(35,212,35),np.uint8)
    try:
        video.offer(1,blue)
        video.offer(1.4,blue)
        video.split()
        video.offer(7,green)
        video.offer(7.2,green)
    finally:
        video.close()
    assert video.files==2 and not video.error and video.dropped==0
    assert existing.read_bytes()==b"unchanged" and not list(path.glob("*.writing.mp4"))
    lengths={}
    for clip in path.glob("AuctionDesk*.mp4"):
        cap=cv2.VideoCapture(str(clip),cv2.CAP_FFMPEG)
        try:
            assert cap.get(cv2.CAP_PROP_FPS)==5
            ok,frame=cap.read()
            assert ok and frame.shape==blue.shape
            channel=int(frame[50,50].argmax())
            lengths[channel]=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        finally:
            cap.release()
    assert lengths=={0:3,1:2}


def test_low_space_stops_only_recorder(monkeypatch):
    monkeypatch.setattr("auction.recording.shutil.disk_usage",lambda _:SimpleNamespace(free=1))
    rec=Recorder(folder(),5)
    rec.offer(1,np.zeros((450,800,3),np.uint8))
    rec.close()
    assert "空间不足" in rec.status and not rec.files


def test_idle_and_shutdown_create_no_files():
    rec=Recorder(folder(),5)
    rec.split()
    rec.close()
    assert not rec.folder.exists() and not rec.thread.is_alive()


def test_segments_rotate_without_a_pause(monkeypatch):
    monkeypatch.setattr(Recorder,"reserve",0)
    monkeypatch.setattr(Recorder,"segment_seconds",1)
    rec=Recorder(folder(),5)
    for ts in (0,.2,1,1.2):
        rec.offer(ts,np.full((450,800,3),123,np.uint8))
    rec.close()
    assert rec.files==2 and not rec.error


def test_focus_lost_during_gpu_copy_is_not_recorded(monkeypatch):
    stop=threading.Event()
    paused=threading.Event()
    sent=[]
    closed=[]
    recorder=SimpleNamespace(offer=lambda *x:sent.append(x),split=lambda:None)
    buf=runtime.CaptureBuffer(recorder)
    target=(5,(0,0,800,450))
    class Fake:
        def __init__(self,*args):
            pass
        async def read(self,area):
            return time.monotonic(),np.ones((450,800,3),np.uint8)
        def close(self):
            closed.append(True)
    calls=iter([target,None])
    def focus(_):
        result=next(calls)
        if result is None:
            stop.set()
        return result
    monkeypatch.setattr(runtime,"WindowFrames",Fake)
    monkeypatch.setattr(runtime,"foreground",focus)
    asyncio.run(runtime.window_loop(dict(window="fake",fps=5,frame_ttl=1.5),stop,paused,buf))
    assert not sent and closed and buf.get_nowait()[1] is None


def test_replay_cannot_create_recorder_or_capture_window(monkeypatch):
    monkeypatch.setattr(runtime,"Recorder",lambda *args:pytest.fail("replay recorded"))
    monkeypatch.setattr(runtime,"WindowFrames",lambda *args:pytest.fail("replay captured"))
    monkeypatch.setattr("auction.replay.Vision",lambda:None)
    monkeypatch.setattr(runtime,"frames",lambda *args:(x for x in ()))
    monkeypatch.setenv("LOCALAPPDATA",str(folder()))
    from auction.config import settings
    cfg=dict(settings(),record_dir=str(folder()))
    asyncio.run(runtime.run(cfg,"test.mp4",False,threading.Event(),threading.Event(),lambda _:None))
    assert not Path(cfg["record_dir"]).exists()
