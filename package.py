"""Build a local Windows bundle with the runtime notices and installer."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
import argparse
from tools.prepare import EXPECTED, NAME

root = Path(__file__).parent
cli=argparse.ArgumentParser()
cli.add_argument("--hud",action="store_true")
hud=cli.parse_args().hud
app = root / ("dist/HUD-0.4.1/AuctionDesk" if hud else "dist/AuctionDesk")
if not (app/"AuctionDesk.exe").is_file():
    raise SystemExit("Build AuctionDesk before packaging.")
defaults = (root/"config/settings.example.json").read_bytes()
for filename in ("settings.example.json", "settings.json"):
    cfg = app/"_internal/config"/filename
    if not cfg.is_file() or cfg.read_bytes() != defaults:
        raise SystemExit("Rebuild with the example settings before packaging.")
if hashlib.sha256((app/"_internal/data"/NAME).read_bytes()).hexdigest() != EXPECTED:
    raise SystemExit("Unexpected catalog in the build.")
private_directories = {".research", "recordings", "captures", "logs", "exports"}
private_file_extensions = {
    ".sqlite", ".sqlite3", ".db", ".log", ".jsonl",
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".wav", ".flac",
    ".png", ".jpg", ".jpeg", ".key", ".pfx", ".p12",
}
database_sidecars = tuple(
    extension + ending
    for extension in (".sqlite", ".sqlite3", ".db")
    for ending in ("-wal", "-shm", "-journal")
)
public_config_dir = Path("_internal/config")

files = []
for path in app.rglob("*"):
    if path.is_symlink() or path.is_junction():
        raise SystemExit("Linked files or directories cannot be packaged.")
    if not path.is_file():
        continue
    relative = path.relative_to(app)
    name = path.name.lower()
    is_local_config = (
        name.startswith("settings") and path.suffix.lower() == ".json"
        and relative not in {public_config_dir/"settings.json", public_config_dir/"settings.example.json"}
    )
    if (name.startswith(".env") or path.suffix.lower() in private_file_extensions
            or name.endswith(database_sidecars) or is_local_config
            or private_directories.intersection(part.lower() for part in relative.parts[:-1])):
        raise SystemExit("Unexpected local file in the build. Use a clean build directory.")
    files.append(path)
target = root / ("dist/AuctionDesk-HUD-0.4.1.zip" if hud else "dist/AuctionDesk-0.1.zip")
with ZipFile(target,"w",compression=ZIP_DEFLATED, compresslevel=3) as archive:
    for path in files:
        archive.write(path,path.relative_to(app.parent))
    for path in [root/"Install.ps1",root/"README.md",root/"requirements.lock",
                 root/"docs/architecture.md",root/"docs/项目规范与目标.md",root/"docs/export.example.json"]:
        archive.write(path,path.relative_to(root))
    site=root/".venv/Lib/site-packages"
    for folder in site.glob("*.dist-info"):
        for path in folder.rglob("*"):
            if path.is_file() and any(k in path.name.lower() for k in ("license","notice","copying")):
                archive.write(path,Path("licenses")/path.relative_to(site))
with ZipFile(target) as archive:
    assert archive.testzip() is None
    assert archive.read("AuctionDesk/_internal/data/auction-data-3.4.json")== (root/"data/auction-data-3.4.json").read_bytes()
    assert not any("/.research/" in p or p.endswith((".png",".mp4",".sqlite3")) for p in archive.namelist())
print(target,target.stat().st_size,hashlib.sha256(target.read_bytes()).hexdigest())
