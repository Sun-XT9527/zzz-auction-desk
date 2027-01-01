import asyncio
import ctypes
from ctypes import wintypes as wt
import logging
from pathlib import Path
import os
import queue
import threading
import time

import cv2
import mss
import numpy as np
from .cloud import Client, Scheduler
from .replay import Pipeline, Journal, frames
from .phases import DECISION_PHASES
from .window_capture import WindowFrames, WindowGeometryError
from .recording import Recorder


def decision_status(pipe, scheduler):
    """Describe the current gate without treating a model reply as a displayed bid."""
    ob, game = pipe.observation, pipe.game
    phase = ob["phase"]
    if phase not in DECISION_PHASES:
        return {"unknown":"画面无法确认", "paused":"弹窗遮挡", "history":"查看已有线索",
                "early":"抢拍公告，等待终拍"}.get(phase, "等待可操作阶段")
    if ob.get("obstructed"):
        return ob["errors"][0]
    if ob.get("balance") is None and ob.get("remaining_s") is None:
        return "余额和计时未识别，请检查遮挡"
    if not scheduler:
        return "离线"
    if ob.get("errors") or (pipe.stable and game.errors):
        return "、".join(ob.get("errors") or game.errors)
    if not pipe.stable:
        return "正在复核画面" if game.confirming else "等待连续帧确认"
    if not game.key:
        if phase == "final":
            if ob.get("leading"):
                return "当前领先，无需出价"
            if ob.get("attempts") == 0:
                return "出价次数已用完"
        return "未识别到可用动作" if not ob.get("actions") else "关键条件未确认"
    return scheduler.status


class DecisionTrace:
    def __init__(self, db, offline=False):
        self.db = db
        self.offline = offline
        self.last = None
        self.context = None

    def record(self, game, reason, ob=None):
        g = game.g
        if ob and ob["phase"] in DECISION_PHASES:
            if game.settled:
                return  # A first frame of the next game still has the previous ID.
            self.context = (g["game_id"], ob["phase"], ob.get("round") or g["round"])
        elif ob and ob["phase"] in ("idle", "settlement"):
            self.context = self.last = None
        if not self.context or self.context[0] != g["game_id"]:
            return
        key = (self.context, game.key, reason)
        if key == self.last:
            return
        self.last = key
        gid, phase, rnd = self.context
        self.db.save(gid, time.monotonic(), "diagnostic",
                     dict(phase=phase, round=rnd, reason=reason, version=g["state_version"],offline=self.offline))


def region(title):
    target=foreground(title)
    return target[1] if target else None


def foreground(title):
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=wt.HWND
    handle=user.GetForegroundWindow()
    area=client_area(handle,title) if handle else None
    if area:
        return handle,area


def client_area(handle,title):
    user=ctypes.windll.user32
    hwnd=wt.HWND(handle)
    name=ctypes.create_unicode_buffer(512)
    user.GetWindowTextW(hwnd,name,512)
    if not title or title!=name.value.strip() or user.IsIconic(hwnd):
        return
    r=wt.RECT()
    p=wt.POINT()
    if user.GetClientRect(hwnd,ctypes.byref(r)) and user.ClientToScreen(hwnd,ctypes.byref(p)) and min(r.right,r.bottom)>400:
        return p.x,p.y,p.x+r.right,p.y+r.bottom


class CaptureBuffer(queue.Queue):
    def __init__(self,recorder):
        super().__init__(1)
        self.recorder=recorder
        self.reason="等待游戏窗口位于前台"
        self.target=None
        self.epoch=0

    def update(self,ts,img=None,reason="等待游戏窗口位于前台",target=None):
        if self.target!=target:
            self.epoch+=1
            if self.recorder and self.target:
                self.recorder.split()
        self.target=target
        self.reason=reason
        if img is not None and self.recorder:
            self.recorder.offer(ts,img)
        if self.full():
            try:
                self.get_nowait()
            except queue.Empty:
                pass
        self.put_nowait((ts,img))


async def window_loop(cfg,stop,paused,buffer):
    capture_session=target=None
    last=0
    interval=1/cfg["fps"]
    try:
        while not stop.is_set():
            now=time.monotonic()
            current=None if paused.is_set() else foreground(cfg["window"])
            if current!=target:
                if capture_session:
                    capture_session.close()
                    capture_session=None
                if target:
                    buffer.update(now)
                target=current
            if current is None:
                buffer.update(now)
                stop.wait(.2)
                continue
            hwnd,area=current
            try:
                if capture_session is None:
                    capture_session=WindowFrames(hwnd,cfg["fps"])
                    last=now
                pair=await capture_session.read(area)
                if paused.is_set() or stop.is_set() or foreground(cfg["window"])!=current:
                    capture_session.close()
                    capture_session=target=None
                    buffer.update(time.monotonic())
                    continue
                if pair is None:
                    if now-last>cfg["frame_ttl"]:
                        buffer.update(now,reason="窗口无新画面，检查遮挡或切换兼容模式")
                        last=now
                    stop.wait(.025)
                    continue
                ts,img=pair
                if not img[::12,::12].any():
                    buffer.update(now,reason="单窗口画面全黑，请检查窗口或切换兼容观察")
                    stop.wait(interval)
                    continue
                if time.monotonic()-ts>cfg["frame_ttl"]:
                    buffer.update(now,reason="窗口帧已过期")
                    continue
                last=now
                buffer.update(ts,img,target=current)
                stop.wait(max(.005,interval-(time.monotonic()-now)))
            except Exception as exc:
                if capture_session:
                    capture_session.close()
                capture_session=target=None
                if isinstance(exc,WindowGeometryError):
                    reason="游戏窗口尺寸变化，正在重新定位"
                else:
                    reason="单窗口采集失败，重试中 · 可切换兼容观察"
                if buffer.reason!=reason:
                    logging.warning("单窗口采集异常 %s",type(exc).__name__)
                buffer.update(now,reason=reason)
                stop.wait(1)
    finally:
        if capture_session:
            capture_session.close()


def capture(cfg,stop,paused,buffer):
    try:
        if cfg.get("capture_mode","window")=="window":
            import gc
            from winrt.runtime import init_apartment,uninit_apartment,MTA
            init_apartment(MTA)
            try:
                asyncio.run(window_loop(cfg,stop,paused,buffer))
            finally:
                gc.collect()
                uninit_apartment()
            return
        with mss.MSS() as screen:
            while not stop.is_set():
                start=time.monotonic()
                area=region(cfg["window"]) if not paused.is_set() else None
                img=None
                if area:
                    try:
                        img=cv2.cvtColor(np.asarray(screen.grab(area)),cv2.COLOR_BGRA2BGR)
                    except mss.exception.ScreenShotError:
                        logging.warning("窗口捕获失败")
                if img is not None and region(cfg["window"])!=area:
                    img=None
                buffer.update(start,img,target=area if img is not None else None)
                stop.wait(max(.005,(1/cfg["fps"] if area else .5)-(time.monotonic()-start)))
    except Exception as exc:
        logging.warning("无法启动采集 %s",type(exc).__name__)
        while not stop.is_set():
            buffer.update(time.monotonic(),reason="启动采集失败，请停止并切换采集模式")
            stop.wait(.5)
    finally:
        stop.set()


async def run(cfg,source,network,stop,paused,notify,presentations=None):
    pipe=await asyncio.to_thread(Pipeline,cfg)
    game=pipe.game
    db=Journal(Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"/"history.sqlite3")
    scheduler=Scheduler(Client(cfg)) if network and not source else None
    trace=DecisionTrace(db,offline=scheduler is None) if not source else None
    def flush():
        nonlocal elapsed
        if presentations is not None:
            while True:
                try:
                    db.save(*presentations.get_nowait())
                except queue.Empty:
                    break
        if scheduler:
            while scheduler.events:
                item=scheduler.events.pop(0)
                db.save(item["payload"]["game_state"]["game_id"],time.monotonic(),"cloud",item)
                recorded=item["payload"]["game_state"]
                if (recorded["game_id"]==game.g["game_id"] and
                        recorded["state_version"]==game.g["state_version"]):
                    elapsed=item["ms"]

    thread=None
    stream=None
    recorder=None
    if source:
        stream=frames(source,cfg["fps"])
    else:
        if cfg.get("record_dir") and cfg.get("capture_mode","window")=="window":
            recorder=Recorder(cfg["record_dir"],cfg["fps"])
        buf=CaptureBuffer(recorder)
        last_epoch=0
        thread=threading.Thread(target=capture,args=(cfg,stop,paused,buf),daemon=True)
        thread.start()
    last=0
    status="离线"
    elapsed=None
    try:
        while not stop.is_set():
            flush()
            if paused.is_set():
                game.key=game.latest=None
                if scheduler:
                    scheduler.suspend(game)
                pipe.interrupt()
                pipe.vision.cache.clear()
                if trace:
                    trace.record(game,"已暂停")
                notify({"status":"已暂停"})
                await asyncio.sleep(.2)
                continue
            if source:
                pair=await asyncio.to_thread(next,stream,None)
                if not pair:
                    break
                ts,img=pair
                await asyncio.sleep(max(0,1/cfg["fps"]-(time.monotonic()-last)))
                last=time.monotonic()
            else:
                try:
                    ts,img=buf.get_nowait()
                    epoch=buf.epoch
                    if epoch!=last_epoch:
                        last_epoch=epoch
                        pipe.interrupt()
                        pipe.vision.cache.clear()
                        game.key=game.latest=None
                        if scheduler:
                            scheduler.suspend(game)
                except queue.Empty:
                    await asyncio.sleep(.02)
                    continue
            if img is None:
                pipe.vision.cache.clear()
                game.key=game.latest=None
                pipe.interrupt()
                if scheduler:
                    scheduler.suspend(game)
                trace.record(game,buf.reason)
                ts=time.monotonic()
                notify(dict(status=buf.reason,phase="unknown",captured=ts,fresh_until=ts+cfg["frame_ttl"],
                            recording=recorder.status if recorder else ""))
                continue
            observation=await asyncio.to_thread(pipe.vision.scan,img)
            if paused.is_set() or stop.is_set():
                continue
            if not source and (time.monotonic()-ts>cfg["frame_ttl"] or region(cfg["window"]) is None or epoch!=buf.epoch):
                game.key=game.latest=None
                pipe.interrupt()
                if scheduler:
                    scheduler.suspend(game)
                trace.record(game,"画面过期或窗口失焦")
                notify({"status":"等待前台画面更新"})
                continue
            prior_version=game.g["state_version"]
            event=pipe.apply(observation,ts)
            if game.g["state_version"]!=prior_version:
                elapsed=None
            flush()
            if event:
                db.save_frame(game.g["game_id"],ts,"replay" if source else "live",event)
            ob=pipe.observation
            if scheduler:
                if scheduler.game_id!=game.g["game_id"]:
                    elapsed=None
                scheduler.tick(game,ts)
            result=game.latest if game.key else None
            if trace:
                status=decision_status(pipe,scheduler)
                if result and time.monotonic()>=min(ts+cfg["frame_ttl"],scheduler.deadline):
                    result=None
                    status="建议到达时已过期"
                if result:
                    status="已返回"
                trace.record(game, "有效建议已送至界面" if result else status, ob)
            notify(dict(status=status,phase=ob["phase"],seconds=ob.get("remaining_s"),
                        recording=recorder.status if recorder else "",
                        captured=ts,fresh_until=ts+cfg["frame_ttl"],unread=len(game.unread),
                        g=game.g.copy(),items=list(game.items.values()),known=list(game.known.values()),
                        result=result,errors=game.errors,coverage=game.coverage,actions=game.options if game.key else [],ms=ob.get("ms"),at=ts if source else None,
                        advice_id=scheduler.advice_ids.get(game.key) if scheduler and result else None,
                        tokens=scheduler.tokens if scheduler else 0,elapsed=elapsed,
                        ttl=min(ts+cfg["frame_ttl"],scheduler.deadline) if scheduler and result else None))
    finally:
        stop.set()
        if trace and trace.context:
            trace.record(game,"观察停止")
        if scheduler:
            await scheduler.close()
        flush()
        if stream:
            stream.close()
        if thread:
            thread.join(2)
        if recorder:
            recorder.close()
            notify(dict(status=recorder.summary,record_summary=recorder.summary))
        db.close()
