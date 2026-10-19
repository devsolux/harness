#!/usr/bin/env python3
"""Compare the pinned upstream research dependencies with their latest commits.

Reads the pin table in dependencies/PINNED.md, checks it against the authoritative
pins in harness/config.py, and asks each public upstream for the current commit of
its default branch with a read-only ``git ls-remote``. For every repository it prints
"Up to Date" when the pin matches, otherwise the latest commit. Nothing is fetched,
checked out or modified; updating a pin stays a deliberate, reviewed change.

Exit status: 0 when every repository was checked (outdated pins are reported, not
failures, unless ``--strict``); 1 when PINNED.md and harness/config.py disagree, an
upstream cannot be reached, or ``--strict`` finds an outdated pin.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PINNED = ROOT / "dependencies" / "PINNED.md"
_ROW = re.compile(r"^\|\s*([A-Za-z0-9._-]+)\s*\|\s*`([0-9a-f]{40})`\s*\|\s*$")


def pinned_table() -> dict[str, str]:
    """Repository -> commit from the PINNED.md table."""
    pins = {}
    for line in PINNED.read_text(encoding="utf-8").splitlines():
        match = _ROW.match(line.strip())
        if match:
            pins[match.group(1)] = match.group(2)
    return pins


def latest(url: str, timeout: float) -> tuple[str, str]:
    """(default branch, commit) of ``url``'s HEAD, read with git ls-remote."""
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false"}
    result = subprocess.run(
        ["git", "ls-remote", "--symref", url, "HEAD"],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=environment,
    )
    if result.returncode:
        raise RuntimeError((result.stderr.strip().splitlines() or ["git ls-remote failed"])[-1])
    branch, commit = "HEAD", ""
    for line in result.stdout.splitlines():
        if line.startswith("ref: ") and line.endswith("\tHEAD"):
            branch = line[5:].split("\t", 1)[0].removeprefix("refs/heads/")
        elif re.fullmatch(r"[0-9a-f]{40}\tHEAD", line):
            commit = line.split("\t", 1)[0]
    if not commit:
        raise RuntimeError("the remote reported no HEAD commit")
    return branch, commit


def main(argv: list[str] | None = None) -> int:
    from harness import config

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable results")
    parser.add_argument("--strict", action="store_true", help="Exit 1 if any pin is outdated")
    parser.add_argument("--timeout", type=float, default=30, help="Seconds per remote")
    args = parser.parse_args(argv)
    if shutil.which("git") is None:
        print("error: git is required for make outdated", file=sys.stderr)
        return 1
    table = pinned_table()
    problems = []
    if table != config.DEPENDENCY_PINS:
        problems.append(
            "dependencies/PINNED.md disagrees with harness/config.py DEPENDENCY_PINS: "
            f"PINNED.md={table} config={config.DEPENDENCY_PINS}"
        )
    results = []
    for name, pinned in sorted(config.DEPENDENCY_PINS.items()):
        url = config.DEPENDENCY_ORIGINS[name]
        row = {"repository": name, "url": url, "pinned": pinned}
        try:
            branch, commit = latest(url, args.timeout)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            row.update(status="Unavailable", error=str(exc)[:300])
            problems.append(f"{name}: {row['error']}")
        else:
            row.update(branch=branch, latest=commit)
            row["status"] = "Up to Date" if commit == pinned else "Outdated"
        results.append(row)
    outdated = [row for row in results if row["status"] == "Outdated"]
    if args.json:
        print(json.dumps({"results": results, "problems": problems}, indent=2))
    else:
        for row in results:
            if row["status"] == "Up to Date":
                print(f"{row['repository']:16} {row['pinned'][:12]}  Up to Date")
            elif row["status"] == "Outdated":
                print(
                    f"{row['repository']:16} {row['pinned'][:12]}  Outdated: latest {row['latest']}"
                    f" ({row['branch']})"
                )
            else:
                print(f"{row['repository']:16} {row['pinned'][:12]}  Unavailable: {row['error']}")
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        if outdated:
            print(
                f"\n{len(outdated)} pin(s) behind upstream. Updating is a reviewed change: "
                "harness/config.py, dependencies/PINNED.md, the patches and provenance."
            )
    if problems or (args.strict and outdated):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
