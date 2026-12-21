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


def region(title):
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=wt.HWND
    return client_area(user.GetForegroundWindow(),title)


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


def capture(cfg,stop,paused,buffer):
    try:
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
                if buffer.full():
                    try:
                        buffer.get_nowait()
                    except queue.Empty:
                        pass
                buffer.put_nowait((start,img))
                stop.wait(max(.005,(1/cfg["fps"] if area else .5)-(time.monotonic()-start)))
    finally:
        stop.set()


async def run(cfg,source,network,stop,paused,notify):
    pipe=await asyncio.to_thread(Pipeline,cfg)
    game=pipe.game
    db=Journal(Path(os.getenv("LOCALAPPDATA","."))/"AuctionDesk"/"history.sqlite3")
    scheduler=Scheduler(Client(cfg)) if network and not source else None
    def flush():
        nonlocal elapsed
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
    if source:
        stream=frames(source,cfg["fps"])
    else:
        buf=queue.Queue(1)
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
                pipe.previous=None
                pipe.vision.cache.clear()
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
                except queue.Empty:
                    await asyncio.sleep(.02)
                    continue
            if img is None:
                pipe.vision.cache.clear()
                game.key=game.latest=None
                pipe.previous=None
                if scheduler:
                    scheduler.suspend(game)
                notify({"status":"等待游戏窗口位于前台"})
                continue
            observation=await asyncio.to_thread(pipe.vision.scan,img)
            if paused.is_set() or stop.is_set():
                continue
            if not source and (time.monotonic()-ts>cfg["frame_ttl"] or region(cfg["window"]) is None):
                game.key=game.latest=None
                pipe.previous=None
                if scheduler:
                    scheduler.suspend(game)
                notify({"status":"等待前台画面更新"})
                continue
            prior_version=game.g["state_version"]
            event=pipe.apply(observation,ts)
            if game.g["state_version"]!=prior_version:
                elapsed=None
            flush()
            if event:
                db.save(game.g["game_id"],ts,"replay" if source else "live",event)
            ob=pipe.observation
            if scheduler:
                if scheduler.game_id!=game.g["game_id"]:
                    elapsed=None
                scheduler.tick(game,ts)
                status=scheduler.status
            result=game.latest if game.key else None
            notify(dict(status=status,phase=ob["phase"],seconds=ob.get("remaining_s"),
                        captured=ts,fresh_until=ts+cfg["frame_ttl"],unread=len(game.unread),
                        g=game.g.copy(),items=list(game.items.values()),known=list(game.known.values()),
                        result=result,errors=game.errors,coverage=game.coverage,actions=game.options if game.key else [],ms=ob.get("ms"),at=ts if source else None,
                        tokens=scheduler.tokens if scheduler else 0,elapsed=elapsed,
                        ttl=min(ts+cfg["frame_ttl"],scheduler.deadline) if scheduler and result else None))
    finally:
        stop.set()
        if scheduler:
            await scheduler.close()
            flush()
        if stream:
            stream.close()
        if thread:
            thread.join(2)
        db.close()
