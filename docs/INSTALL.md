# Install and verify Harness

Harness has one Python runtime and one shared plugin payload. The plugin
provides **setup**, **refine**, and **review** workflows for Claude Code and
Codex CLI. Installing the plugin does not install the Python runtime, a native
execution CLI, model credentials, or a sandbox.

The files in this repository target version **1.0.0**. Public repository/tag
publication, native plugin installation, authenticated model execution, and
platform compatibility require their own release evidence. A passing offline
test is not certification of those external paths. See [RELEASE.md](RELEASE.md)
for outstanding release gates and [SECURITY.md](SECURITY.md) for the execution
boundary.

The supplied source archive did not include its original upstream commit or
root copyright provenance. [NOTICE](../NOTICE) records that gap, every bundled
third-party component and its license, and the WorkBuddy territorial limitation;
the original input archive digest was not retained in this source tree. Restoring the declared Apache-2.0 license text does not resolve
the missing provenance; public distribution remains gated on that review.

## Requirements and supported paths

| Capability | Requirements | Availability |
| --- | --- | --- |
| Version, configuration preview, run inspection | Installed Harness runtime | Offline |
| Deterministic demo | Python 3.12 on the primary Linux target | No credentials or network |
| Refinement dry run | Explicit project, task, and validated configuration | No model calls or candidate execution |
| Existing-candidate evaluation | Approved candidate and checks, enforced sandbox | Refuses unavailable isolation |
| Native refinement | Non-root Linux sandbox, root-owned host CLI, provider API key, reviewed `native` section, `--allow-model-calls` | Implemented; live Linux/authenticated acceptance pending |
| Claude Code/Codex plugin installation | Compatible, separately installed host CLI | Skill loading observed on Claude Code 2.1.282 and Codex 0.163.0-alpha.10.2; public Git marketplace unverified |
| macOS, Windows, other desktop or cloud surfaces | Separate capability and platform verification | No production support claim |

## Install the runtime from a verified artifact

Use the provided wheel or a wheel from a trusted, published release. Verify
its checksum against that exact release's `SHA256SUMS` before installing.
Inspect the checksum file and ensure it names the expected wheel:

```bash
sha256sum --check SHA256SUMS
uv tool install --python 3.12 /absolute/path/to/harness-1.0.0-py3-none-any.whl
harness --version
harness doctor --json
harness demo --mode parallel --k 1 --json
```

Run checksum verification in the directory containing the listed release
artifacts. Replace the example wheel path with the reviewed absolute path.
The intended version output is `1.0.0`; do not continue with a different
runtime. Use an isolated tool installation so Harness does not alter your
application dependencies. Installing a tool or downloading Python requires
your approval; plugin setup does neither automatically.

Do not run `pip install harness` or `uv tool install harness` against an
unspecified package index. The name alone does not identify the reviewed
artifact. For a development build, use the repository's documented build
checks and install the resulting wheel after verification.

After the target repository and protected `v1.0.0` tag are published and
verified, an alternative is:

```bash
uv tool install --python 3.12 'git+https://github.com/devsolux/harness.git@v1.0.0'
```

A verified wheel hash or full release commit provides stronger pinning than a
tag alone. A missing release must not silently become an installation from
`main`.

## Test the plugin from this checkout

Read the package before installing it. The plugin has two manifests and one
physical `skills/` directory at `plugins/harness/skills/`. It contains no
MCP server, install script, hook, daemon, or bundled runtime.

Install from a **staged copy**, not from the checkout itself:

```bash
make stage-marketplace
make install-claude-local
make install-codex-local
```

`stage-marketplace` copies both catalogs and the exact eight-file payload to
`${XDG_DATA_HOME:-~/.local/share}/harness/marketplace` (override with
`LOCAL_MARKETPLACE=...`) and refuses destinations inside the checkout. Recorded
behavior with disposable host homes ([host-fidelity.json](../evidence/host-fidelity.json)):

| Host | Installed from local marketplace | After the marketplace directory is removed |
| --- | --- | --- |
| Claude Code 2.1.282 | `harness:setup`, `harness:refine`, `harness:review` loaded and their descriptions sent to the model | Listed with `cache-miss`; Skills **not** loaded |
| Codex 0.163.0-alpha.10.2 | All three Skill descriptions sent to the model | Skills still loaded from the cache; `codex plugin list` exits 1 |
| Claude Code `--plugin-dir` on a detached copy | All three Skills loaded | n/a |

So keep the staged marketplace in place, and re-run `make stage-marketplace`
after rebuilding. A rebuild that keeps version 1.0.0 does not refresh Claude
Code's copy: on 2.1.282, `make install-claude-local` reports the plugin as
already installed, `claude plugin update` reports it at the latest version, and
`~/.claude/plugins/cache/devsolux-harness/harness/1.0.0` keeps the previous
payload. Run `claude plugin uninstall harness@devsolux-harness` and then
`make install-claude-local` to install the new payload. Validate manifests with:

```bash
claude plugin validate ./plugins/harness --strict
claude plugin validate . --strict
```

Claude's validator reports `contents=[]`; it does not inspect Skills. The fidelity
probes above, run with `make test-host` or `make probe-hosts`, are the Skill-loading
evidence. In Claude Code invoke `/harness:setup`; in Codex select the packaged
setup workflow. Record the actual CLI versions in release evidence.

## Public marketplace commands

These are the intended public commands **after** the `devsolux/harness`
repository and matching release payload have been published and native host
installation has passed:

```bash
# Claude Code
claude plugin marketplace add https://github.com/devsolux/harness
claude plugin install harness@devsolux-harness

# Codex CLI
codex plugin marketplace add devsolux/harness
codex plugin add harness@devsolux-harness
```

The catalogs declare marketplace `devsolux-harness` and plugin `harness`.
Publication and installation success are independent checks. Do not advertise
these commands as verified public installation until those checks pass.

## Configure and preview a project

First print the proposed configuration without writing a project file:

```bash
harness init --project /absolute/path/to/project --json
```

After reviewing the proposed file and authorizing its location, write it with
an explicit output path:

```bash
harness init --project /absolute/path/to/project --output /absolute/path/to/harness-config.json --json
```

`init` proposes the project's top-level `README.md` and every regular file below
`tests/` (the template check's discovery root) as `input_paths`, and the test
files also as `protected_paths`. It follows no symlink and skips hidden
directories, `__pycache__` and credential-shaped names. When a project has no
such files, the result keeps the template's placeholders and names each absent
input in `missing_paths`; a dry run refuses those until you replace them. The
proposal never includes the source files your checks import: add them.

Use a reviewed task file and configure the exact editable harness paths,
source inputs, acceptance commands, and resource limits. Keep configuration,
candidate input, and experiment state outside the approved project input tree
when possible. Never include credentials, token stores, unreviewed executable
hooks, or another project's state.

`input_paths` and `editable_paths` contain explicit, project-relative file paths,
not globs or directory names. Include each source file and test dependency that
the acceptance command needs. `validation_commands` is a list of argument
arrays, for example `["python3", "-m", "unittest", "discover", "-s", "tests"]`
as one command, rather than a shell command string. Review the generated
`validation_repetitions` and every `budget` field; the runtime rejects unknown
or incomplete configuration fields.

| Target host | Root instruction file | Supported Skill files |
| --- | --- | --- |
| `codex` | `AGENTS.md` | `.agents/skills/<name>/SKILL.md` |
| `claude` | `CLAUDE.md` | `.claude/skills/<name>/SKILL.md` |

Only explicitly listed harness files may change. Symlinks, executable additions,
other host configuration, and secret-bearing input paths are rejected. The
runtime remains the authority for path and configuration validation.

Preview exactly one mode and depth:

```bash
harness refine --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --mode parallel --k 1 --dry-run --json
```

`parallel` and `sequential` are separate choices; `k` is bounded to `1..4`.
Read the runtime's call forecast, budget limits, and blockers. A dry run makes
no model calls and does not run acceptance commands. At `k=1`, a single final
can be selected trivially; this alone is not evidence of improvement.

The dry run also previews the approved checks (`check_readiness`). It reports
the contract they run under (`limits`: no network, a read-only `/workspace`,
`PATH=/usr/bin:/bin`, the mounted system directories, per-process address
space, the per-user process count, file and tmpfs sizes, CPU time of wall time
plus one second, and `budget.max_output_bytes`) and names every command that
could not start there: a bare name that does not resolve under `/usr/bin:/bin`
on this host, a workspace-relative script that is not an executable approved
input, or an absolute path outside the mounted directories. `evaluate` and
`refine` refuse such a configuration before any check, state write or model
call. Design checks for that contract: deterministic and offline, a
single-process test runner in quiet mode, standard-library or system-installed
tooling (a project virtualenv is not staged and `/usr/local` is not visible),
and build output under `/tmp` or `$HOME`. At least one check must fail on the
baseline, or `unchanged` is the best possible comparison. Keep the acceptance
tests in their own directory and list every file there in both `input_paths`
and `protected_paths`; the dry run advises when a native configuration leaves
test-like inputs unprotected. The task text is stored verbatim in the run
manifest, so a task containing a credential-shaped value (a provider key, a
bearer token, a private key block or an assigned `api_key`/`password` value) is
refused.

## Set up native refinement

Native refinement needs, on a **non-root Linux** account:

1. A passing sandbox: `harness doctor --json` must report the sandbox available
   (system Bubblewrap and `prlimit`, working user/mount/PID/network namespaces).
   On Ubuntu 23.10 and later (including 24.04), AppArmor restricts unprivileged
   user namespaces (`kernel.apparmor_restrict_unprivileged_userns = 1`) and the
   probe reports `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`.
   An administrator can grant user namespaces to the system `bwrap` alone instead
   of lifting the restriction for every program, then re-run `harness doctor`:

   ```bash
   printf '%s\n' 'abi <abi/4.0>,' 'include <tunables/global>' '' \
     'profile harness-bwrap /usr/bin/bwrap flags=(unconfined) {' '  userns,' '}' \
     | sudo tee /etc/apparmor.d/harness-bwrap >/dev/null
   sudo apparmor_parser -r /etc/apparmor.d/harness-bwrap
   ```

   The CI workflow applies the same profile on its Ubuntu 24.04 runner.
2. A **root-owned system install** of the host CLI below `/usr` or `/opt`, in a
   location the sandbox mounts: `/usr/bin`, `/usr/lib`, `/usr/lib64` (and
   `/bin`, `/lib`, `/lib64`), or, for an executable below `/opt`, its own
   directory. `/usr/local` is not mounted, so a CLI installed there is refused
   as `unsupported_environment` by `harness doctor --config`, the dry run and
   `refine`; the hosted CI job installs its stand-in CLI in a root-owned
   `/usr/lib/harness-ci`. Harness
   refuses user-writable installs such as `~/.local/bin`, because the CLI's own
   bytes run with the sandbox's rights. The CLI's directory and every parent
   directory must also be root-owned without group or world write; otherwise
   native `refine` refuses it ("Toolchain mounts and their ancestors must be
   root-owned directories without public writes"). Check with
   `stat -c '%U:%G %a %n'` on each directory.
3. A provider **API key** (Codex: `OPENAI_API_KEY` or `CODEX_API_KEY`; Claude:
   `ANTHROPIC_API_KEY`; or `HARNESS_<NAME>_API_KEY`) exported in your terminal for
   the command. ChatGPT/Claude.ai subscription logins, Bedrock and Vertex are not
   supported for native runs.
4. A reviewed `native` section:

```bash
harness init --project /absolute/path/to/project --host codex --native-model MODEL --output /absolute/path/to/harness-config.json --json
harness doctor --config /absolute/path/to/harness-config.json --json
```

Fill in the provider's current per-million-token prices, a nonzero
`budget.max_estimated_cost_usd`, and limits that cover the forecast
(`minimum_native_sessions`). List your acceptance-test files in `protected_paths`.

Size the limits from the forecast. `forecast.sizing` and
`native_readiness.advice` in the dry run do the arithmetic: whether
`native.max_sessions` covers `maximum_native_sessions` (so retried proposals can
finish), whether `budget.max_wall_seconds` covers the minimum sessions at
`native.session_timeout_seconds` with `budget.max_concurrency`, and, for Claude,
whether `budget.max_model_calls` allows `native.max_turns` requests per session.
Advice never raises a limit; a session that reaches its timeout or turn cap is
incomplete and its checks count as failed. Cache reads are charged at the input
price and cache writes at twice it, so the estimate errs high. Set
`budget.max_estimated_cost_usd` to the amount you accept losing on a run that
ends `budget_exhausted`, and keep `budget.max_concurrency` at 1 until the host's
memory and per-user process limit have been checked. Then preview and, once you
authorize the spend, run:

```bash
harness refine --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --mode parallel --k 1 --dry-run --json
harness refine --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --mode parallel --k 1 --allow-model-calls --json
```

A non-default `native.upstream_base_url` (for example an organization gateway)
also requires `--allow-upstream HOST`. Exit status 0 means an eligible
improvement; 6 means no demonstrated improvement; 4 a budget limit; 9 a provider
or execution failure; 130 an interruption. Every outcome records its evidence.
Do not call internal research runners as a workaround for a refused run.

## Evaluate an existing candidate

When you have reviewed an existing harness candidate and approved the
acceptance commands, evaluate it through the deterministic isolated workflow:

```bash
harness evaluate --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --candidate-dir /absolute/path/to/candidate --json
```

This command compares the baseline and candidate using the same configured
checks. It makes no model calls and does not automatically adopt anything.
An unavailable sandbox is a blocker. The response supplies a run ID for review.
The result establishes only what the approved checks measure; it does not
substitute for native model rollout or task-performance evidence.

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate CANDIDATE_ID --json
```

Use actual IDs from the command output. If you used a custom `--state-dir`,
pass that same external directory for every command in the run lifecycle.
Treat equal or incomplete results accurately: they do not demonstrate an
improvement merely because a candidate exists or a command exited successfully.

## Adopt, roll back, or recover

Review the complete diff, eligibility report, destination paths, and approval
digest before changing the live project. Run adoption in your own terminal:

```bash
harness adopt RUN_ID --candidate CANDIDATE_ID
```

The CLI reads explicit confirmation from its controlling terminal and binds
it to the exact proposed change. There is no `--yes` or model-supplied approval
shortcut. An agent must not type or pipe the confirmation on your behalf.
Freshness and conflict checks can reject a previously reviewed change if
project files or evidence no longer match.

For an identified adoption, use these commands when the corresponding action
is intended:

```bash
harness rollback ADOPTION_ID
harness recover ADOPTION_ID
```

Rollback restores the prior harness only when doing so preserves subsequent
user edits. Recovery handles an interrupted transaction through the runtime's
own checks. Both require the same direct user confirmation. Keep transaction
evidence and backups until the operation is resolved; do not edit state files
or use Git resets as a substitute.

## Operate a run

Harness optimizes the system, not the model: the model is a fixed input and the
object under refinement is the instructions, Skills, configuration and checks
around it. Keep results attributable to that system.

- **One variable per experiment.** The run identity binds the model, the host
  CLI (path, version and SHA-256), the Harness runtime source, the task text,
  the configuration and the snapshot of the approved files. Compare only runs
  whose identities differ in the instructions alone; a different model, CLI
  version, task wording, check, `k` or `mode` is a different experiment. Even a
  whitespace edit to the task file starts a new one, so keep the task and the
  configuration in version control and re-run `make test-host` after a CLI
  upgrade.
- **A committed, idle project.** Freshness is checked when a run starts and when
  it ends, so an approved file edited meanwhile turns the run into `stale_state`
  after the spend, and adoption refuses a run whose inputs changed. Keep editors
  and formatters away from the approved files until you adopt or discard the
  result, note the commit hash next to the run ID, and run one refinement at a
  time per account: the per-user process limit counts every process of the real
  user.
- **Known roots only.** Pass the canonical absolute project path and do not move
  the project between a run and its adoption or rollback; the path is part of
  every identity. Give each account an explicit state root (`--state-dir` or
  `HARNESS_STATE_DIR`) on a local disk outside every project and outside synced
  folders, keep `TMPDIR` local and private, and back up `.integrity-key` with the
  complete adoption folders. Run Harness under a dedicated non-root account.
- **Bounded credentials.** Use a dedicated provider API key per project with a
  spending limit at the provider; the Harness dollar figure is an estimate, not a
  billing cap. Export the key for the run only, then unset it. Use
  `--allow-upstream` only for a gateway your organization operates, because that
  host receives the key. Every forwarded request is counted, including a CLI's
  retry after a provider refusal.
- **Read the evidence in order.** The result's `usage`, `comparison` and
  `reason`; then `harness inspect RUN_ID --json`; then the run directory under
  the state root (`projects/<project>/runs/<run>/native/`) with
  `provider-usage.json`, `sessions.json` and each rollout's `result.json`,
  `trajectory.md` and `changes.diff`. A run that ends with an error records the
  same files and carries the partial result in the error's `details`. Read the
  baseline rollout before the candidate: a baseline that fails for a reason
  unrelated to the instructions must be fixed first. `indeterminate` means a
  rollout did not complete, a check hit a limit or repetitions disagreed;
  `unchanged` means the instructions did not move the checks. Neither justifies
  adoption, and trajectories contain project content that redaction does not
  license you to share.
- **Adopt in order.** Adopt before upgrading Harness: adoption requires the
  runtime whose source digest the run recorded. Finish edits to the approved
  files before adopting, recover an interrupted transaction before starting
  another, commit the adopted files yourself citing the run and adoption IDs,
  and keep every adoption folder with the state root's `.integrity-key` for as
  long as you might roll back.

| Exit | Meaning |
| --- | --- |
| 0 | An eligible improvement (`refine`, `evaluate`) or a completed command |
| 2 | Invalid request: a missing `--allow-model-calls`, a check the sandbox cannot start, a credential-shaped task |
| 3 | Unsupported environment: no native section, credential not set, untrusted or unmounted CLI |
| 4 | A limit was reached; usage and evidence are recorded |
| 5 | The sandbox is unavailable; nothing ran |
| 6 | No demonstrated improvement, or the candidate was rejected |
| 7 | Approved files changed; start a new run |
| 8 | The digest was not typed in the controlling terminal |
| 9 | The provider or a session failed, including a rejected credential |
| 10 | A state record or artifact failed its integrity check |
| 11 | A conflict: another transaction, an edited adopted file, an existing output |
| 12 | Internal failure; inspect the recorded state before retrying |
| 130 | Interrupted; running sessions were terminated |

Script on `--json` and the exit status, never on prose, and follow `next_argv`
from the result.

## Upgrade or remove

Review and verify a replacement wheel before upgrading. Recheck plugin/runtime
version agreement and retain the prior wheel and checksum. Never auto-update
during a run or assume state-schema downgrade compatibility.

To remove only the relevant installed component when requested:

```bash
claude plugin uninstall harness@devsolux-harness
codex plugin remove harness@devsolux-harness
uv tool uninstall harness
```

Removing a plugin and removing its runtime are independent actions. Neither
means that project instructions, run evidence, approved experience, or rollback
backups should be deleted. Review the intended data separately before removing
it. Claude marketplace removal also uninstalls plugins from that marketplace;
use individual plugin removal when that is the intended scope.

## Authentication and troubleshooting

Run `harness doctor --json` (add `--config` for native readiness) and read its
named checks. Export provider keys only in your own terminal. Do not paste keys
into chat, task files, project configuration, logs, or plugin metadata. A present
credential variable is not successful authenticated execution; an upstream 401/403
stops the run with `execution_failed`.

Plugin invisibility, wrong runtime version, sandbox unavailability, and
authentication failure are distinct problems. Resolve the reported condition
without weakening a gate. If the host cannot provide a direct user terminal,
review remains available and adoption remains unapplied. Broader desktop,
web, cloud, and mobile support requires separate testing; CLI marketplace
packaging does not establish it.
