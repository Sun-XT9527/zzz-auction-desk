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
files = [path for path in app.rglob("*") if path.is_file()]
for path in files:
    if (path.is_symlink() or path.name.lower().startswith(".env")
            or path.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".log", ".jsonl",
                                       ".mp4", ".mkv", ".mov", ".avi", ".png", ".jpg", ".jpeg"}
            or ".research" in path.relative_to(app).parts):
        raise SystemExit("Unexpected local file in the build. Use a clean build directory.")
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
