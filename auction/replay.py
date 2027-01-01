from pathlib import Path
import argparse
import sqlite3
import time

import cv2
import numpy as np
from .vision import Vision
from .config import settings
from .state import Game, compact, digest
from .player_actions import PlayerActions


class Journal:
    def __init__(self,path):
        path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS log (game_id TEXT, at REAL, kind TEXT, data TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")

        self.db.execute("CREATE INDEX IF NOT EXISTS log_game ON log(game_id)")

    def save(self,gid,ts,kind,data):
        with self.db:
            self.db.execute("INSERT INTO log(game_id,at,kind,data) VALUES(?,?,?,?)",(gid,ts,kind,compact(data)))

    def save_frame(self,gid,ts,kind,event):
        event=dict(event)
        actions=event.pop("player_actions",())
        rows=[(gid,ts,kind,compact(event))]
        rows.extend((gid,ts,"player_action",compact(dict(action,source=kind)))
                    for action in actions)
        with self.db:
            self.db.executemany("INSERT INTO log(game_id,at,kind,data) VALUES(?,?,?,?)",rows)

    def close(self):
        self.db.close()


class Pipeline:
    def __init__(self,cfg):
        self.game=Game(cfg)
        self.vision=Vision()
        self.previous=None
        self.shown=None
        self.observation={}
        self.seen=set()
        self.player_actions=PlayerActions()
        self.observed_at=None

    def interrupt(self):
        self.previous=None
        self.observed_at=None
        self.player_actions.interrupt()

    def feed(self,frame,at):
        return self.apply(self.vision.scan(frame),at)

    def apply(self,o,at):
        previous=self.observation
        previous_at=self.observed_at
        self.observed_at=at
        self.observation=o
        g=self.game
        if o["phase"] in ("unknown","paused","idle","history","settlement") or o.get("obstructed"):
            self.player_actions.interrupt()
        signature=digest({k:v for k,v in o.items() if k not in ("ocr","ms","remaining_s","draft")})
        stable=signature==self.previous
        if not stable and self.previous and g.key and o["phase"]==g.g["phase"]:
            # One already confirmed rectangle blinking in/out is not a new fact.
            def non_board(frame):
                return {k:v for k,v in frame.items() if k not in
                        ("ocr","ms","remaining_s","draft","items")}
            stable=(non_board(previous)==non_board(o) and not o.get("errors") and
                    g.board_already_known(o.get("items",[])))
        if not stable and self.previous and o["phase"]=="clue_bid" and previous.get("phase")=="clue_bid":
            # No actionable quote depends on a button tick in ranking mode.
            # Don't cancel in-flight work just because one price changed.
            def basis(frame):
                return {k:v for k,v in frame.items() if k not in
                        ("ocr","ms","remaining_s","draft","actions")}
            def menu(frame):
                return {a["id"]:a.get("text") for a in frame["actions"] if a["action"]=="bid_clue"}
            current=menu(o)
            match=(set(current)=={1,2,3} and current==menu(previous)) or (
                g.ranking and g.key and current.items()<=g.rank_menu.items())
            stable=bool(current and match and
                        basis(previous)==basis(o) and not o["errors"] and o.get("remaining_s"))
        self.previous=signature
        self.stable=stable
        if not stable or o["phase"] in ("unknown","paused"):
            g.key=g.latest=None
            g.confirming=(o["phase"] in ("unknown",g.g["phase"]) and
                          not o.get("new_game") and not g.settled and
                          (not o.get("round") or o["round"]==g.g["round"]))
            if not stable:
                return None
        if o.get("actions") and (o.get("bounds") is None or o.get("spent") is None or
                                  not o.get("balance") or not o.get("remaining_s")):
            o["errors"].append("等待关键金额和时间确认")
        g.update(o)
        actions=[]
        if not g.errors and g.g["phase"]==o["phase"] and o["phase"] in ("buy","clue_bid","public","early","final"):
            actions=self.player_actions.observe(g.g,o,at,(previous,previous_at) if previous_at is not None else None)
        else:
            self.player_actions.interrupt()
        if o["phase"]=="unknown":
            g.confirming=True
        if not actions and self.shown==signature and (not g.key or g.key in self.seen):
            return None
        self.shown=signature
        request=g.key is not None and g.key not in self.seen
        if request:
            self.seen.add(g.key)
        event=dict(at=round(at,3),observation=o,request=request,state=g.payload(),errors=g.errors)
        if actions:
            event["player_actions"]=actions
        return event


def frames(path,fps):
    path=Path(path)
    if path.suffix.lower() in (".png",".jpg",".jpeg",".bmp"):
        img=cv2.imdecode(np.fromfile(path,dtype=np.uint8),1)
        if img is None:
            raise ValueError("图片读取失败")
        yield 0,img
        yield 0,img
        return
    video=cv2.VideoCapture(str(path),cv2.CAP_FFMPEG)
    if not video.isOpened():
        raise ValueError("无法打开视频")
    try:
        rate=video.get(cv2.CAP_PROP_FPS) or 30
        i=0
        target=0
        while video.grab():
            if i>=round(target):
                ok,img=video.retrieve()
                if ok:
                    yield i/rate,img
                target+=max(1,rate/fps)
            i+=1
    finally:
        video.release()


def replay(path,out,cfg):
    pipe=Pipeline(cfg)
    costs=[]
    count=0
    out=Path(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open("x",encoding="utf8") as file:
        for ts,img in frames(path,cfg["fps"]):
            start=time.perf_counter()
            event=pipe.feed(img,ts)
            costs.append(1000*(time.perf_counter()-start))
            if event:
                file.write(compact(event)+"\n")
                count+=event["request"]
    if not costs:
        raise ValueError("无可解码帧")
    return dict(frames=len(costs),requests=count,p50=round(float(np.median(costs)),2),
                p95=round(float(np.percentile(costs,95)),2))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("video")
    cli.add_argument("-o",default=f"runs/{time.time_ns()}.jsonl")
    args=cli.parse_args()
    print(args.o,replay(args.video,args.o,settings()))
