#!/usr/bin/env python3
"""Remove only the repository's .build/ and dist/ directories.

dist/ holds locally built (unpublished) artifacts; rebuild them with
``make dist``/``make package``. Symlinked targets and every other path are refused.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = (".build", "dist")


def main() -> int:
    status = 0
    for name in TARGETS:
        path = ROOT / name
        if path.is_symlink():
            print(f"refused: {name} is a symlink; remove it manually", file=sys.stderr)
            status = 1
            continue
        if not path.exists():
            continue
        if not path.is_dir() or path.resolve().parent != ROOT:
            print(f"refused: {name} is not a directory inside the checkout", file=sys.stderr)
            status = 1
            continue
        shutil.rmtree(path)
        print(f"removed {name}/")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
