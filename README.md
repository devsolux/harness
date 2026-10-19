# Harness

**Harness optimizes the system, not the model.**

**Evidence-driven agent-harness refinement for Claude Code and Codex CLI.**

**Primary target:** Linux / Python 3.12 · **License:** See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE)

**Languages:** **English** · [Deutsch](README.DE.md) · [Türkçe](README.TR.md)

> [!IMPORTANT]
> **Release status: BLOCKED — not production-ready.** Native Codex and Claude Code refinement is **implemented** end to end (sandboxed host execution, credential-isolated provider gateway, hard request limits, independent validation, digest-bound adoption) and its host fidelity was verified with the real CLIs against a loopback provider. Hosted CI passed, including the Bubblewrap sandbox tests and a live native launch with a stand-in CLI on Ubuntu 24.04. It has **not** yet passed live acceptance on a supported non-root Linux host with an authenticated provider, and source-rights review and public publication are still open. See the [release gates](docs/RELEASE.md) and [verification evidence](docs/VERIFICATION.md).

## Overview

Harness evaluates the **instructions and configuration surrounding a coding agent**, rather than retraining model weights or replacing the agent. It makes changes to an agent's working setup **measurable, reproducible, and subject to developer approval**.

Supported instruction surfaces are `AGENTS.md` and `.agents/skills/<name>/SKILL.md` for Codex, and `CLAUDE.md` and `.claude/skills/<name>/SKILL.md` for Claude Code, limited to the files you list. Harness preserves the upstream **Propose–Probe–Compose** research core and adds one local Python runtime, shared host Skills, strict project boundaries, native host execution, independent validation and a separate adoption gate.

### Why use Harness?

- **Evidence over intuition:** a candidate is compared with the unchanged baseline using fresh native rollouts and the same approved checks.
- **Controlled experiments:** candidate files, rollouts and evidence stay outside your working project.
- **Explicit ownership:** selection is not permission to apply a change; only you can approve adoption.
- **Enforced limits:** wall time, sessions, concurrency and provider requests are hard limits outside the model; token and estimated-cost limits are enforced between requests.
- **One product core, two hosts:** the same runtime and `setup` / `refine` / `review` Skills drive Claude Code and Codex CLI.

## How it works

```text
Developer: project + task + approved files + acceptance checks + limits
                           |
                 Harness CLI / preflight (sandbox, host binary, budget, credential)
                           |
        Existing core: baseline -> Propose -> Probe -> Compose -> Select
                           |
     Native host sessions (Codex CLI or Claude Code) in Bubblewrap, no network
                 |                                   |
     loopback forwarder  -->  provider gateway (holds the credential,
                              caps requests, meters tokens and cost)
                           |
     Independent validation: fresh baseline and candidate rollouts + approved checks
                           |
          Eligibility (improved / unchanged / regressed / indeterminate)
                           |
              Review exact diff -> explicit adoption -> safe rollback
```

The original research core owns proposal, probing, composition and experimental selection. The product layer owns **scope validation, execution policy, the sandbox and gateway, evidence, eligibility and adoption**. Neither the model nor a plugin Skill can authorize spend, widen scope or change your live project.

**Important distinction:** at `k=1` the core selects the only final trivially. That is **not** evidence of improvement. A candidate is eligible only when independent baseline-versus-candidate validation shows every approved check passing for the candidate, at least one baseline failure fixed, no regression and consistent repetitions. Otherwise Harness reports **No demonstrated improvement**.

## Capability and release status

| Area | State in this package | Important limitation |
| --- | --- | --- |
| Python runtime | Versioned wheel, `harness` CLI, structured JSON errors | Primary target Linux / Python 3.12 |
| Native Codex refinement | Implemented: `refine --allow-model-calls` | Live Linux + authenticated acceptance not yet recorded |
| Native Claude Code refinement | Implemented: separate rollout and proposer profiles | Live Linux + authenticated acceptance not yet recorded |
| Provider gateway | Credential isolation, hard request cap, token/cost limits, model pin | Cost is an estimate from configured prices, not a billing cap |
| Host fidelity | Real CLIs load candidate instructions and Skills (Claude with its default setting sources; no `--setting-sources` flag); proposer ignores the harness under edit | Verified with a loopback provider outside Bubblewrap and, in the Linux workspace image, inside it |
| Existing-candidate evaluation | Repeated baseline/candidate checks | Needs a working Linux sandbox |
| Review and adoption | Sealed records, diff review, typed digest, backups, rollback/recovery | Never automatic |
| Plugin packaging | One shared Skill payload, Claude and Codex catalogs | Public Git-marketplace install unverified |

## Requirements

- **Python 3.12** on Linux. Other versions and platforms are not production-supported.
- An installed, version-matched Harness wheel.
- For `evaluate` and native `refine`: a **non-root Linux account** with a working **Bubblewrap** sandbox that passes `harness doctor`. Missing isolation fails closed; there is no unsafe fallback.
- On **macOS** (Apple silicon or Intel) or a Linux host without Bubblewrap: the **Linux workspace image** (`make docker-build`, then `harness-docker` in place of `harness`). It runs the unchanged runtime with Bubblewrap on Ubuntu 24.04 inside Docker; the container is a Linux host substitute, not a sandbox. See [INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).
- For native `refine`: a **root-owned system install** of the host CLI below `/usr` or `/opt` (user-writable installs such as `~/.local/bin` are refused), your **Claude.ai or ChatGPT subscription sign-in** (`harness login claude` or `harness login codex`, the default) or a provider **API key** you export in your own terminal, and a reviewed `native` configuration section.
- Plugin installation does **not** install the Python runtime, the host CLI or credentials.

## Quick start: offline runtime

Verify the artifacts against a **trusted release checksum** before installing:

```bash
sha256sum --check SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install dist/harness-*-py3-none-any.whl
.venv/bin/harness --version
.venv/bin/harness doctor --json
.venv/bin/harness demo --mode parallel --k 1 --json
```

`doctor` is read-only and returns a nonzero status when native prerequisites are missing. The demo makes no model calls and does not modify the invoking project. The runtime has no mandatory third-party Python dependencies.

## Quick start on macOS: the Linux workspace image

`evaluate`, native `refine` and adoption need the Linux sandbox, so on macOS the
installed `harness` refuses them. From a checkout with Docker Desktop running:

```bash
make docker-build
make docker-doctor
harness-docker doctor --json
harness-docker login claude   # or: harness-docker login codex
```

`docker-build` builds `harness:1.0.0` (and a `-dev` image for the test suite) from
the wheel `make dist` just produced: Ubuntu 24.04 for the host's own architecture
(arm64 or amd64), system Bubblewrap and `prlimit`, and root-owned installs of Claude
Code 2.1.292 and Codex CLI 0.163.0 that pass the runtime's trusted-executable checks.
`harness-docker` (installed with the wheel) runs the unchanged `harness` command inside
that image: it mounts the project, task, configuration and candidate at their real
absolute paths (read-only unless the command adopts or restores), keeps run state in
the named volume `harness-state` and subscription sign-ins in the volume `harness-auth`,
passes API keys by variable name only to `doctor` and `refine`, and gives the
container no network except for `login` and a model-calling `refine`. Prefix every command in the sections below with
`harness-docker` instead of `harness`; `diff`, `adopt`, `rollback` and `recover`
additionally need `--mount /absolute/project` before the command (`:ro` suffices for
`diff`), because their run record, not the command line, names the project. The container is a Linux host substitute:
Bubblewrap inside it remains the sandbox, and the Docker daemon is root-equivalent on
the host. Details and troubleshooting: [INSTALL.md](docs/INSTALL.md).

## Working with a project

### 1. Create and review a configuration

```bash
harness init --project /absolute/project --host codex
harness init --project /absolute/project --host codex --native-model MODEL \
  --output /absolute/work/harness-config.json
```

The first command **prints** an offline configuration; the second writes a new file with a reviewable `native` section and never overwrites an existing file. Both propose the project's top-level `README.md` and every file below `tests/` as inputs (the test files also as `protected_paths`, without following symlinks) and list in `missing_paths` every proposed input that does not exist; add each source file your checks import. Review the task, the exact `input_paths`, `editable_paths` and `protected_paths`, the acceptance commands, the repetitions, and every budget field. `init` writes `native.auth_mode: subscription` (add `--auth-mode api_key` for a key). In `api_key` mode you must enter the provider's **current token prices** and a nonzero `budget.max_estimated_cost_usd`; native execution is refused while they are zero. With a subscription they may stay zero, because the plan meters usage.

| Field | Meaning |
| --- | --- |
| `budget.max_wall_seconds` | Hard wall-clock limit for the whole run |
| `budget.max_model_calls` | Hard provider-request cap, counted by the gateway before forwarding |
| `budget.max_estimated_cost_usd` | Estimated-cost cap from observed tokens and configured prices |
| `budget.max_concurrency` | Hard limit on concurrent native sessions |
| `native.max_sessions` | Hard limit on native CLI sessions (rollouts, proposals, validation) |
| `native.max_total_tokens` | Token cap, enforced between requests |
| `native.auth_mode` | `subscription` (default): the Claude.ai or ChatGPT sign-in stored by `harness login`, metered by the plan; or `api_key` |
| `native.credential_env` | `api_key` mode: name (never value) of the API-key variable: `OPENAI_API_KEY`/`CODEX_API_KEY` (Codex), `ANTHROPIC_API_KEY` (Claude) or `HARNESS_<NAME>_API_KEY`. Subscription mode: `CLAUDE_CODE_OAUTH_TOKEN` for Claude, unset for Codex |
| `native.credential_file` | Optional absolute path of the sign-in file (default `~/.config/harness/claude-oauth-token`; Codex: `$CODEX_HOME/auth.json`) |
| `protected_paths` | Approved inputs (normally the acceptance tests) restored before every validation check |

Only explicitly listed instruction files are editable. Directory entries, globs, symlinks, secrets, hooks, MCP settings and other host configuration are outside the permitted surface. Validation commands are **argument arrays**, not shell strings.

### 2. Preview refinement without executing it

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

The dry run validates scope, prints the session forecast, every enforced limit and a sizing summary, previews the approved checks against the sandbox contract, and lists native readiness problems and advice. It makes **no model calls, runs no project command and writes no state**.

### 3. Run native refinement (explicitly authorized)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

Sign in once with `harness login claude` or `harness login codex` (or, in `api_key` mode, export the credential named by `native.credential_env` in your own terminal) first. Harness runs the unchanged baseline, the existing Propose–Probe–Compose recursion and selection, and then independent validation: fresh, interleaved native rollouts of the baseline and the selected candidate, each followed by the approved checks in a network-denied sandbox. Without `--allow-model-calls` nothing that bills your key or draws on your plan runs. The credential stays in the parent process; each sandboxed session gets a revocable token. A non-default `native.upstream_base_url` additionally requires `--allow-upstream HOST`. The live project is not written.

### 4. Evaluate an existing candidate

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

This compares a candidate you already have, using the same approved checks and no model calls.

### 5. Inspect, adopt, or roll back

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Adoption and rollback display the exact diff and require you to type its **full digest in the controlling terminal**. There is no `--yes` switch and no model-provided authorization. Changed approved files block adoption; edits to adopted files block rollback. Unrelated project files are preserved. State defaults to `${XDG_STATE_HOME:-~/.local/state}/harness`; reuse any `--state-dir` you choose.

## Claude Code and Codex plugin installation

The plugin contains one canonical `setup` / `refine` / `review` Skill payload with host-specific manifests. **These are intended public install commands, not a claim of a published or verified public release:**

```bash
# Claude Code — after verified public publication
claude plugin marketplace add https://github.com/devsolux/harness
claude plugin install harness@devsolux-harness

# Codex CLI — after verified public publication
codex plugin marketplace add devsolux/harness
codex plugin add harness@devsolux-harness
```

From a checkout, `make install-claude-local` / `make install-codex-local` first stage a self-contained marketplace outside the checkout (`make stage-marketplace`). Real Claude Code 2.1.282 stops loading a locally installed plugin when its marketplace directory disappears, so the checkout itself is never registered. Both hosts were observed loading all three shared Skills; see [INSTALL.md](docs/INSTALL.md).

## Security and trust boundaries

- **Approved scope:** exact paths and argv checks; traversal, symlinks, unsupported surfaces and secret-bearing inputs are rejected.
- **Isolation:** native sessions and checks run in Bubblewrap with separate namespaces and no network; a worktree or copy is not a sandbox.
- **Credentials:** never written, logged or passed to the sandbox; the gateway injects them upstream and only to the provider's host.
- **Limits:** requests, sessions, concurrency and wall time are hard; tokens and estimated cost are enforced between requests; a cost estimate is not a provider billing cap.
- **Human authority:** eligibility is separate from adoption; approval is bound to the reviewed diff and current files.
- **Safe failure:** interrupted, partial, tampered or unverifiable evidence never becomes an improvement.

Read the complete [security model](docs/SECURITY.md) and [architecture](docs/ARCHITECTURE.md).

## Development and verification

```bash
make setup
make check
make test
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup` creates `.venv` with Python 3.12 and the pinned tools; `check` runs syntax, schema, route, link, scenario, ruff and pyright checks; `test` runs the core group in an isolated clean source copy; `test-host` runs the zero-cost real-CLI fidelity probes; `dist` and `verify-dist` build and verify the wheel and sdist; `docker-build` and `docker-test` build the Linux workspace image from that wheel and run every test group inside it, including the Linux-only sandbox tests and the live native launch.

**Recorded on this delivery's development host (macOS arm64, Python 3.12.15):** core group 221 run, 212 passed, 9 environment skips; host fidelity 6/6 with Claude Code 2.1.282 and Codex 0.163.0-alpha.10.2 (API-key and subscription profiles); `make test-all` 227 run, 218 passed, 9 Linux-only skips; `make check` 14/14; 85% coverage of the product layer (earlier revision). Inside the Linux workspace image (Docker Desktop, arm64, Claude Code 2.1.292 and Codex 0.163.0): `make docker-test` 228 run, 228 passed, 0 skips, including the Bubblewrap tests, the live native launch and both real CLIs running inside Bubblewrap through the gateway in both authentication modes, and `harness-docker evaluate` of the shipped example reports `improved`. See [VERIFICATION.md](docs/VERIFICATION.md) for exact commands and limits.

**Not verified:** live acceptance on a supported non-root Linux host outside CI, authenticated provider traffic, public marketplace installation and complete upstream provenance. These are release blockers, not successes.

## Documentation and release readiness

| Document | Purpose |
| --- | --- |
| [Installation](docs/INSTALL.md) | Runtime, native host setup, plugin installation |
| [Architecture](docs/ARCHITECTURE.md) | Components, native data flow, evidence |
| [Security](docs/SECURITY.md) | Sandbox, gateway, credentials, limits, approval |
| [Verification](docs/VERIFICATION.md) | Recorded results and the limits of the evidence |
| [Release checklist](docs/RELEASE.md) | Outstanding gates and required acceptance |
| [`release-status.json`](release-status.json) | Machine-readable release status |

**Bottom line:** Harness now implements native, sandboxed, budget-limited refinement of Claude Code and Codex harnesses with independent validation and approval-gated adoption. It is **BLOCKED** for production until live Linux and authenticated acceptance are recorded.
