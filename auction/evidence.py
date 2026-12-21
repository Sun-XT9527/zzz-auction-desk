"""Reconcile facts only. No probability or price estimation."""
from collections import defaultdict
from .catalog import QUALITY, MEASURES, DB

CAPACITY = 12 * 10


def coverage(items, clues):
    errors = []
    seen = defaultdict(set)
    occupied = set()
    for item in items:
        cells = set(item["cells"])
        if occupied.intersection(cells):
            errors.append("物件重复占格")
        occupied.update(cells)
        seen[item.get("q")].update(cells)

    totals = {}
    for c in clues:
        measure = c.get("type")
        scope = c.get("scope")
        value = c.get("value")
        if measure not in (*MEASURES, "最高品质") or not scope:
            continue
        if value is None:
            errors.append("线索数值不明")
            continue
        key = (measure, scope)
        if key in totals and totals[key] != value:
            errors.append(f"{scope}{measure}矛盾")
        totals[key] = value

    # A cell of unknown quality can already be part of a reported grade total.
    maximum = totals.get(("最高品质","全箱"))
    missing, excluded, counts = {}, set(), {}
    for q in QUALITY:
        cells = len(seen[q])
        total = totals.get(("总占格数",q))
        pieces = totals.get(("总数量",q))
        if cells:
            counts[q] = cells
        if maximum and QUALITY.index(q)>QUALITY.index(maximum):
            excluded.add(q)
            if cells or total or pieces:
                errors.append("品质超过已知最高等级")
        if pieces is not None and (pieces>CAPACITY or (not pieces and cells) or
                (total is not None and (pieces>total or bool(pieces)!=bool(total)))):
            errors.append(f"{q}级件数与占格冲突")
        if pieces==0:
            excluded.add(q)
        if total is None:
            continue
        if not cells<=total<=CAPACITY:
            errors.append(f"{q}级总占格数矛盾")
            continue
        missing[q] = total - cells
        if not missing[q]:
            excluded.add(q)

    minimum = max(len(occupied),sum(counts.values())+sum(missing.values()))
    if minimum>CAPACITY:
        errors.append("已知占格超出棋盘容量")
    if totals.get(("总数量","全箱"),0)>CAPACITY:
        errors.append("藏品数量超过棋盘容量")
    facts = dict(capacity=CAPACITY, visible_cells=len(occupied), visible_by_quality=counts,
                 visible_quality_unknown=len(seen[None]), unassigned_by_quality=missing,
                 min_additional_cells=max(0,minimum-len(occupied)))
    return facts, sorted(excluded), list(dict.fromkeys(errors))


def catalog_groups(facts):
    # Descriptive inventory ranges. No assumptions on drop rate or placement.
    groups={}
    for q, left in facts["unassigned_by_quality"].items():
        if not left:
            continue
        rows=[i for i in DB["items"] if i["q"]==q]
        sizes={}
        for i in rows:
            sizes.setdefault(i["w"]*i["h"],[]).append(i["price"])
        groups[q]={str(size):[min(ps),max(ps)] for size,ps in sizes.items()}
    return groups
