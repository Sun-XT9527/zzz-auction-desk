"""Check the staged Git tree without displaying matching lines or secrets."""
import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
FILES = {
    ".gitattributes", ".gitignore", "Install.ps1", "README.md", "app.py", "build.ps1",
    "package.py", "pytest.ini", "requirements.lock", "config/rules.json",
    "config/settings.example.json", "docs/architecture.md", "docs/export.example.json",
    "docs/项目规范与目标.md", "tools/check_source.py", "tools/export_valuation.py",
    "tools/hud_test.py", "tools/install_test.ps1", "tools/prepare.py", "tools/samples.py",
    "tools/video_test.py",
    "tools/calibrate_icons.py",
}
MODULE = re.compile(r"(?:auction/[a-z_][a-z_0-9]*|tests/test_[a-z_0-9]+)\.py")
RULES = {
    "private key": r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    "access token": r"\b(?:gh[pousr]_|github_pat_|sk-[a-z]*-?|AKIA|ASIA|LTAI)[A-Za-z0-9_-]{14,}",
    "literal credential": r"""(?i)\b(?:api[_-]?key|password|passwd|access[_-]?token|client[_-]?secret|cookie)["']?\s*[:=]\s*["']?[a-z0-9_./+=-]{12,}""",
    "authorization header": r"(?i)\b(?:basic|bearer)\s+[a-z0-9_.+/-]{12,}",
    "URL credentials": r"(?i)\b(?:https?|ssh|ftp)://[^\s/]+@",
    "email": r"(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}",
    "local path": r'(?i)(?:\b[a-z]:[\\/]+(?!Windows")|/(?:home|users)/[^/\s]+/|\\\\[^\\\s]+\\Users\\)',
    "session id": r"(?i)(?<![a-f0-9])(?:[a-f0-9]{32}|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})(?![a-f0-9])",
    "personal number": r"(?i)(?:\buid[\s:=]*\d{7,}|(?<!\d)1[3-9]\d{9}(?!\d))",
}
PATTERNS = {label: re.compile(regex) for label, regex in RULES.items()}


def inspect_file(name, data):
    if name not in FILES and not MODULE.fullmatch(name):
        return ["unexpected file"]
    if b"\0" in data or len(data) > 512 * 1024:
        return ["binary or oversized file"]
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ["non-UTF-8 file"]
    issues = [label for label, regex in PATTERNS.items() if regex.search(content)]
    if name == "config/settings.example.json":
        expected = {
            "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
            "model": "qwen3.8-flash",
            "key_env": "DASHSCOPE_API_KEY",
            "window": "绝区零",
            "room": "新贵场",
            "risk": "均衡偏稳健",
        }
        numeric = set("entry_fee fps timeout reserve max_requests min_request_seconds "
                      "max_connect_retries frame_ttl opacity x y".split())
        try:
            cfg = json.loads(content)
            if (not isinstance(cfg, dict) or set(cfg) != expected.keys() | numeric
                    or any(cfg[key] != value for key, value in expected.items())
                    or any(type(cfg[key]) not in (int, float) for key in numeric)):
                issues.append("unreviewed defaults")
        except ValueError:
            issues.append("invalid example JSON")
    return issues


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main():
    entries = git("ls-files", "--stage", "-z").split(b"\0")
    count = 0
    rejected = 0
    for entry in entries:
        if not entry:
            continue
        meta, raw_name = entry.split(b"\t", 1)
        mode, oid, stage = meta.decode("ascii").split()
        name = raw_name.decode("utf-8", errors="replace")
        count += 1
        if stage != "0" or mode not in {"100644", "100755"}:
            issues = ["unmerged or non-regular file"]
        else:
            issues = inspect_file(name, git("cat-file", "blob", oid))
        if issues:
            rejected += 1
            label = name if name in FILES or MODULE.fullmatch(name) else f"entry #{count}"
            print(label, ", ".join(issues), file=sys.stderr)
    print(f"Checked {count} staged files, rejected {rejected}.")
    return int(rejected > 0 or count == 0)


if __name__ == "__main__":
    sys.exit(main())
