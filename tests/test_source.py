"""Privacy guard and deterministic, offline checkout initialization."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest

from tools import check_source, prepare


@pytest.fixture
def checkout(monkeypatch):
    root = Path(".research/setup-tests") / uuid4().hex
    (root / "config").mkdir(parents=True)
    (root / "config/settings.example.json").write_bytes(b'{"example":true}\n')
    source = root / "fixture.json"
    source.write_bytes(b'{"items":[]}')
    monkeypatch.setattr(prepare, "EXPECTED", hashlib.sha256(source.read_bytes()).hexdigest())
    monkeypatch.setattr(prepare, "urlopen", lambda *a, **kw: pytest.fail("Unexpected download"))
    return root, source


def test_prepare_offline_with_existing_settings(checkout):
    root, source = checkout
    prepare.prepare(root, source)
    assert (root / "data" / prepare.NAME).read_bytes() == source.read_bytes()
    settings = root / "config/settings.json"
    assert settings.read_bytes() == (root / "config/settings.example.json").read_bytes()
    settings.write_bytes(b'{"custom":true}')
    prepare.prepare(root)
    assert settings.read_bytes() == b'{"custom":true}'


def test_prepare_rejects_wrong_version_without_overwriting(checkout):
    root, source = checkout
    bad = root / "bad.json"
    bad.write_bytes(b"mismatch")
    with pytest.raises(ValueError, match="SHA-256"):
        prepare.prepare(root, bad)
    catalog = root / "data" / prepare.NAME
    assert not catalog.exists() and not (root / "config/settings.json").exists()
    catalog.parent.mkdir()
    catalog.write_bytes(b"existing")
    with pytest.raises(ValueError, match="SHA-256"):
        prepare.prepare(root, source)
    assert catalog.read_bytes() == b"existing"


@pytest.mark.parametrize("path", [
    "config/settings.json", "data/example.json", "tests/labels.json", "runs/export.jsonl",
    ".env", "dist/archive.zip", "auction/private.sqlite3", "docs/capture.png", "tests/test_a.py.bak",
])
def test_rejects_non_source_files(path):
    assert check_source.inspect_file(path, b"") == ["unexpected file"]


@pytest.mark.parametrize("data", [
    b"ghp_" + b"x" * 32,
    b"sk-" + b"x" * 22,
    b"Bearer " + b"y" * 22,
    b"password=" + b"M" * 14,
    b"user" + b"@example.invalid",
    b"Q" + b":/Users/fixture",
    b"9" * 32,
    b"\0",
    b"\xff",
])
def test_rejects_sensitive_content(data):
    assert check_source.inspect_file("app.py", data)


def test_example_only_accepts_public_defaults():
    name = "config/settings.example.json"
    data = (check_source.ROOT / name).read_bytes()
    assert not check_source.inspect_file(name, data)
    cfg = json.loads(data)
    for changed in (dict(cfg, key="demo"), dict(cfg, endpoint="https://example.invalid")):
        assert "unreviewed defaults" in check_source.inspect_file(name, json.dumps(changed).encode())


def test_guard_checks_the_index_not_the_working_tree(monkeypatch, capsys):
    data = b"ghp_" + b"q" * 35

    def index(*args):
        if args == ("ls-files", "--stage", "-z"):
            return b"100644 entry 0\tapp.py\0"
        assert args == ("cat-file", "blob", "entry")
        return data

    monkeypatch.setattr(check_source, "git", index)
    assert check_source.main() == 1
    output = capsys.readouterr()
    assert "access token" in output.err and data.decode() not in output.err + output.out
