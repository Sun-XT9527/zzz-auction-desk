"""Synthetic edge cases. No game imagery or external services required."""
import cv2
import numpy as np
import pytest

from auction.vision import board
from auction.state import Game
from auction.replay import settings


@pytest.mark.parametrize("gap", [False,True])
def test_filled_tile_needs_continuous_outline(gap):
    frame=np.zeros((1080,1920,3),np.uint8)
    tile=frame[240:302,270:332]
    tile[:]=120
    cv2.rectangle(tile,(1,1),(60,60),(245,245,245),3)
    if gap:
        for x in range(9,54,12):
            tile[:6,x:x+6]=120
    item,=board(frame)
    assert item["cells"]==[0]
    assert item["complete"] is (not gap)
    assert (item["w"],item["h"])==((None,None) if gap else (1,1))


def test_missing_corner_is_not_an_observed_cell():
    frame=np.zeros((1080,1920,3),np.uint8)
    frame[240:370,270:332]=130
    frame[240:302,270:400]=130
    item,=board(frame)
    assert item["cells"]==[0,1,12]
    assert not item["complete"] and item["w"] is item["h"] is None


def test_partial_reveal_does_not_move_or_shrink_item():
    g=Game(settings())
    whole=dict(cells=[0,1],pos=[0,0],w=2,h=1,complete=True)
    g.merge_board([whole,dict(cells=[1],pos=[1,0],complete=False)])
    assert g.items[1]["pos"]==[0,0]
    g=Game(settings())
    g.merge_board([dict(cells=[0,1,2],complete=False),whole])
    assert g.errors and not g.items[1]["complete"]
