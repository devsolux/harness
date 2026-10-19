#!/usr/bin/env python3
"""Record zero-cost fidelity evidence for the installed Claude Code / Codex CLIs.

For each host this runs the real binary with Harness's production argv and
environment against a loopback fake provider and records whether:
  * a rollout sends the candidate root instructions and Skill metadata,
  * the proposer profile does not load the harness under edit,
  * the forwarder -> gateway -> provider chain works while the CLI holds only a
    revocable session token and the upstream alone receives the credential, in
    both authentication modes (API key and subscription sign-in),
  * the shared plugin Skills are loaded when installed into a disposable host
    home, and whether loading survives removal of the marketplace source.

No real provider, account, credential or network is used and the user's own host
configuration is never touched. By default the CLI runs outside Bubblewrap, so that
is not sandbox acceptance and says nothing about model quality. With ``--sandbox``
(Linux with a passing sandbox probe and trusted system installs, for example the
workspace image) each CLI instead runs inside Bubblewrap through ``runner.run_native``,
the forwarder and the gateway, and Codex's own command sandbox is checked to fail
closed inside the outer namespace.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


def main(argv: list[str] | None = None) -> int:
    from support import host_fidelity

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "evidence/host-fidelity.json")
    parser.add_argument("--host", action="append", choices=("claude", "codex"))
    parser.add_argument("--allow-missing", action="store_true")
    parser.add_argument(
        "--sandbox",
        action="store_true",
        help="Run each CLI inside Bubblewrap (run_native, forwarder, gateway) instead of directly",
    )
    args = parser.parse_args(argv)
    if args.sandbox:
        return _sandbox_mode(args, host_fidelity)
    hosts = {}
    failed = []
    for host in args.host or ("claude", "codex"):
        result = host_fidelity.probe(host, auth_mode="api_key")
        if result.get("available"):
            # The same CLI with the subscription profile: Claude's OAuth bearer token,
            # Codex's ChatGPT backend with the account id; placeholder credentials only.
            result["subscription"] = host_fidelity.probe(host, auth_mode="subscription")
            result["plugin"] = host_fidelity.plugin_probe(host, ROOT)
            if (
                not result["passed"]
                or not result["subscription"]["passed"]
                or not result["plugin"]["skills_loaded_when_installed"]
            ):
                failed.append(host)
        elif not args.allow_missing:
            failed.append(host)
        hosts[host] = result
    record = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "hosts": hosts,
        "passed": not failed,
        "failed_hosts": failed,
        "scope": "Real host CLIs with production argv/env and the real gateway/forwarder "
        "against a loopback fake provider, in both authentication modes (API key, and the "
        "subscription profiles with placeholder sign-ins). No Bubblewrap, real credential, "
        "provider or billable request. Not sandbox acceptance, not authenticated native "
        "refinement, not model quality.",
    }
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    # Shipped evidence must not carry local account or temporary paths.
    for local, placeholder in (
        (os.path.realpath(tempfile.gettempdir()), "$TMPDIR"),
        (tempfile.gettempdir(), "$TMPDIR"),
        (str(Path.home()), "~"),
    ):
        text = text.replace(local, placeholder)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(json.dumps({"output": str(args.output), "passed": not failed, "failed": failed}))
    return 1 if failed else 0


def _scrubbed(record: dict) -> str:
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    for local, placeholder in (
        (os.path.realpath(tempfile.gettempdir()), "$TMPDIR"),
        (tempfile.gettempdir(), "$TMPDIR"),
        (str(Path.home()), "~"),
    ):
        text = text.replace(local, placeholder)
    return text


def _sandbox_mode(args: argparse.Namespace, host_fidelity) -> int:
    import shutil

    from harness.project import runner
    from harness.project.errors import HarnessError

    status = runner.probe_sandbox()
    if not status.available:
        print(f"error: sandbox unavailable: {status.reason}", file=sys.stderr)
        return 1
    hosts = {}
    failed = []
    for host in args.host or ("claude", "codex"):
        found = shutil.which(host)
        if found is None:
            hosts[host] = {"host": host, "available": False, "reason": f"{host} is not installed"}
            if not args.allow_missing:
                failed.append(host)
            continue
        try:
            executable = str(runner.trusted_native_executable(found))
        except HarnessError as exc:
            hosts[host] = {"host": host, "available": False, "reason": str(exc)}
            failed.append(host)
            continue
        modes = {}
        for auth_mode in ("api_key", "subscription"):
            report = host_fidelity.sandbox_probe(host, executable, auth_mode=auth_mode)
            checks = {
                "session_complete": report["ok"] and report["complete"],
                "final_message_matches": report["final_message_matches"],
                "root_instruction_sent": report["root_instruction_sent"],
                "skill_description_sent": report["skill_description_sent"],
                "gateway_counted_requests": report["gateway_requests"]
                == report["upstream_requests"]
                and report["gateway_requests"] >= 1,
                "credential_only_upstream": report["upstream_received_real_credential"]
                and not report["cli_environment_had_credential"],
            }
            if host == "claude":
                checks["tool_profile_honoured"] = report["tool_profile_honoured"]
            if auth_mode == "subscription":
                checks["account_id_forwarded"] = report["account_id_forwarded"]
            modes[auth_mode] = {
                "checks": checks,
                "passed": all(checks.values()),
                "session": {k: v for k, v in report.items() if k != "stderr_excerpt"},
            }
        entry = {
            "host": host,
            "available": True,
            "executable": executable,
            "version": host_fidelity._version(executable),
            "auth_modes": modes,
            "checks": {
                f"{mode}_{name}": value
                for mode, data in modes.items()
                for name, value in data["checks"].items()
            },
            "passed": all(data["passed"] for data in modes.values()),
        }
        if host == "codex":
            inner = host_fidelity.codex_inner_sandbox_probe(executable)
            entry["inner_sandbox"] = inner
            entry["checks"]["inner_sandbox_fails_closed"] = (
                not inner["ok"] and not inner["command_ran"]
            )
            entry["passed"] = all(entry["checks"].values())
        if not entry["passed"]:
            failed.append(host)
        hosts[host] = entry
    record = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "sandbox": status.to_dict(),
        "container": runner.container_context(),
        "hosts": hosts,
        "passed": not failed,
        "failed_hosts": failed,
        "scope": "Real host CLIs inside Bubblewrap through runner.run_native, the in-sandbox "
        "forwarder and the real gateway against a loopback fake provider: one text turn per "
        "host and authentication mode (API key, and the subscription profile with a "
        "placeholder sign-in) with the production rollout argv and environment, plus Codex's "
        "own command sandbox checked to fail closed inside the outer namespace. No real "
        "credential, provider or billable request; not authenticated native refinement, not "
        "model quality, and a container is not a supported release host.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(_scrubbed(record), encoding="utf-8")
    print(json.dumps({"output": str(args.output), "passed": not failed, "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
