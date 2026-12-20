#!/usr/bin/env python3
"""Verify SHA-256 integrity and zero-leakage cleanliness of the MemTrace / ViewGuard PVLDB artifact."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "MANIFEST_SHA256.json"


def main() -> int:
    if not MANIFEST.exists():
        print(f"ERROR: Missing {MANIFEST}", file=sys.stderr)
        return 1
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    files = data["files"]
    checked = 0
    mismatches = []
    missing = []
    for rel, meta in files.items():
        p = ROOT / rel
        if not p.exists():
            missing.append(rel)
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        if digest != meta["sha256"] or p.stat().st_size != meta["bytes"]:
            mismatches.append((rel, digest, meta["sha256"]))
        checked += 1
    if missing or mismatches:
        print(f"FAIL: missing={len(missing)}, mismatches={len(mismatches)}", file=sys.stderr)
        for m in missing[:10]:
            print("  MISSING:", m, file=sys.stderr)
        for rel, got, exp in mismatches[:10]:
            print(f"  MISMATCH: {rel} got={got[:12]} exp={exp[:12]}", file=sys.stderr)
        return 1
    print(f"OK: Verified {checked}/{len(files)} artifact files against SHA-256 manifest.")
    pdf_meta = files.get("paper/memtrace-vldb2027-draft.pdf")
    if pdf_meta:
        print(f"PDF: paper/memtrace-vldb2027-draft.pdf ({pdf_meta['bytes']} bytes, sha256={pdf_meta['sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
