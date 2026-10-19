# Bundled third-party research code

**Research only. These reference executors are outside the Harness product
runtime's confinement boundary. Some retained runners explicitly bypass host
permission, sandbox, or hook-trust checks.** An operator must independently
verify an isolated research environment before running them. The
`HARNESS_ALLOW_REFERENCE_EXECUTION=1` acknowledgement required by
`harness-research` is not a sandbox and does not make a direct runner invocation
safe. Product commands and plugin Skills must not use these runners as a
fallback. See [Research experiments](../docs/EXPERIMENTS.md).

This directory contains derived benchmark runners, patches for their pinned
upstream versions, and preserved upstream license notices. These research
assets are included in wheels so explicit benchmark setup also works outside a
source checkout. They are not executed by product installation or discovery.

| Directory | Source |
|---|---|
| `jb_runner/` | Job-Bench/job-bench-eval |
| `lab_runner/` | harveyai/harvey-labs |
| `wb_runner/` | Tencent/workbuddy-bench |
| `patches/` | Adaptation patches applied to pinned upstream repositories |
| `licenses/` | License copies covering those patches |

Each runner retains its `LICENSE` and `PROVENANCE.md`. Research logic belongs in
`harness/core/`; benchmark interfaces belong in `harness/benchmarks/`.
Explicit research setup downloads upstream checkouts and data under the absolute
`HARNESS_DEPENDENCIES_DIR`, or by default
`$XDG_DATA_HOME/harness/research/dependencies` (falling back to
`$HOME/.local/share/harness/research/dependencies`). It does not select the
invoking project's working directory as a default. See
[Research setup](../docs/SETUP.md) for separate data and run paths.

Retained bypass-capable reference launchers include:

- `jb_runner/run_benchmark_codex_cli_adapt.sh`
- `lab_runner/adapt_runs_cx/run_codex_lab.py`
- `wb_runner/agents/codex_agent.py`
- `wb_runner/agents/oc_agent.py`

Their execution behavior has not been silently changed during the fresh Harness
cleanup. Native host and independent container enforcement must be established
before any paid or network-enabled research run.

Run `python scripts/check_provenance.py` before and after a deliberate asset
change. Investigate unexplained mismatches, record the source delta and old/new
hashes, and update only the affected manifest entry. Do not regenerate the
whole manifest to accept unknown bytes.
