"""Build the one file to copy to the server: only what TOM needs, and no secrets.

    python deploy/server/pack.py               # code only
    python deploy/server/pack.py --with-data   # code + TOM's account, journal and settings

It writes deploy/server/dist/tom_server.zip. Nothing is sent anywhere.
"""

from __future__ import annotations

import os
import sys
import zipfile

APP_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(APP_DIR, "deploy", "server", "dist", "tom_server.zip")

FILES = (
    "news_sources.py", "news_sentiment.py", "nse_live.py", "stock_search.py", "virtual_trading.py",
    "fyers_feed.py", "nse_equities.json", "quest_app/tabs/tom.py",
    "tests/test_tom.py", "tests/test_news_sources.py",
)
OPTIONAL_FILES = ("nse_holidays.json",)
FOLDERS = ("tom", "deploy/server")
SKIP_DIRS = {"__pycache__", "dist"}
# Never packed, whatever folder they turn up in.
FORBIDDEN = ("secrets.toml", "fyers_token", "firebase_key", ".env")
UNIX_TEXT = (".sh", ".service", ".timer", ".txt")


def wanted(with_data: bool) -> list[str]:
    """Repository-relative paths to pack."""
    paths = list(FILES) + [p for p in OPTIONAL_FILES if os.path.exists(os.path.join(APP_DIR, p))]
    folders = list(FOLDERS) + (["tom_data"] if with_data else [])
    for folder in folders:
        for root, dirs, names in os.walk(os.path.join(APP_DIR, folder)):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in names:
                if not name.endswith((".pyc", ".lock", ".tmp")):
                    paths.append(os.path.relpath(os.path.join(root, name), APP_DIR).replace(os.sep, "/"))
    return sorted(set(paths))


def main(argv: list[str]) -> int:
    """Write the zip and list what went in."""
    paths = wanted("--with-data" in argv)
    bad = [p for p in paths if any(word in os.path.basename(p) for word in FORBIDDEN)]
    if bad:
        print("Refusing to pack possible secrets:", ", ".join(bad))
        return 1
    missing = [p for p in paths if not os.path.exists(os.path.join(APP_DIR, p))]
    if missing:
        print("Missing files:", ", ".join(missing))
        return 1
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            with open(os.path.join(APP_DIR, path), "rb") as fh:
                data = fh.read()
            if path.endswith(UNIX_TEXT):          # Windows line endings break Linux scripts
                data = data.replace(b"\r\n", b"\n")
            archive.writestr(path, data)
    print(f"{OUT}\n{len(paths)} files, {os.path.getsize(OUT) / 1024:.0f} KB"
          f"{' (includes TOM data)' if '--with-data' in argv else ''}. Nothing has been sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
