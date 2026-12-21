"""Initialize a checkout without copying private files from another machine."""
import argparse
import hashlib
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
REVISION = "06f729ce0f24a28b5867949737fe49e2df873a78"
NAME = "auction-data-3.4.json"
URL = f"https://raw.githubusercontent.com/Nerou2/auction-price-solver/{REVISION}/{NAME}"
EXPECTED = "ad53852f2cca334bf37338c036ff4feb18ae8447b063573729fa5c4e1c535816"


def prepare(root, source=None):
    catalog = root / "data" / NAME
    if catalog.exists():
        content = catalog.read_bytes()
    elif source is not None:
        content = source.read_bytes()
    else:
        with urlopen(URL, timeout=30) as response:
            content = response.read(1_000_001)
    if hashlib.sha256(content).hexdigest() != EXPECTED:
        raise ValueError("图鉴 SHA-256 与指定版本不符，未写入。请核对来源及文件内容。")
    if not catalog.exists():
        catalog.parent.mkdir(parents=True, exist_ok=True)
        with catalog.open("xb") as f:
            f.write(content)
    settings = root / "config" / "settings.json"
    if not settings.exists():
        template = settings.with_name("settings.example.json").read_bytes()
        with settings.open("xb") as f:
            f.write(template)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--catalog", type=Path, help="从本地图鉴文件初始化，无需联网")
    args = cli.parse_args()
    try:
        prepare(ROOT, args.catalog)
    except URLError as exc:
        raise SystemExit("无法下载固定版本图鉴。可使用 --catalog 指定本地文件。") from exc
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
    print("图鉴校验通过，保留已有本地设置。")
