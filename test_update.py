#!/usr/bin/python3
"""Quickly test updating Chrome bookmarks directly without calling the Claude API."""
import json
import pathlib
import sys
import urllib.request

BASE_DIR = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
TOKEN_PATH = BASE_DIR / ".bridge_token"


def main():
    port = 47821
    if CONFIG_PATH.exists():
        port = int(json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("port", 47821))

    if not TOKEN_PATH.exists():
        print("No .bridge_token found. Make sure Chrome is open with Bookmark Claude loaded.")
        sys.exit(1)

    token = TOKEN_PATH.read_text(encoding="utf-8").strip()
    titles = sys.argv[1:] if len(sys.argv) > 1 else ["Slot 1 ready", "Slot 2 ready", "Slot 3 ready"]

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/update",
        data=json.dumps({"titles": titles, "partial": False}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Bridge-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        print(resp.read().decode("utf-8"))


if __name__ == "__main__":
    main()
