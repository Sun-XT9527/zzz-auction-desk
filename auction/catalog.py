from pathlib import Path
import json
import re
from decimal import Decimal
from difflib import SequenceMatcher

ROOT = Path(__file__).resolve().parents[1]
DB = json.loads((ROOT / "data/auction-data-3.4.json").read_text("utf8"))


def amount(s):
    s = s.strip().replace("，", ",").replace(" ", "")
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?万?", s):
        return None
    n = Decimal(s.rstrip("万").replace(",", "")) * (10000 if "万" in s else 1)
    return int(n) if n == int(n) and 0 <= n < 10**10 else None


def candidates(item, excluded=(), unassigned=None):
    keys = ("q", "cat", "w", "h", "price")
    known_cells = len(set(item.get("cells", [])))
    remaining = unassigned or {}
    rows = []
    for row in DB["items"]:
        if row["q"] in excluded or any(item.get(k) not in (None,row[k]) for k in keys):
            continue
        size = row["w"] * row["h"]
        # Visible cells are subtracted from a grade total only if their grade is known.
        needed = size - (known_cells if item.get("q") else 0)
        if size < known_cells or needed > remaining.get(row["q"],size):
            continue
        rows.append(row)
    prices = sorted(r["price"] for r in rows)
    summary = dict(count=len(rows), truncated=len(rows)>8,
                   prices=prices if len(rows)<=8 else None,
                   bounds=[prices[0],prices[-1]] if rows else None)
    if summary["truncated"]:
        groups = {}
        for row in rows:
            groups.setdefault(row["q"],[]).append(row["price"])
        summary["by_quality"] = {q:[len(p),min(p),max(p)] for q,p in groups.items()}
    return summary


def normalize(s):
    return re.sub(r"[^\w]", "", s).replace("藏品的", "藏品")


CATEGORIES = {r["cat"] for r in DB["items"]}
QUALITY = "CBASZ"
MEASURES = ("总占格数","总数量","总价值","平均单件价值","最高价值","每格均价")
NUMBER = r"[0-9][0-9,，]*(?:\.[0-9]+)?万?"


def parse_measure(token, measure):
    if measure in ("平均单件价值","每格均价"):
        token=token.replace("，",",")
        if re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?万?",token):
            x=Decimal(token.rstrip("万").replace(",",""))*(10000 if token.endswith("万") else 1)
            if x<10**10:
                return float(x) if x!=int(x) else int(x)
    return amount(token)


def clue(raw, source, rnd):
    text = re.split("[：:]", raw)[-1].strip().replace("轮康","轮廓")
    data = dict(text=text, source=source, round=rnd, type=None, value=None)
    canonical=text.replace("服饰日用","日用服饰").replace("，",",")
    # Keep decimals intact: punctuation removal before parsing turns 1.5万 into 15万.
    for c in DB["clues"]:
        pattern=c["text"].rstrip("。").replace("服饰日用","日用服饰").replace("，",",")
        pattern=re.escape(pattern).replace(re.escape("{0}"), "(.+?)").replace(re.escape("{1}"),"(.+?)")
        if re.fullmatch(pattern,canonical.rstrip("。“”")):
            data.update(template=c["id"], type="template")
            break
    grade=re.search(r"最高品质为([CBASZ])",canonical)
    reveal=re.search(r"已揭示(.+?)品类下全部藏品",canonical)
    if grade:
        data.update(type="最高品质",scope="全箱",value=grade[1])
    elif reveal:
        cats=reveal[1].split("、")
        if set(cats)<=CATEGORIES:
            data.update(type="整类揭示",categories=cats)
    elif "随机显示" in canonical:
        data["type"]="reveal"
    else:
        scope="全箱"
        size=re.search(r"占格恰好为(\d+)格",canonical)
        quality=re.search(r"([CBASZ])级藏品",canonical)
        if size:
            scope=f"{size[1]}格"
        elif quality:
            scope=quality[1]
        elif "随机1件" in canonical:
            scope="随机最高品质单件" if "最高品质" in canonical else "随机最大占格单件"
        else:
            scope=next((cat for cat in CATEGORIES if cat in canonical),scope)
        tail=canonical.replace("占格每格的均价","每格均价")
        measures=MEASURES+(("占格数","价值") if scope.startswith("随机") else ())
        m=re.search(r"("+"|".join(measures)+r")(?:为|是)?("+NUMBER+r")(?=[格件。元“”]|$)",tail)
        if m:
            data.update(scope=scope,type=m[1],value=parse_measure(m[2],m[1]))
    return data


def semantic_key(c):
    if c.get("scope") and c.get("value") is not None and not c["scope"].startswith("随机"):
        return (c["type"],c["scope"],c["value"])
    return normalize(c["text"])


def preview(text):
    # A near match can repair punctuation, never substitute a different quantity or grade.
    def key(t):
        return re.findall(r"\d+|[ZSABC]", t)
    text=text.replace("轮康","轮廓")
    pairs = [(SequenceMatcher(None, normalize(text), normalize(c["preview"])).ratio(), c["preview"])
             for c in DB["clues"] if key(text)==key(c["preview"])]
    score, result = max(pairs, default=(0, text))
    return result if score >= .95 else text
