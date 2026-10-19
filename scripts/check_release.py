#!/usr/bin/env python3
"""Check release identity and expose unresolved gates; never publish artifacts."""

import argparse
import ast
import json
import tomllib
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-ready",
        action="store_true",
        help="Fail unless every recorded mandatory gate passed",
    )
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    status = json.loads((root / "release-status.json").read_text())
    versions = {"package": project["version"], "status": status["version"]}
    syntax = ast.parse((root / "harness/__init__.py").read_text())
    versions["runtime"] = next(
        ast.literal_eval(node.value)
        for node in syntax.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets
        )
    )
    for name, relative in (
        ("claude", "plugins/harness/.claude-plugin/plugin.json"),
        ("codex", "plugins/harness/plugin.json"),
    ):
        versions[name] = json.loads((root / relative).read_text())["version"]
    problems = []
    if set(versions.values()) != {"1.0.0"}:
        problems.append("Runtime/package/plugin/release versions do not agree on 1.0.0")
    if (
        project["name"] != "harness"
        or status["project"] != "Harness"
        or status["schema_version"] != 1
    ):
        problems.append("Invalid project identity or release schema")
    gates = status["gates"]
    if not gates or len({gate["id"] for gate in gates}) != len(gates):
        problems.append("Mandatory release gates must be nonempty and uniquely named")
    for gate in gates:
        if gate["status"] not in {"passed", "pending", "blocked"}:
            problems.append("Unknown gate status: " + gate["id"])
        evidence = root / gate["evidence"]
        if not evidence.resolve().is_relative_to(root) or not evidence.is_file():
            problems.append("Missing local gate evidence: " + gate["id"])
    outstanding = [gate for gate in gates if gate["status"] != "passed"]
    ready = not problems and not outstanding
    if status["release_ready"] is not ready:
        problems.append("release_ready disagrees with mandatory gate results")
    print(
        json.dumps(
            {
                "versions": versions,
                "release_ready": ready,
                "problems": problems,
                "outstanding_gates": outstanding,
            },
            indent=2,
        )
    )
    return 1 if problems or (args.require_ready and not ready) else 0


if __name__ == "__main__":
    raise SystemExit(main())
