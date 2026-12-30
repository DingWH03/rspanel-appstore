#!/usr/bin/env python3
"""Validate the store repository and build index.json deterministically."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storelib import StoreError, collect_repo, format_index


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--check", action="store_true", help="fail if index.json is missing or out of date")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    try:
        store, _, index = collect_repo(root)
        text = format_index(index)
        out = root / store.get("index", "index.json")
        if args.check:
            if not out.exists():
                print(f"ERROR: {out.name} is missing", file=sys.stderr)
                return 1
            if out.read_text(encoding="utf-8") != text:
                print(f"ERROR: {out.name} is out of date; run scripts/build-index.py", file=sys.stderr)
                return 1
            print(f"index OK: {len(index['apps'])} apps, {sum(len(a['versions']) for a in index['apps'])} versions")
        else:
            out.write_text(text, encoding="utf-8")
            print(f"wrote {out.name}: {len(index['apps'])} apps, {sum(len(a['versions']) for a in index['apps'])} versions")
        return 0
    except StoreError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
