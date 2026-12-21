"""Export reviewed games as grouped, decision-time valuation samples."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def read_events(source, game_id):
    if source.suffix.lower() == ".jsonl":
        with source.open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                if event["state"]["game_state"]["game_id"] == game_id:
                    yield event
        return
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute(
            "SELECT data FROM log WHERE game_id=? AND kind IN ('live','replay') ORDER BY rowid",
            (game_id,),
        )
        for (data,) in records:
            yield json.loads(data)


def samples(events, group, game_id, value):
    rows = []
    labels = set()
    ended = False
    previous_at = -1
    for event in events:
        obs = event["observation"]
        state = event["state"]
        game = state["game_state"]
        if game["game_id"] != game_id or event["at"] < previous_at:
            raise ValueError(f"{group} 的记录顺序或对局标识异常")
        previous_at = event["at"]
        if obs["phase"] == "settlement":
            ended = True
            label = (obs.get("settlement") or {}).get("value")
            if label is not None:
                labels.add(label)
        if ended or event.get("request") is not True or event.get("errors") or obs.get("errors"):
            continue
        if game["phase"] != obs["phase"] or game["phase"] not in ("buy", "clue_bid", "final", "early"):
            continue
        features = {key: game.get(key) for key in (
            "room", "rules_version", "round", "phase", "entry_fee", "balance",
            "spent", "remaining_s", "bounds", "bids", "attempts", "self_initiated",
        )}
        for key in ("board_items", "known_clues", "board_coverage", "auction_history"):
            features[key] = state.get(key)
        rows.append(dict(original_game_id=group, at=event["at"], features=features,
                         box_value=value, schema_version=1))
    if labels != {value} or not rows:
        raise ValueError(f"{group} 缺少有效决策快照，或结算与核对值不一致")
    return rows


def export(manifest, output):
    entries = json.loads(manifest.read_text(encoding="utf-8-sig"))
    groups = set()
    sessions = set()
    rows = []
    for entry in entries:
        group = entry["original_game_id"].strip()
        game_id = entry["game_id"].strip()
        value = entry["verified_box_value"]
        if not group or not game_id or group in groups or game_id in sessions:
            raise ValueError("每个原始对局仅可选一个会话，标识不能为空或重复")
        if type(value) is not int or value <= 0:
            raise ValueError("需要已核对的正整数整箱价值")
        source = manifest.parent / entry["source"]
        rows.extend(samples(read_events(source, game_id), group, game_id, value))
        groups.add(group)
        sessions.add(game_id)
    if not rows:
        raise ValueError("清单为空")
    with output.open("x", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(groups), len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    games, count = export(args.manifest, args.output)
    print(f"{games} 个独立对局，{count} 条决策快照")
