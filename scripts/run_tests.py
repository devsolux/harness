#!/usr/bin/env python3
"""Run a test group in an isolated clean source copy and report exact counts.

Groups:
  core       every offline contract test (host fidelity and rendering excluded)
  host       real Claude Code / Codex fidelity probes; a missing CLI is a failure
  rendering  Office rendering tests; missing openpyxl/python-pptx is a failure
  all        everything; unavailable environment-dependent tests are skipped

The source is exported with the same positive inventory as build_release.py into
a private, symlink-free temporary directory, so stray local files, caches or a
writable checkout cannot influence the result. Nothing is installed.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

GROUPS = {
    "core": {"exclude": {"test_host_fidelity", "test_rendering"}, "require": None},
    "host": {"only": {"test_host_fidelity"}, "require": "host"},
    "rendering": {"only": {"test_rendering"}, "require": "rendering"},
    "all": {"exclude": set(), "require": None},
}

RUNNER = r"""
import json, sys, unittest
group = json.loads(sys.argv[1])
suite = unittest.defaultTestLoader.discover("tests", top_level_dir="tests")
selected = unittest.TestSuite()
def walk(item):
    if isinstance(item, unittest.TestSuite):
        for child in item:
            walk(child)
        return
    module = type(item).__module__.split(".")[-1]
    if "only" in group and module not in group["only"]:
        return
    if module in group.get("exclude", []):
        return
    selected.addTest(item)
walk(suite)
result = unittest.TextTestRunner(verbosity=2, stream=sys.stderr).run(selected)
print(json.dumps({
    "run": result.testsRun,
    "failures": [str(test) for test, _ in result.failures],
    "errors": [str(test) for test, _ in result.errors],
    "skipped": [[str(test), reason] for test, reason in result.skipped],
    "expected_failures": len(result.expectedFailures),
    "unexpected_successes": len(result.unexpectedSuccesses),
}))
"""


def _prerequisites(kind: str | None, group: str) -> list[str]:
    problems = []
    if group in ("core", "all"):
        # The pinned development tools (requirements-dev.txt) are part of the core suite:
        # without them the plugin-contract schema tests cannot even be imported.
        for module in ("jsonschema",):
            try:
                __import__(module)
            except ImportError:
                problems.append(
                    f"{module} is missing from {sys.executable}; run: make setup "
                    "(or pass PYTHON=/path/to/a/python-with-requirements-dev)"
                )
    if kind == "host":
        for host in ("claude", "codex"):
            if shutil.which(host) is None:
                problems.append(f"{host} is not installed; the host group requires both CLIs")
    if kind == "rendering":
        for module in ("openpyxl", "pptx"):
            try:
                __import__(module)
            except ImportError:
                problems.append(f"{module} is missing; run: make setup-render")
    return problems


def main(argv: list[str] | None = None) -> int:
    import build_release

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=sorted(GROUPS), default="core")
    parser.add_argument("--evidence", type=Path, help="Write the JSON summary to this file")
    parser.add_argument("--keep", action="store_true", help="Keep the isolated source copy")
    args = parser.parse_args(argv)
    group = GROUPS[args.group]
    problems = _prerequisites(group["require"], args.group)
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1
    if sys.version_info[:2] != (3, 12):
        print("warning: the supported runtime is Python 3.12", file=sys.stderr)
    base = Path(os.path.realpath(tempfile.gettempdir()))
    work = Path(tempfile.mkdtemp(prefix="harness-tests-", dir=base))
    try:
        source = work / "source"
        exported = build_release.clean_source(source)
        temporary = work / "tmp"
        temporary.mkdir(mode=0o700)
        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"}
        }
        environment.update(
            {
                "TMPDIR": str(temporary),
                "PYTHONDONTWRITEBYTECODE": "1",
                "XDG_STATE_HOME": str(work / "state"),
                "XDG_DATA_HOME": str(work / "data"),
            }
        )
        if group["require"] == "rendering":
            environment["HARNESS_REQUIRE_RENDERING"] = "1"
        selection = {key: sorted(value) for key, value in group.items() if key != "require"}
        started = time.monotonic()
        process = subprocess.run(
            [sys.executable, "-c", RUNNER, json.dumps(selection)],
            cwd=source,
            env=environment,
            stdout=subprocess.PIPE,
            text=True,
            timeout=3600,
        )
        seconds = round(time.monotonic() - started, 3)
        try:
            counts = json.loads(process.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            print("error: the test runner produced no result summary", file=sys.stderr)
            return 1
        failed = bool(counts["failures"] or counts["errors"] or process.returncode)
        if group["require"] and (counts["skipped"] or counts["run"] == 0):
            # An explicit environment group cannot pass by skipping.
            failed = True
        summary = {
            "group": args.group,
            "status": "failed" if failed else "passed",
            "tests_run": counts["run"],
            "passed": counts["run"]
            - len(counts["failures"])
            - len(counts["errors"])
            - len(counts["skipped"]),
            "failures": counts["failures"],
            "errors": counts["errors"],
            "skipped": counts["skipped"],
            "seconds": seconds,
            "exported_source_files": exported,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "uid": os.getuid(),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        print(json.dumps(summary, indent=2))
        if args.evidence:
            args.evidence.parent.mkdir(parents=True, exist_ok=True)
            args.evidence.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return 1 if failed else 0
    finally:
        if args.keep:
            print(f"kept isolated copy: {work}", file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
