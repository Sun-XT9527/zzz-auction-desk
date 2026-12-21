import json

import cv2
import numpy as np
import pytest
from auction.replay import Pipeline,settings
from auction.catalog import ROOT
from auction.vision import Vision

LABEL_FILE=ROOT/"tests/labels.json"
LABELS=json.loads(LABEL_FILE.read_text("utf8")) if LABEL_FILE.is_file() else {}


def board_expectations():
    # Manual labels are cumulative. Later reveals replace the same top-left tile.
    expected={}
    for stage in json.loads((ROOT/"tests/board_labels.json").read_text("utf8")):
        for x,y,w,h,q,cat in stage["reveal"]:
            expected[x,y]=dict(w=w,h=h,q=q,cat=cat,complete=True,price=None,
                cells=[12*(y+j)+x+i for j in range(h) for i in range(w)])
        for t in stage["seconds"]:
            yield str(t),expected.copy()


BOARDS=dict(board_expectations()) if (ROOT/"tests/board_labels.json").is_file() else {}


def frame(t):
    path=ROOT/f".research/frames/{t}.png"
    if not path.exists():
        pytest.skip("先生成本地录像样本")
    return cv2.imdecode(np.fromfile(path,dtype=np.uint8),1)


@pytest.fixture(scope="module")
def vision():
    return Vision()


@pytest.mark.parametrize("t",LABELS.keys())
@pytest.mark.parametrize("size",[None,(1280,720),(1600,900),(2560,1440)])
def test_frame(t,vision,size):
    img=frame(t)
    if size:
        img=cv2.resize(img,size,interpolation=cv2.INTER_AREA)
    vision.cache.clear()
    o=vision.scan(img)
    o["items_count"]=len(o.get("items",[]))
    o["clue_count"]=len(o["clues"])
    o["costs"]=[a["cost"] for a in o["actions"] if a.get("id")]
    if o["clues"]:
        o["clue_value"]=o["clues"][0]["value"]
    for k,v in LABELS[t].items():
        assert o[k]==v, (k,o)
    if t in BOARDS:
        items=o["items"]
        observed={tuple(i["pos"]):{k:v for k,v in i.items() if k!="pos"} for i in items}
        assert len(observed)==len(items), "重复物件"
        assert observed==BOARDS[t]
    if t=="66":
        assert o["actions"]==[dict(action="pass")]


@pytest.mark.skipif("42" not in LABELS,reason="需要本地回放标注")
def test_resume():
    p=Pipeline(settings())
    image=cv2.resize(frame(42),(1280,720),interpolation=cv2.INTER_AREA)
    p.feed(image,0)
    event=p.feed(image,.2)
    assert event["observation"]["phase"]=="buy" and len(p.game.items)==LABELS["42"]["items_count"]
    p.feed(np.zeros_like(image),.4)
    assert p.game.key is None
    p.feed(frame(42),.6)
    p.feed(frame(42),.8)
    assert p.game.g["balance"]==LABELS["42"]["balance"] and len(p.game.items)==LABELS["42"]["items_count"]
