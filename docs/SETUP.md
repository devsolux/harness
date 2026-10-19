# Research benchmark setup

This guide covers the optional research benchmark integrations. Start with
[INSTALL.md](INSTALL.md) for the Harness product runtime and shared plugin.

> **Research only:** reference benchmark runners retain capabilities that are
> unsuitable for arbitrary local projects, including unrestricted executor
> permissions in some vendored launchers. Use a disposable environment with
> independently enforced filesystem, process, secret, and network boundaries.
> `HARNESS_ALLOW_REFERENCE_EXECUTION=1` is an operator opt-in, not a sandbox.
> The product CLI never selects these runners as a fallback.

## Runtime and dependencies

Linux and Python 3.12 are the primary research target. Other Python versions and
operating systems require their own benchmark compatibility tests. Install only
the tooling needed for the benchmark you have chosen:

- Git and a working HTTPS download tool for pinned upstream checkouts.
- Node.js and npm for the pinned Bun/Codex packages used by research setup.
- [uv](https://docs.astral.sh/uv/getting-started/installation/) for isolated
  Python environments.
- Pandoc and Poppler for LAB document extraction.
- [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) when using
  Vertex provider routes.
- [Docker Engine](https://docs.docker.com/engine/install/) for WorkBuddy-Bench.

Review system-package and dependency installation before running it. Keep the
Harness runtime environment active; benchmark setup creates separate benchmark
Python environments rather than adding their dependencies to a user project.

## Explicit writable locations

Harness reads research configuration from the process environment. It does
**not** automatically load a `.env` file or use the invoking project's current
working directory as its dependency or run root.

| Setting | Default |
| --- | --- |
| `HARNESS_DEPENDENCIES_DIR` | `$XDG_DATA_HOME/harness/research/dependencies` |
| `HARNESS_RUNS_DIR` | `$XDG_STATE_HOME/harness/research/runs` |
| `XDG_DATA_HOME`, when unset | `$HOME/.local/share` |
| `XDG_STATE_HOME`, when unset | `$HOME/.local/state` |

Overrides must be absolute paths. For a dedicated research environment, export
reviewed locations before starting the CLI, for example:

```bash
export HARNESS_DEPENDENCIES_DIR='/absolute/path/to/research/dependencies'
export HARNESS_RUNS_DIR='/absolute/path/to/research/runs'
```

In this guide and [BENCHMARKS.md](BENCHMARKS.md), `<research-dependencies>` and
`<research-runs>` mean those resolved roots. Generated checkouts, environments,
data, and results live there. Installed package assets are read-only resources.

## Models and authentication

Explicitly export your approved project and model settings in the research
process environment. No model ID is selected automatically to replace a missing
configuration.

| Setting | Meaning |
| --- | --- |
| `GOOGLE_CLOUD_PROJECT` | Approved Vertex project for Vertex routes |
| `GOOGLE_CLOUD_LOCATION` | Vertex location; runtime default is `global` |
| `HARNESS_SOLVER_MODEL` | OpenCode executor in `provider/model` format |
| `HARNESS_IMPROVER_MODEL` | Improvement channel model; defaults to the executor setting |
| `HARNESS_JUDGE_MODEL` | Judge model ID, interpreted by the selected benchmark adapter |
| `HARNESS_CODEX_MODEL` | Explicit Codex executor model, when using substrate `cx` |

Use the exact model/provider syntax accepted by the selected adapter. WorkBuddy
setup currently requires its configured Vertex Gemini routes. A model identifier
being syntactically accepted does not prove that your account can access it.

The Vertex research path uses Application Default Credentials. If your intended
authentication method requires an interactive login, complete it yourself with:

```bash
gcloud auth application-default login
```

Keep credentials in supported provider facilities. Do not copy token stores or
keys into task files, candidate instructions, source control, or chat. Run
`harness-check` privately: its preflight can request an authentication token,
but it does not invoke a model. Authentication and model availability still
require separate checks on the intended provider and host.

The optional Claude CLI **improver** is a distinct channel from rollout
execution. Its first-party launcher uses bare mode, `dontAsk`, a file-tool
allowlist, and MCP denial. Bare mode is appropriate for this channel because
its context is supplied explicitly. It is not a native Claude candidate-harness
fidelity test. See the official [Claude CLI reference](https://code.claude.com/docs/en/cli-reference)
and [noninteractive execution guide](https://code.claude.com/docs/en/headless).

## Install a benchmark

First review the setup plan:

```bash
harness-setup lab --dry-run
```

After authorizing the displayed installation and downloads:

```bash
harness-setup lab
harness-check --bench lab
```

Use `jb` for JobBench, or `wb --subset office` for a specific WorkBuddy subset.
The [benchmark guide](BENCHMARKS.md) explains the task inputs and licensing.
Setup clones pinned dependencies, applies the recorded research patches,
creates the benchmark environments, and downloads the selected task data.

The separate benchmark environments live at:

- `<research-dependencies>/harvey-labs/.venv`
- `<research-dependencies>/job-bench-eval/.venv`
- `<research-dependencies>/workbuddy-bench/.venv`

Harness chooses the appropriate interpreter; do not activate these environments
for the top-level commands.

`harness-setup --dry-run` previews changes without installing dependencies.
`harness-check` tests dependency/configuration prerequisites without a model
call. The research execution command runs its own preflight before its first
rollout. A successful preflight does not prove real provider/model execution.

## Preview and authorize reference execution

Use the separate research entry point:

```bash
harness-research --bench lab --k 1 --mode parallel --max-tasks 1 --dry-run
```

Help and dry runs do not require an execution opt-in. A dry run needs the
selected benchmark's task data to enumerate its actual task stream, but it
creates no proposer and runs no task executor. To perform a paid reference
experiment, follow the isolation and operator authorization steps in
[EXPERIMENTS.md](EXPERIMENTS.md). The `harness` product CLI does not accept
benchmark selectors and never invokes these reference launchers.

## Optional research Codex transport

The research Codex executor uses a Responses API endpoint. If the approved
provider already supplies one, configure `HARNESS_CODEX_BASE_URL`,
`HARNESS_CODEX_API_KEY`, and `HARNESS_CODEX_MODEL` through the research
process environment. Setup records the endpoint/model under
`<research-dependencies>/codex/home/config.toml`; rerun approved setup when
changing them. `harness-check` detects stale generated configuration.

An optional research-only `harness-bridge` can expose Vertex through LiteLLM.
It is not required by the product or plugin and is never started by them. If
this transport is actually needed, install the reviewed `bridge` extra in your
isolated research runtime and start the bridge in a separate private session:

```bash
harness-bridge
```

It prints shell-quoted export statements, including a generated credential,
for that private research session. Its port/key are stored under
`<research-dependencies>/codex/`. Treat the output as secret material; do not
paste it into chat or collect it in shared logs.

WorkBuddy's containers may require a reachable bridge address. Choosing
`harness-bridge --host 0.0.0.0` binds all interfaces and must be an explicit
operator choice with access restricted to the intended clients. The bridge
then supplies `HARNESS_CODEX_CONTAINER_URL` for the container route.

Pass `--substrate cx` consistently to setup, preflight, research execution,
judging, and reporting. The shared first-party Codex argument builder requests
`workspace-write` and denies approval escalation. Several **vendored research
launchers construct their own arguments and retain sandbox/approval bypasses**.
The changed builder does not establish confinement of those launchers. Native
host tests and external confinement remain required before research execution.

## Network and installed-wheel behavior

Setup may fetch from GitHub, npm, Hugging Face/CDNs, Docker registries, and the
Python download endpoints used by uv. Review the exact `harness-setup --dry-run`
output and dependency pins when provisioning egress. Model calls and executor
web access are separate runtime permissions; see
[experimental network boundaries](EXPERIMENTS.md#web-access).

A wheel includes the hash-verified research resource files used by setup. It
does not include installed benchmark checkouts, downloaded task datasets, or
credentials. The source-only task partitioner `scripts/split_tasks.py` requires
the source checkout. Dependency and run locations remain the explicit roots
above even when Harness is invoked from another directory.
