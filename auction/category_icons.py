"""Read locally calibrated category glyphs. Weak matches remain unknown."""
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np

from .catalog import CATEGORIES

SIZE = 24
MAX_PER_CATEGORY = 20


def calibration_path():
    return Path(os.getenv("LOCALAPPDATA", ".")) / "AuctionDesk" / "category-icons.json"


def normalize_glyph(mask):
    mask = mask.astype(np.uint8)
    points = cv2.findNonZero(mask)
    if points is None:
        return None
    x, y, w, h = cv2.boundingRect(points)
    if min(w, h) < 5:
        return None
    scale = (SIZE - 4) / max(w, h)
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    glyph = cv2.resize(mask[y:y+h, x:x+w], (width, height), interpolation=cv2.INTER_NEAREST)
    left, top = (SIZE-width)//2, (SIZE-height)//2
    canvas = np.zeros((SIZE, SIZE), dtype=bool)
    canvas[top:top+height, left:left+width] = glyph
    return canvas


@dataclass
class CategoryIcons:
    groups: dict
    minimum: float = .70
    margin: float = .12

    @classmethod
    def load(cls, path=None):
        path = calibration_path() if path is None else Path(path)
        if not path.is_file():
            return None
        try:
            if path.stat().st_size > 128 * 1024:
                raise ValueError("calibration too large")
            data = json.loads(path.read_text("utf-8"))
            groups = data["categories"]
            if data["schema"] != 1 or set(groups) != CATEGORIES:
                raise ValueError("all six categories required")
            templates = {}
            for name, samples in groups.items():
                if not isinstance(samples, list) or not 1 <= len(samples) <= MAX_PER_CATEGORY:
                    raise ValueError("invalid sample count")
                masks = []
                for sample in samples:
                    if len(sample) != SIZE * SIZE // 4:
                        raise ValueError("invalid glyph length")
                    glyph = np.unpackbits(np.frombuffer(bytes.fromhex(sample), np.uint8)).reshape(SIZE, SIZE).astype(bool)
                    if not 15 <= int(glyph.sum()) <= (SIZE-4)**2:
                        raise ValueError("invalid glyph area")
                    masks.append(glyph)
                templates[name] = np.stack(masks)
            return cls(templates)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            logging.warning("品类校准文件无效，继续使用内置识别")
            return None

    def classify(self, mask, allowed=None):
        glyph = normalize_glyph(mask)
        if glyph is None:
            return None
        scores = []
        for name, templates in self.groups.items():
            intersection = np.count_nonzero(templates & glyph, axis=(1, 2))
            union = np.count_nonzero(templates | glyph, axis=(1, 2))
            scores.append((float((intersection / union).max()), name))
        scores.sort(reverse=True)
        score, name = scores[0]
        # Compare against all six first. Catalog constraints may veto a read,
        # but cannot turn a second-choice icon into a confident match.
        if score < self.minimum or score - scores[1][0] < self.margin:
            return None
        return name if allowed is None or name in allowed else None
