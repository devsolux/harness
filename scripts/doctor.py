#!/usr/bin/env python3
"""Report development and host capabilities. Read-only: installs and changes nothing.

Runs the product's own ``harness doctor`` in-process (sandbox probe included) and
adds the developer view: interpreter, pinned tools, optional extras, host CLIs and
their versions (``--version`` only; no model call), sandbox launchers and git/gh.
``--strict`` exits nonzero when a development prerequisite for ``make check`` /
``make test`` is missing.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _version(argv: list[str]) -> str | None:
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"}
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = (result.stdout or result.stderr).strip()
    return text.splitlines()[0][:200] if result.returncode == 0 and text else None


def _tool(name: str) -> dict:
    beside = Path(sys.executable).with_name(name)
    path = str(beside) if beside.is_file() else shutil.which(name)
    return {"path": path, "version": _version([path, "--version"]) if path else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    from harness.project import cli

    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
        runtime_status = cli.main(["doctor", "--json"])
    runtime = json.loads(output.getvalue())
    modules = {
        name: importlib.util.find_spec(module) is not None
        for name, module in (
            ("jsonschema", "jsonschema"),
            ("build", "build"),
            ("openpyxl", "openpyxl"),
            ("python-pptx", "pptx"),
        )
    }
    report = {
        "python": {
            "executable": sys.executable,
            "version": platform.python_version(),
            "supported": sys.version_info[:2] == (3, 12),
            "virtualenv": sys.prefix != sys.base_prefix,
        },
        "platform": platform.platform(),
        "dev_tools": {name: _tool(name) for name in ("ruff", "pyright")},
        "python_modules": modules,
        "hosts": {
            name: {"path": shutil.which(name), "version": _tool(name)["version"]}
            for name in ("claude", "codex")
        },
        "sandbox_launchers": {name: shutil.which(name) for name in ("bwrap", "prlimit")},
        "git": {name: shutil.which(name) for name in ("git", "gh")},
        "runtime_doctor": {"exit_code": runtime_status, "result": runtime},
    }
    missing = []
    if not report["python"]["supported"]:
        missing.append("Python 3.12 (run: make setup BOOTSTRAP_PYTHON=python3.12)")
    for name, tool in report["dev_tools"].items():
        if tool["path"] is None:
            missing.append(f"{name} (run: make setup)")
    for name in ("jsonschema", "build"):
        if not modules[name]:
            missing.append(f"{name} (run: make setup)")
    report["missing_dev_prerequisites"] = missing
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Python      {report['python']['version']} ({sys.executable})")
        for name, tool in report["dev_tools"].items():
            print(f"{name:11} {tool['version'] or 'missing'}")
        for name, present in modules.items():
            print(f"{name:11} {'present' if present else 'missing'}")
        for name, host in report["hosts"].items():
            print(f"{name:11} {host['version'] or 'not installed'}")
        sandbox = runtime.get("sandbox", {})
        print(f"sandbox     {'available' if sandbox.get('available') else sandbox.get('reason')}")
        print(f"native      enabled={runtime.get('native_execution_enabled')}")
        for item in missing:
            print(f"missing     {item}")
    return 1 if args.strict and missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
