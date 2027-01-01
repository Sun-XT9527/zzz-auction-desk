"""Create or verify a local six-category calibration from manually labelled frames."""
import argparse
from collections import Counter
import json
from pathlib import Path

import cv2
import numpy as np

from auction.catalog import CATEGORIES
from auction.category_icons import CategoryIcons, MAX_PER_CATEGORY, calibration_path, normalize_glyph
from auction.vision import board


def labelled_glyphs(manifest):
    entries = json.loads(manifest.read_text("utf-8-sig"))
    for entry in entries:
        frame = cv2.imdecode(np.fromfile(manifest.parent / entry["frame"], np.uint8), cv2.IMREAD_COLOR)
        if frame is None or abs(frame.shape[1] / frame.shape[0] - 16/9) > .02:
            raise ValueError("需要可解码的 16:9 对局帧")
        frame = cv2.resize(frame, (1920,1080))
        glyphs = {}
        board(frame, glyphs=glyphs)
        for label in entry["labels"]:
            category = label.get("category")
            if category is not None and category not in CATEGORIES:
                raise ValueError("品类名称与图鉴不一致")
            mask = glyphs.get((label["col"], label["row"]))
            yield label.get("match"), category, mask


def create(manifest, output):
    encoded = {name: set() for name in CATEGORIES}
    sources = set()
    for match, category, mask in labelled_glyphs(manifest):
        if category is None:
            continue
        if not isinstance(match, str) or not match.strip():
            raise ValueError("训练样本必须标明原始对局")
        glyph = normalize_glyph(mask) if mask is not None else None
        if glyph is None:
            raise ValueError("标注位置没有完整图标")
        sources.add(match)
        encoded[category].add(np.packbits(glyph).tobytes().hex())
    missing = sorted(name for name, samples in encoded.items() if not samples)
    if missing:
        raise ValueError("缺少校准样本：" + "、".join(missing))
    if any(len(samples) > MAX_PER_CATEGORY for samples in encoded.values()):
        raise ValueError(f"每类最多保留 {MAX_PER_CATEGORY} 个代表性样本")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        json.dump({"schema": 1, "categories": {name: sorted(encoded[name]) for name in sorted(encoded)},
                   "matches": sorted(sources)}, handle, ensure_ascii=False)


def verify(manifest, calibration):
    classifier = CategoryIcons.load(calibration)
    if classifier is None:
        raise ValueError("校准文件不可用")
    matches = set(json.loads(calibration.read_text("utf-8"))["matches"])
    counts = Counter()
    for match, expected, mask in labelled_glyphs(manifest):
        if not isinstance(match, str) or not match.strip() or match in matches:
            raise ValueError("验证样本需来自未参与校准的原始对局")
        actual = classifier.classify(mask) if mask is not None else None
        counts[expected, actual] += 1
    if not counts:
        raise ValueError("没有验证样本")
    for (expected, actual), count in counts.items():
        print(f"{expected or '未知'} → {actual or '未知'}  {count}")
    missing = CATEGORIES - {expected for expected, _ in counts}
    if missing:
        print("本次未覆盖：" + "、".join(sorted(missing)))
    return int(bool(missing) or not any(expected is None for expected, _ in counts)
               or any(actual is not None and expected != actual for expected, actual in counts)
               or any(counts[name, name] == 0 for name in CATEGORIES))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("--calibration", type=Path, default=calibration_path())
    cli.add_argument("--verify", action="store_true")
    opts = cli.parse_args()
    try:
        if opts.verify:
            raise SystemExit(verify(opts.manifest, opts.calibration))
        create(opts.manifest, opts.calibration)
        print("已生成本机校准文件。先使用独立录像验证，再用于实战。")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(str(exc)) from None
