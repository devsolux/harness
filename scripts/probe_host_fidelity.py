#!/usr/bin/env python3
"""Record zero-cost fidelity evidence for the installed Claude Code / Codex CLIs.

For each host this runs the real binary with Harness's production argv and
environment against a loopback fake provider and records whether:
  * a rollout sends the candidate root instructions and Skill metadata,
  * the proposer profile does not load the harness under edit,
  * the forwarder -> gateway -> provider chain works while the CLI holds only a
    revocable session token and the upstream alone receives the credential,
  * the shared plugin Skills are loaded when installed into a disposable host
    home, and whether loading survives removal of the marketplace source.

No real provider, account, credential or network is used and the user's own host
configuration is never touched. The CLI runs outside Bubblewrap here, so this is
not sandbox acceptance and says nothing about model quality.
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
    args = parser.parse_args(argv)
    hosts = {}
    failed = []
    for host in args.host or ("claude", "codex"):
        result = host_fidelity.probe(host)
        if result.get("available"):
            result["plugin"] = host_fidelity.plugin_probe(host, ROOT)
            if not result["passed"] or not result["plugin"]["skills_loaded_when_installed"]:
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
        "against a loopback fake provider. No Bubblewrap, credential, provider or billable "
        "request. Not sandbox acceptance, not authenticated native refinement, not model "
        "quality.",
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


if __name__ == "__main__":
    raise SystemExit(main())
