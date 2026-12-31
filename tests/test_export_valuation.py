import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from tools.export_valuation import export, samples


def test_public_opportunity_and_announcement(monkeypatch):
    from auction.replay import Pipeline, settings
    monkeypatch.setattr("auction.replay.Vision", lambda: None)
    pipe = Pipeline(settings())
    events = []
    for i, (phase, actions) in enumerate([
        ("public", []),
        ("public", [dict(action="early_auction", cost=10000), dict(action="hold")]),
        ("early", []), ("settlement", []),
    ]):
        obs = dict(phase=phase, round=2, balance=100000, spent=0, bounds=[0, 200000],
                   remaining_s=10, actions=actions, errors=[])
        if phase == "settlement":
            obs["settlement"] = {"value": 123000}
        pipe.apply(obs, i)
        events.append(pipe.apply(obs, i + .2))
    assert [e["request"] for e in events] == [False, True, False, False]
    events[2]["request"] = True  # Even a mislabeled announcement is ineligible.
    rows = samples(events, "example", pipe.game.g["game_id"], 123000)
    assert [r["features"]["phase"] for r in rows] == ["public"]


def test_grouped_export():
    tmp_path = Path(".research/export-tests") / uuid4().hex
    tmp_path.mkdir(parents=True)
    source = tmp_path / "records.sqlite3"
    manifest = tmp_path / "manifest.json"
    output = tmp_path / "samples.jsonl"
    entry = dict(source=source.name, game_id="a", original_game_id="match", verified_box_value=120)
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE log(game_id,kind,data)")
        for at, phase in enumerate(("buy", "settlement", "buy")):
            state = dict(game_state=dict(game_id="a", phase=phase), previous_decision="private")
            obs = dict(phase=phase, settlement=dict(value=120) if phase == "settlement" else None)
            event = dict(state=state, observation=obs, at=at, request=True)
            db.execute("INSERT INTO log VALUES('a','replay',?)", (json.dumps(event),))
    for entries in ([entry, entry], [dict(entry, verified_box_value=90)]):
        manifest.write_text(json.dumps(entries))
        with pytest.raises(ValueError):
            export(manifest, output)
        assert not output.exists()
    manifest.write_text(json.dumps([entry]))
    assert export(manifest, output) == (1, 1)
    row = json.loads(output.read_text(encoding="utf-8"))
    assert row["at"] == 0 and row["box_value"] == 120
    assert "settlement" not in row["features"] and "previous_decision" not in row["features"]
