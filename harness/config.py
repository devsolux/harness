"""Settings the retained Propose-Probe-Compose core still reads.

Importing Harness never reads a .env file or uses the invoking project's cwd. Product
authorization, budgets and credentials live in harness.project, not here. The research
substrates, benchmarks and their dependency pins were removed; the paths below only keep
the core's research proposer channels well-formed and are never provisioned by Harness.
"""

from __future__ import annotations

import os
from pathlib import Path


def env(name: str, default=None):
    """Env override where a set-but-empty variable is the same as an unset one."""
    return os.environ.get(name) or default


def _absolute_setting(name: str, default: Path) -> Path:
    value = env(name)
    return Path(value).expanduser().absolute() if value else Path(default)


DATA_HOME = _absolute_setting("XDG_DATA_HOME", Path.home() / ".local/share")
STATE_HOME = _absolute_setting("XDG_STATE_HOME", Path.home() / ".local/state")
DEPENDENCIES = _absolute_setting("HARNESS_DEPENDENCIES_DIR", DATA_HOME / "harness" / "dependencies")

VERTEX_PROJECT = env("GOOGLE_CLOUD_PROJECT", env("HARNESS_VERTEX_PROJECT", ""))
VERTEX_REGION = env("GOOGLE_CLOUD_LOCATION", "global")
IMPROVER_MODEL = env("HARNESS_IMPROVER_MODEL", env("HARNESS_SOLVER_MODEL", ""))

OPENCODE_DIR = DEPENDENCIES / "opencode"
BUN = DEPENDENCIES / "tools" / "node_modules" / ".bin" / "bun"

DEFAULT_PROPOSER_CHANNEL = "opencode"
PROPOSER_MODEL_BY_CHANNEL = {"opencode": IMPROVER_MODEL, "claude_cli": IMPROVER_MODEL}
PHASE_WIDTH = 2
TRANSPORT_ATTEMPTS = 2
PROPOSER_CONCURRENCY = 2
