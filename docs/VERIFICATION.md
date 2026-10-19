# Harness verification

**Release decision: BLOCKED.** The results below verify the implemented native
path, the offline foundation and real host-CLI fidelity on the development host,
and hosted CI ran the real Bubblewrap tests and the live native launch (stand-in
CLI) on ubuntu-24.04. They do not include acceptance on a supported non-root
Linux host outside CI or an authenticated provider run. The machine-readable record is [release-status.json](../release-status.json);
[RELEASE.md](RELEASE.md) lists the remaining acceptance work.

## Environment

macOS 27.0.1 arm64, Python **3.12.15** (pinned tools from `requirements-dev.txt`),
non-root account, no Bubblewrap. Claude Code **2.1.282** and Codex CLI
**0.163.0-alpha.10.2** were installed in the user's home (not trusted for the
product sandbox, which correctly refuses them). Recorded on 2026-10-19.
Hosted CI ran on GitHub's ubuntu-24.04 x86_64 image (see Hosted CI below).

## Commands and results

| Command | Result |
| --- | --- |
| `make check` | 15/15 checks passed: syntax, JSON, plugin schema/payload, Skills, 27 documented command routes, links, release identity, 47 asset hashes, pin references, scenarios, shell, workflow (`workflow_dispatch` only), ruff, pyright (0 errors). |
| `make test` (core group, isolated clean copy) | 188 run, **185 passed**, 0 failures, 0 errors, 3 skipped. |
| `make test-host` | 4 run, **4 passed** (real Claude Code and Codex). |
| `make test-rendering` | 2 run, **2 passed** (openpyxl 3.1.5, python-pptx 1.0.2). |
| `make test-all` (after `make setup-render`) | 194 run, **191 passed**, 0 failures, 0 errors, 3 skipped (the same Linux-only skips). |
| Coverage of `harness/project` | **85%** overall (coverage 7.10.7 in a scratch environment); lowest `runner.py` 75%, whose gaps are the live Linux Bubblewrap launch/probe paths. Measured on an earlier revision, before the `refine --dry-run` temporary-path fix and the static preflight revision; not re-measured. |
| `make probe-hosts` | All fidelity checks passed for both hosts ([host-fidelity.json](../evidence/host-fidelity.json)). |
| `make dist verify-dist` | See [distribution.json](../evidence/distribution.json). |

The three core skips are environment-dependent and are **not** passes:
the live native sandbox test (requires `HARNESS_LIVE_SANDBOX=1` on Linux), the
Linux-only root-refusal test, and the real Bubblewrap negative-test class (no
sandbox on macOS). Exact names are in [test-results.json](../evidence/test-results.json).

## What the tests establish

- **Native refinement flow (test doubles for CLI and sandbox only).** Real core,
  state, gateway, validation and adoption: Codex parallel and Claude sequential
  runs end with eligible candidates; unchanged, variable, budget-exhausted,
  credential-rejected and interrupted runs are never eligible; the live project is
  byte-identical until adoption; adoption and rollback preserve unrelated files;
  the request cap is never exceeded; the credential never reaches the sandbox
  environment or any stored artifact.
- **Gateway.** Hard request cap, token and estimated-cost limits, usage metering
  from SSE and JSON, conservative charging of partial responses, model pin,
  route/query allowlist, token revocation with in-flight abort and charge,
  credential exchange, upstream 401/403 stop, oversize bodies.
- **Sandbox contract.** The native Bubblewrap argv keeps `--unshare-all` and
  `--disable-userns`, binds only the gateway socket, mounts no host home and uses
  the native PATH; unsafe env, non-socket gateway paths, untrusted executables and
  an unavailable sandbox refuse before launch. The loopback forwarder relays to a
  Unix socket and propagates the exit status. Cancellation kills process groups.
- **Static preflight.** A check that cannot start in the sandbox, task text
  with a credential-shaped value and a host CLI outside the mounted directories
  are refused before any state write, check or model call; the dry run reports
  the check limits and the sizing advice.
- **Validation integrity.** Protected inputs are restored and added files in
  their directories removed; a control test shows the same tampering would
  otherwise fake an improvement. Claude sessions that exceed the tool profile are
  incomplete.

## Real host-CLI fidelity (zero cost)

With the production argv/env and a loopback fake provider, outside Bubblewrap:

| Check | Claude Code 2.1.282 | Codex 0.163.0-alpha.10.2 |
| --- | --- | --- |
| Rollout sends root instructions | yes (default setting sources) | yes |
| Rollout sends Skill metadata | yes | yes |
| Proposer ignores the harness under edit | yes (harness under `context/`, no Skill tool) | yes |
| Forwarder → gateway → provider completes | yes | yes |
| Gateway count equals upstream requests | yes | yes |
| Only upstream receives the credential | yes | yes |
| Installed plugin Skills loaded | yes | yes |
| Skills loaded after marketplace source removal | **no** (`cache-miss`) | yes (`plugin list` exits 1) |

Harness passes no `--setting-sources` flag. An explicit empty source list (the
original rollout profile) was observed to load neither CLAUDE.md nor project
Skills. The proposer is kept away from the harness under edit by its workspace
layout (`context/harness/`) and the missing Skill tool. A proposer that reads a
nested `context/harness/CLAUDE.md` may receive it as context; it is untrusted
data and every proposal still passes the surface validator and independent
validation.
Claude Code keeps retrying an upstream 401, so the gateway stops the run itself;
both CLIs stop after one non-retryable 400.

## Hosted CI

Manual run [39274083864](https://github.com/devsolux/harness/actions/runs/39274083864)
(`workflow_dispatch`, commit `ee516dd`, ubuntu-24.04 image 20261012.334.1,
runner 2.337.0) passed; details are in `evidence/hosted-ci.json`.

- `offline`: `make check` 15/15 (27 documented routes); `make test` 188 run,
  185 passed, 3 skipped (the live and real-sandbox tests run in
  `linux-confinement`; Claude Code is not installed); release status check;
  clean build and installed-wheel verification with an identical sdist rebuild.
- `linux-confinement`: Bubblewrap 0.9.0-1ubuntu0.3 with a `/usr/bin/bwrap`-only
  AppArmor user-namespace profile. The sandbox probe, all 24
  `test_project_runner` tests (including this revision's check-preflight and
  sandbox-visibility tests) and the live native launch through the gateway
  (stand-in CLI in root-owned `/usr/lib/harness-ci`, loopback provider, zero
  cost) passed.

The earlier manual run 39262223263 (commit `e1b63de`) passed the same jobs with
the previous counts (180 core tests, 22 runner tests). Two runs before it failed
and led to the fixes: 39258216072 (AppArmor restricted unprivileged user
namespaces, so the sandbox probe failed) and 39259464608 (the runner's
`/usr/local/bin` is world-writable, `root:root 777`, so the live test failed
closed on the stand-in CLI's directory).

## Not verified

Live acceptance on a supported non-root Linux host outside CI; the real Codex
CLI and Claude Code inside the sandbox; Codex inner-sandbox nesting;
authenticated provider traffic and real prices; model-quality improvement on
real tasks; public marketplace installation; upstream provenance. Earlier Linux
evidence (`sandbox-validation.json`,
`host-cli-validation.json`, `host-plugin-installation.json`, `baseline-tests.txt`)
describes the previous build and is kept as history.

## Evidence files

| File | Scope |
| --- | --- |
| `evidence/test-results.json` | Core, host and rendering group counts, skips and environment for this build. |
| `evidence/unit-tests.txt` | Core group log for this build. |
| `evidence/static-checks.json` | `make check` results and plugin drift check. |
| `evidence/hosted-ci.json` | Hosted CI run 39274083864: per-job results, test counts, runner and tool versions, the earlier passing run and the two failed runs. |
| `evidence/host-fidelity.json` | Real-CLI fidelity and plugin Skill-loading probes. |
| `evidence/distribution.json` | Wheel/sdist verification for this build. |
| `evidence/sandbox-validation.json` | Previous build: Linux sandbox attempt blocked by private `/proc` mount restriction. |
| `evidence/host-cli-validation.json`, `evidence/host-plugin-installation.json` | Previous build: Linux metadata and install checks (Claude 2.1.303, Codex 0.163.0). |
| `evidence/baseline-tests.txt` | Unmodified uploaded regression run. |
