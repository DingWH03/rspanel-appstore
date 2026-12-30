#!/usr/bin/env python3
"""Validate store metadata, templates, index consistency and optional signature envelope."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storelib import StoreError, collect_repo, format_index, validate_signature_file


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--require-signature", action="store_true")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    try:
        store, _, index = collect_repo(root)
        text = format_index(index)
        index_path = root / store.get("index", "index.json")
        if not index_path.exists():
            raise StoreError("index.json is missing; run scripts/build-index.py")
        if index_path.read_text(encoding="utf-8") != text:
            raise StoreError("index.json is out of date; run scripts/build-index.py")
        sig = validate_signature_file(root, store, index_path.read_bytes())
        if sig is not None and store.get("signing", {}).get("fingerprint") and sig.get("fingerprint") != store["signing"]["fingerprint"]:
            raise StoreError("signature file fingerprint does not match store fingerprint")
        if sig is None and args.require_signature:
            raise StoreError("rspanel-store.sig is required but missing")
        sig_note = f"signed ({sig['key_id']})" if sig else "unsigned (allowed for development/custom stores; official release must be signed)"
        print(f"OK: store={store['store_id']} apps={len(index['apps'])} versions={sum(len(a['versions']) for a in index['apps'])} signature={sig_note}")
        return 0
    except StoreError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
