import sys
from pathlib import Path
import json
import cv2

labels=Path("tests/labels.json")
if not labels.exists() or len(sys.argv)!=2:
    raise SystemExit("请准备本地 tests/labels.json，再执行 python -m tools.samples 录像文件")
dest=Path(".research/frames")
dest.mkdir(parents=True,exist_ok=True)
video=cv2.VideoCapture(sys.argv[1],cv2.CAP_FFMPEG)
if not video.isOpened():
    raise ValueError("无法打开录像")
for t in json.loads(labels.read_text("utf8")):
    video.set(cv2.CAP_PROP_POS_MSEC,int(t)*1000)
    ok,image=video.read()
    if not ok:
        raise ValueError(t)
    cv2.imencode(".png",image)[1].tofile(dest/f"{t}.png")
video.release()
