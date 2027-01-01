import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

from auction.catalog import CATEGORIES, candidates
from auction.category_icons import CategoryIcons, normalize_glyph
from tools import calibrate_icons


def patterns():
    glyphs = []
    for blocks in ((0,2,6), (0,1,8), (0,6,8), (1,4,6,8), (0,2,4,8), (2,3,6,7)):
        mask = np.zeros((42,42), dtype=np.uint8)
        for n in blocks:
            x, y = 8+(n%3)*10, 8+(n//3)*10
            mask[y:y+7,x:x+7] = 1
        glyphs.append(mask)
    return dict(zip(sorted(CATEGORIES), glyphs))


def test_six_categories_unknown_and_catalog_gate():
    masks = patterns()
    classifier = CategoryIcons({name: normalize_glyph(mask)[None] for name,mask in masks.items()})
    for name, mask in masks.items():
        assert classifier.classify(mask) == name
        assert classifier.classify(np.roll(mask, 2, axis=0)) == name
        assert classifier.classify(mask, CATEGORIES-{name}) is None
    assert classifier.classify(np.zeros((42,42), np.uint8)) is None
    names = sorted(masks)
    classifier.groups[names[1]] = classifier.groups[names[0]]
    assert classifier.classify(masks[names[0]]) is None
    item = dict(q="S", w=2, h=2, cells=[0,1,12,13])
    assert candidates(dict(item,cat="音像文件"))["count"] < candidates(item)["count"]


def test_local_calibration_and_held_out_validation(monkeypatch):
    root = Path(".research/icon-tests") / uuid4().hex
    root.mkdir(parents=True)
    bank = root/"category-icons.json"
    masks = patterns()
    train, test = root/"train.json", root/"test.json"
    monkeypatch.setattr(calibrate_icons, "labelled_glyphs", lambda manifest: iter(
        [("same-match" if manifest == train else "held-out", name, mask) for name,mask in masks.items()]
        + [("held-out", None, None)]))
    calibrate_icons.create(train,bank)
    assert CategoryIcons.load(bank) is not None
    assert calibrate_icons.verify(test,bank) == 0
    with pytest.raises(ValueError,match="原始对局"):
        calibrate_icons.verify(train,bank)
    with pytest.raises(FileExistsError):
        calibrate_icons.create(train,bank)
    data = json.loads(bank.read_text("utf8"))
    data["categories"].pop(next(iter(masks)))
    bank.write_text(json.dumps(data),encoding="utf8")
    assert CategoryIcons.load(bank) is None
    monkeypatch.setattr(calibrate_icons, "labelled_glyphs", lambda _: iter(
        [("example", name, mask) for name,mask in list(masks.items())[:2]]))
    with pytest.raises(ValueError,match="缺少校准样本"):
        calibrate_icons.create(train,root/"partial.json")
    assert not (root/"partial.json").exists()
