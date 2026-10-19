#!/usr/bin/env python3
"""Verify the release's runner and patch files against dependencies/ASSETS.json."""

import hashlib
import json
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    try:
        expected = json.loads((root / "dependencies/ASSETS.json").read_text())
        failures = []
        for name, digest in expected.items():
            path = root / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                failures.append(name)
    except (OSError, ValueError) as exc:
        print(f"Provenance check failed: {exc}")
        return 1
    if failures:
        print("Changed or missing release assets: " + ", ".join(failures))
        return 1
    print(f"PASS: {len(expected)} release asset checksums")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
