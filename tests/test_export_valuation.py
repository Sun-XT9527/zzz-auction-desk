import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from tools.export_valuation import export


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
