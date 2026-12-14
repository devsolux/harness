# Harness

**Optimize the system, not the model.**

Harness measures whether a change to your coding agent's instructions (`CLAUDE.md`,
`AGENTS.md` and Skills) makes **Claude Code** or **Codex CLI** reliably pass checks it
failed before. Every candidate runs in a sandbox against your approved tests, and
nothing reaches your project until you approve the exact diff.

**Languages:** **English** · [Deutsch](README.DE.md) · [Türkçe](README.TR.md)

**Version:** `v1.0.0` · **Runtime:** Python 3.12 on Linux, or macOS through Docker · **License:** [Apache-2.0](LICENSE)

> [!IMPORTANT]
> Native refinement is implemented for Claude Code and Codex. The [release checklist](docs/RELEASE.md) tracks source rights, acceptance on a supported non-root Linux host, real-provider coverage, marketplace installs on clean hosts, and publication from `devsolux/harness`. The [verification record](docs/VERIFICATION.md) lists the evidence for each host.

## Why Harness

The model is fixed: you cannot retrain Claude or GPT. What you control is the system
around it, the instructions and Skills your agent loads in every session. Most teams
change that system by intuition: add a rule, try it once or twice, keep it if it seemed
to help. That evidence is anecdotal. It is one sample without a baseline, the CLI may
have updated in between, and personal hooks, MCP servers and plugins influence the
outcome. Rules that do nothing stay, and every line is loaded in every session.

Harness turns such a change into a controlled experiment. The unchanged baseline and a
candidate run the same task in the same pinned environment, repeatedly, each followed
by the same deterministic checks. The answer is either a demonstrated improvement with
an exact diff for you to review, or **No demonstrated improvement**.

### With and without Harness

| | Without Harness | With Harness |
| --- | --- | --- |
| Evidence | One or two manual tries | Baseline versus candidate, repeated, same checks |
| Model variance | Unnoticed ("it worked this time") | Repetitions must agree, otherwise no claim |
| Environment | Your daily setup; CLI version, hooks and MCP servers vary | Pinned CLI, empty configuration, no network |
| Safety | The agent works in your real project | A sandboxed private copy; your project is untouched until you adopt |
| Model usage | Unbounded and untracked | Hard request, session, token and time limits |
| When nothing helps | The instruction file grows anyway | Nothing changes, and the result says so |
| Undo | `git revert`, if remembered | `harness rollback`, bound to the displayed diff |
| What remains | A rule of unknown effect | A rule with evidence, and the test that defines it |

### When Harness is worth it

- **Worth it** for recurring agent mistakes that a test can detect, for instruction
  files a team shares, for conventions that must hold, and when many sessions per week
  amortize the cost of a run.
- **Not worth it** when the agent already solves the task (nothing can improve, so the
  result is *No demonstrated improvement*), when no deterministic check can express the
  expectation, when the failure stems from model capability rather than instructions,
  or for one-off tasks.

## How it works

```text
You: project + task + approved files + acceptance checks + limits
                           |
        Preflight: sandbox, trusted host CLI, limits, credential, checks
                           |
   Core: baseline -> Propose -> Probe -> Compose -> Select
                           |
   Native sessions (Claude Code or Codex CLI) in Bubblewrap, no network
                 |                                   |
     loopback forwarder  -->  provider gateway (holds the credential,
                              caps requests, meters tokens and cost)
                           |
   Independent validation: fresh baseline and candidate rollouts + approved checks
                           |
   Eligibility: improved / unchanged / regressed / indeterminate
                           |
   You review the exact diff -> explicit adoption -> safe rollback
```

1. **Preflight** refuses to start without a working sandbox, a trusted host CLI,
   complete limits, a credential and checks that can run in the sandbox.
2. **Core.** The Propose–Probe–Compose core (`harness/core`) runs the unchanged
   baseline, lets the host propose instruction edits, probes and composes them, and
   selects a final candidate. At `k=1` that selection is trivial.
3. **Independent validation** runs fresh, interleaved rollouts of baseline and
   candidate; after each one the approved checks run in a network-denied sandbox.
4. **Eligibility.** A candidate is eligible only when every approved check passes for
   it, at least one baseline failure is fixed, nothing regresses and the repetitions
   agree. Otherwise Harness reports **No demonstrated improvement**. Selection is never
   evidence of improvement.
5. **Adoption** is yours alone: you review the exact diff and type its digest in your
   terminal. Rollback is bound to the same kind of digest.

The core owns proposal, probing, composition and selection. The product layer
(`harness/project`) owns scope validation, the sandbox and gateway, evidence,
eligibility and adoption. Neither the model nor a plugin Skill can authorize spend,
widen the scope or change your live project.

Supported instruction surfaces, limited to the files you list: `CLAUDE.md` and
`.claude/skills/<name>/SKILL.md` for Claude Code; `AGENTS.md` and
`.agents/skills/<name>/SKILL.md` for Codex.

## Model usage and limits

### What uses the model

Only `harness refine --allow-model-calls` makes model calls. Every other command
(`login`, `doctor`, `demo`, `init`, `refine --dry-run`, `evaluate`, `inspect`, `diff`,
`adopt`, `rollback`, `recover`) makes none. `harness-docker` only forwards a command
into the Linux workspace image, and the container gets no network except for `login`
and a model-calling `refine`, so no other command can reach a provider.

### How much a run uses

A run is a fixed number of native CLI sessions, and each session can make several
provider requests. With `--k 1` and two validation repetitions, a run is forecast at
11 sessions (4 core rollouts, 3 proposal stages and 4 validation rollouts) and at most
20 when proposals are retried. The dry run prints the exact session forecast for your
configuration. It does not forecast tokens: token use depends on the project, the task
and the number of turns. The `refine` result reports the tokens used, and the run
evidence keeps the per-session and per-request records.

### Enforced limits

`harness init --native-model MODEL` writes these defaults. Review them before every
run; for a first run, lower them.

| Field | Default | Meaning |
| --- | --- | --- |
| `budget.max_wall_seconds` | 3600 | Hard wall-clock limit for the whole run |
| `budget.max_model_calls` | 400 | Hard cap on provider requests, counted by the gateway before forwarding |
| `budget.max_concurrency` | 1 | Hard limit on concurrent native sessions |
| `native.max_sessions` | 16 | Hard cap on native CLI sessions |
| `native.session_timeout_seconds` | 900 | Hard limit for each session |
| `native.max_turns` | 40 | Turn limit for each Claude Code session; sizes the request forecast for both hosts |
| `native.max_total_tokens` | 4,000,000 | Checked before each request; cached input tokens count, so a run can exceed it only by the request in flight |
| `budget.max_estimated_cost_usd` | 0 | `api_key` mode only: must be nonzero, together with current token prices |

The cost limit is an estimate from your configured prices, not a provider billing
cap.

`MODEL` is the provider's full model id, which every session of the run uses; Claude
Code aliases such as `sonnet` are refused, because Claude Code would request the full
id instead. To change the model, edit `native.model` in the configuration (with an API
key, together with that model's prices) and preview again.

### Subscription or API key

`native.auth_mode` selects how the gateway authenticates:

- **`subscription`** (the default `init` writes) uses your Claude.ai (Pro, Max or Team)
  or ChatGPT plan. There is no per-token bill; a run draws on your plan's usage
  window. If the window runs out during a run, sessions can fail or time out and the
  run then ends without a result, so start with a fresh window and small limits.
- **`api_key`** is billed per token by the provider. It requires current token prices
  and a nonzero `budget.max_estimated_cost_usd`; the key stays in your own terminal
  and is named, never stored, by the configuration.

Providers generally recommend API keys for automation. Read their terms before you
automate a subscription; [INSTALL.md](docs/INSTALL.md#sign-in-with-a-subscription)
summarizes them.

### Why `harness login` exists

Harness starts the host CLI many times, unattended, in an isolated environment that
deliberately cannot see your everyday sign-in (the macOS keychain, `~/.claude`,
`~/.codex`), and a Docker container cannot see it at all. It therefore needs its own
durable credential that only the gateway holds. `harness login` obtains it through
each vendor's official sign-in and never prints it:

```bash
harness login claude
harness login codex
```

- `harness login claude` runs `claude setup-token`, a long-lived token that Anthropic
  documents for scripts and CI, and stores it with mode `0600` in
  `~/.config/harness/claude-oauth-token`.
- `harness login codex` runs `codex login --device-auth`; Codex writes its own
  `auth.json` under `${CODEX_HOME:-~/.codex}`, which Harness only reads.

A sign-in makes no model call. With `harness-docker`, sign-ins live in the Docker
volume `harness-auth`. During a run the sandboxed CLI receives only a revocable
per-session token; the gateway substitutes the real credential when it forwards a
request to the provider.

## Requirements

- **Python 3.12.** Other versions are not supported.
- **Linux:** a non-root account with a working **Bubblewrap** sandbox that passes
  `harness doctor`. Missing isolation fails closed; there is no unsafe fallback.
- **macOS, or Linux without Bubblewrap:** Docker, to run the **Linux workspace image**
  through `harness-docker`. The container substitutes for a Linux host; Bubblewrap
  inside it remains the sandbox.
- **Native `refine`:** a root-owned system install of the host CLI below `/usr` or
  `/opt` (the workspace image provides one; user-writable installs such as
  `~/.local/bin` are refused), a subscription sign-in or an API key, and a reviewed
  `native` configuration section.
- Installing the plugin does **not** install the Python runtime, a host CLI or
  credentials.

## Installation

Choose one host. The three shared Skills use the same local Harness runtime.
Install the matching wheel separately under [Runtime installation](#runtime-installation).

[Claude Code](#claude-code) · [Codex CLI](#codex-cli) · [Antigravity CLI](#antigravity-cli) · [DeepSeek Harness Desktop](#deepseek-harness-desktop) · [Other hosts](#other-hosts)

### Claude Code

Claude Code 2.1.282 previously loaded all three Skills from a staged
marketplace. Register the `devsolux/harness` marketplace to install from GitHub.

```bash
claude plugin marketplace add https://github.com/devsolux/harness
claude plugin install harness@devsolux-harness
claude plugin list
```

For local development, run `make setup` then `make install-claude-local` from the
checkout. In a new Claude Code session, check for `/harness:setup`. Update with
`make update-claude` or remove with `claude plugin uninstall harness@devsolux-harness`.

### Codex CLI

Codex CLI 0.163.0 previously loaded the Skills from a staged marketplace.
The `devsolux/harness` repository provides the GitHub catalog.

```bash
codex plugin marketplace add devsolux/harness
codex plugin add harness@devsolux-harness
codex plugin list
```

For local development, run `make setup` then `make install-codex-local`.
Check that a new session offers the setup, refine, and review Skills. Update with
`make update-codex` or remove with `codex plugin remove harness@devsolux-harness`.
Codex 0.177.4 reproduced Skill-loading failures in the existing fidelity probes.

### Antigravity CLI

Use an Antigravity CLI that provides `agy plugin validate` and
`agy plugin install`. From the Harness checkout, build and extract the standalone
plugin, then install from its local directory.

```bash
make setup
make package
agy_package=$(mktemp -d)
unzip dist/harness-antigravity-1.0.0.zip -d "$agy_package"
agy plugin validate --strict --json "$agy_package/harness-antigravity" &&
  agy plugin install "$agy_package/harness-antigravity"
agy plugin list --json
```

Look for `harness` and the three Skill names in the JSON list. To update,
remove the installed version with `agy plugin uninstall harness` and install a
reviewed replacement directory. The package is schema-validated offline. No
Antigravity CLI version or Google marketplace installation has been verified.

### DeepSeek Harness Desktop

**Workspace discovery only.** Install [DeepSeek Harness Desktop](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.3.0-rc.1).
The `0.3.0-rc.1` filesystem provider reads `.dsh/skills` from the workspace. From
the Harness checkout, build a workspace copy and extract it outside any Git
checkout. The commands below use a Linux or macOS shell.

```bash
make setup
make package
dsh_workspace=$(mktemp -d)
unzip dist/harness-dsh-workspace-1.0.0.zip -d "$dsh_workspace"
printf '%s
' "$dsh_workspace/harness-dsh-workspace"
```

Open the printed `harness-dsh-workspace` directory in Desktop with a local
workspace and the filesystem Skill provider enabled. Type `/` in the composer and check for
`setup`, `refine`, and `review`. For an update, extract a fresh workspace copy.
To stop using it, close that workspace. The three Skills and their references are
checked offline. Desktop loading and native plugin installation remain unverified.

### Other hosts

- **GitHub Copilot CLI.** Its documented Agent Plugins 1.0 loader accepts the
  canonical portable plugin. From the checkout, use the commands below. Reinstall
  after refreshing the checkout, or remove with `copilot plugin uninstall harness`.

```bash
copilot plugin install ./plugins/harness
copilot plugin list
```

- **VS Code.** Open the repository root in a local chat session. The workspace
  registers `plugins/harness/skills` through the compatibility setting
  `chat.agentSkillsLocations`. Check the Agent Customizations editor for the three
  Skills. The setting is deprecated but still documented for local sessions.
- **Windsurf.** Open the repository root. In a Windsurf release that still uses Cascade, the `setup`, `refine`, and
  `review` workflows point at the Skills. The rule and workflows stay in the
  workspace.
- **ChatGPT desktop.** The portable manifest carries the desktop-only listing
  and local execution requirement. Directory publication is a maintainer step.
  See [RELEASE.md](docs/RELEASE.md#marketplace-publication).

Copilot CLI, VS Code, Windsurf, and the ChatGPT desktop app have not loaded this revision.

## Runtime installation

### Linux

Verify the wheel against a **trusted release checksum**, then install it into its own
tool environment (a Python 3.12 virtual environment with `pip install` works as well).
`uv` places `harness` and `harness-docker` in `~/.local/bin`; if a new terminal reports
`command not found`, run `uv tool update-shell` once and open a new terminal:

```bash
sha256sum harness-1.0.0-py3-none-any.whl
uv tool install --python 3.12 ./harness-1.0.0-py3-none-any.whl
harness --version
harness doctor --json
harness demo --mode parallel --k 1 --json
```

`doctor` is read-only and returns a nonzero status when native prerequisites are
missing. The demo makes no model calls and does not modify the invoking project. The
runtime has no mandatory third-party Python dependencies.

### macOS: the Linux workspace image

`evaluate`, native `refine` and adoption need the Linux sandbox, so on macOS the
installed `harness` refuses them. The same wheel installs `harness-docker`, which builds
and runs a local Linux image; no checkout is needed. With Docker Desktop running:

```bash
harness-docker build
harness-docker doctor --json
harness-docker login claude   # or: harness-docker login codex
```

`harness-docker build` builds `harness:1.0.0` for the host's architecture (arm64 or
amd64) from the Harness you installed: it checks every installed file against the
installer's record, rebuilds the wheel from those files and installs it on Ubuntu 24.04
pinned by digest, with system Bubblewrap and `prlimit` and root-owned installs of
Claude Code 2.1.292 and Codex CLI 0.163.0 that pass the runtime's trusted-executable
checks. Besides those pinned inputs the build downloads only Ubuntu's own packages;
Harness itself comes from your installation, and the image is built locally and never
published. Run it again after every upgrade: `harness-docker`
refuses an image that does not contain the installed Harness. In a checkout,
`make docker-build` builds the same image from `dist/`.

`harness-docker` runs the unchanged `harness` command in that image. It mounts the
project, task, configuration and candidate at their real absolute paths (read-only
unless the command adopts or restores), keeps run state in the volume
`harness-state` and sign-ins in the volume `harness-auth`, and passes API keys by
variable name only. Prefix every command below with `harness-docker` instead of
`harness`; `diff`, `adopt`, `rollback` and `recover` also need
`--mount /absolute/project` before the command (`:ro` suffices for `diff`). The
Docker daemon is root-equivalent on the host. Details and troubleshooting:
[INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).

## Usage

### 1. Create and review a configuration

```bash
harness init --project /absolute/project --host claude
harness init --project /absolute/project --host claude --native-model MODEL \
  --output /absolute/work/harness-config.json
```

The first command **prints** an offline configuration; the second writes a new file
with a reviewable `native` section and never overwrites an existing file. Both propose
the project's top-level `README.md` and every file below `tests/` as inputs (the test
files also as `protected_paths`) and list every proposed input that does not exist in
`missing_paths`. Add each source file your checks import, and review the task, the
exact `input_paths`, `editable_paths` and `protected_paths`, the acceptance commands,
the repetitions and every limit. Use `--host codex` for Codex and `--auth-mode api_key`
for an API key.

Only explicitly listed instruction files are editable. Directory entries, globs,
symlinks, secrets, hooks, MCP settings and other host configuration are outside the
permitted surface. Validation commands are **argument arrays**, not shell strings.

### 2. Preview without executing

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

The dry run validates the scope, prints the session forecast, every enforced limit
and a sizing summary, previews the approved checks against the sandbox contract, and
lists native readiness problems with advice. It makes **no model calls, runs no
project command and writes no state**.

### 3. Run native refinement (explicitly authorized)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

Without `--allow-model-calls` nothing that bills a key or draws on a plan runs. A
non-default `native.upstream_base_url` additionally requires `--allow-upstream HOST`.
The live project is not written.

### 4. Evaluate an existing candidate

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

`evaluate` compares a candidate instruction tree you already have with the baseline,
using the approved checks only. It does **not** run the agent and makes no model
calls, so it shows whether the files satisfy checks that inspect them, not how the
agent behaves with them.

### 5. Inspect, adopt or roll back

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Adoption and rollback display the exact diff and require you to type its **full
digest in the controlling terminal**. There is no `--yes` switch and no
model-provided authorization. Changed approved files block adoption; edits to adopted
files block rollback; unrelated project files are preserved. State defaults to
`${XDG_STATE_HOME:-~/.local/state}/harness`; reuse any `--state-dir` you choose.

## Limitations

- **Rollout agents have no shell.** Claude Code runs with `Read`, `Edit`, `Write`,
  `Glob`, `Grep` and `Skill` only. Codex's own command sandbox cannot start inside
  Bubblewrap, so its shell commands fail closed. Instructions about running commands
  cannot be exercised in a rollout; Harness runs the acceptance checks itself.
- **One task per run.** A candidate is validated on one task and its checks, not
  across a task suite. Review an adopted change for how well it generalizes.
- **Deterministic checks only.** What no check can express, Harness cannot
  demonstrate. The baseline must fail reproducibly for an improvement to exist.
- **Small samples.** Two to five agreeing repetitions make variability visible; they
  are not statistical certainty. At `k=1` there is no real selection.
- **Proposals are made without seeing the checks**, by design, to prevent optimizing
  against the test itself.
- **Measurement environment.** The pinned CLI, the empty configuration and the absence
  of MCP servers, hooks and plugins make runs comparable, but they differ from your
  everyday setup.
- **Vendor CLI behavior.** Argument profiles and sign-in flows were verified with
  Claude Code 2.1.282 and 2.1.292 and with Codex 0.163.0-alpha.10.2 and 0.163.0;
  other versions need re-verification (`make test-host`, `make docker-probe-hosts`).

## Security model

- **Approved scope:** exact paths and argv checks; traversal, symlinks, unsupported
  surfaces and secret-bearing inputs are rejected.
- **Isolation:** native sessions and checks run in Bubblewrap with separate namespaces
  and no network; a worktree or copy is not a sandbox.
- **Credentials:** never written to the sandbox, argv, logs or evidence; the gateway
  injects them upstream and only to the provider's host.
- **Limits:** requests, sessions, concurrency and wall time are hard; tokens and the
  estimated cost are enforced between requests.
- **Human authority:** eligibility is separate from adoption; approval is bound to the
  reviewed diff and the current files.
- **Safe failure:** interrupted, partial, tampered or unverifiable evidence never
  becomes an improvement.

Read the complete [security model](docs/SECURITY.md) and
[architecture](docs/ARCHITECTURE.md).

## Development

```bash
make setup
make check
make test-all
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup` creates `.venv` with Python 3.12 and the pinned tools. `check` runs the
syntax, schema, route, link, scenario, evidence-path, ruff and pyright checks.
`test-all` runs every test group in an isolated clean source copy, and `test-host`
the zero-cost real-CLI fidelity probes. `docker-test` runs every group inside the
Linux workspace image, including the Linux-only sandbox tests. `dist` and
`verify-dist` build and verify the wheel and sdist. Contributor and agent rules are in
[AGENTS.md](AGENTS.md).

### Verification status

| Check | Latest recorded result |
| --- | --- |
| `make check` | 15/15 checks passed |
| `make test-all` (macOS arm64) | 265 run, 250 passed, 15 skipped (9 Linux-only checks, 6 host install probes) |
| `make test-host` | Earlier run passed all 6 real-CLI fidelity probes |
| `make docker-test` (Linux workspace image) | Earlier run passed all 260 tests |
| `harness-docker build` (installed wheel, macOS arm64) | Image built; label identical to `make docker-build` |
| Live Claude refine (Claude.ai subscription, `harness-docker`, macOS arm64) | `improved` and eligible; adopt and rollback with a typed digest |
| Hosted CI (ubuntu-24.04) | Run 39450442130: all three jobs passed |

Exact commands, versions and counts are in [VERIFICATION.md](docs/VERIFICATION.md).

## Documentation

| Document | Contents |
| --- | --- |
| [Installation](docs/INSTALL.md) | Runtime, workspace image, sign-in, plugin installation, operating a run |
| [Architecture](docs/ARCHITECTURE.md) | Components, native data flow, evidence |
| [Security](docs/SECURITY.md) | Sandbox, gateway, credentials, limits, approval |
| [Verification](docs/VERIFICATION.md) | Recorded results and the limits of the evidence |
| [Release checklist](docs/RELEASE.md) | Outstanding gates and required acceptance |
| [Changelog](CHANGELOG.md) | Changes in this version |
| [`release-status.json`](release-status.json) | Machine-readable release status |

## License

Harness is licensed under the [Apache License 2.0](LICENSE).
