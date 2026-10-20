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
root copyright provenance for the retained `harness/core`. The `source_rights`
gate in [release-status.json](../release-status.json) records that gap; the
original input archive digest was not retained in this source tree. Restoring the declared Apache-2.0 license text does not resolve the
missing provenance; public distribution remains gated on that review.

## Requirements and supported paths

| Capability | Requirements | Availability |
| --- | --- | --- |
| Version, configuration preview, run inspection | Installed Harness runtime | Offline |
| Deterministic demo | Python 3.12 on the primary Linux target | No credentials or network |
| Refinement dry run | Explicit project, task, and validated configuration | No model calls or candidate execution |
| Existing-candidate evaluation | Approved candidate and checks, enforced sandbox | Refuses unavailable isolation |
| Native refinement | Non-root Linux sandbox, root-owned host CLI, a Claude.ai or ChatGPT subscription sign-in (`harness login`, the default) or a provider API key, reviewed `native` section, `--allow-model-calls` | Implemented; live Linux/authenticated acceptance pending |
| Claude Code/Codex plugin installation | Compatible, separately installed host CLI | Skill loading observed on Claude Code 2.1.282 and Codex 0.163.0-alpha.10.2; public Git marketplace unverified |
| macOS (Apple silicon or Intel), Linux without Bubblewrap | Docker and the Linux workspace image (`harness-docker build`, or `make docker-build` in a checkout; then `harness-docker`) | The unchanged Linux runtime inside the image; not a release host |
| Windows, other desktop or cloud surfaces | Separate capability and platform verification | No production support claim |

## Install the runtime from a verified artifact

Use the provided wheel or a wheel from a trusted, published release. Verify
its checksum against that exact release's `SHA256SUMS` before installing.
Inspect the checksum file and ensure it names the expected wheel. The published
wheel and its `SHA256SUMS` are the assets of the `v1.0.0` release of the public
plugin repository
[devsolux/harness-plugin](https://github.com/devsolux/harness-plugin/releases/tag/v1.0.0);
download both into an empty directory first:

```bash
curl -fLO https://github.com/devsolux/harness-plugin/releases/download/v1.0.0/harness-1.0.0-py3-none-any.whl
curl -fLO https://github.com/devsolux/harness-plugin/releases/download/v1.0.0/SHA256SUMS
```

Then verify and install (on macOS use `shasum -a 256 -c SHA256SUMS`):

```bash
sha256sum --check SHA256SUMS
uv tool install --python 3.12 /absolute/path/to/harness-1.0.0-py3-none-any.whl
harness --version
harness doctor --json
harness demo --mode parallel --k 1 --json
```

`uv tool install` places `harness` and `harness-docker` in `~/.local/bin`. If a new
terminal reports `command not found: harness-docker`, that directory is not on its
`PATH`: run `uv tool update-shell` once and open a new terminal, or call the commands
by their full path. Run checksum verification in the directory containing the listed release
artifacts. Replace the example wheel path with the reviewed absolute path.
The intended version output is `1.0.0`; do not continue with a different
runtime. Use an isolated tool installation so Harness does not alter your
application dependencies. Installing a tool or downloading Python requires
your approval; plugin setup does neither automatically.

Do not run `pip install harness` or `uv tool install harness` against an
unspecified package index. The name alone does not identify the reviewed
artifact. For a development build, use the repository's documented build
checks and install the resulting wheel after verification.

The source repository is private, so there is no Git installation alternative.
A missing release must not silently become an installation from a branch or a
package index.

## Run on macOS or without Bubblewrap: the Linux workspace image

`evaluate` and native `refine` need the Linux sandbox, so the installed `harness`
refuses them on macOS and on Linux hosts without system Bubblewrap; `harness doctor`
reports the sandbox as unavailable, and its `sandbox.advice` and the refusals name
`harness-docker build`. A run made in the image keeps its state in the image's
volume, so `inspect`, `diff`, `adopt`, `rollback` and `recover` of that run go through
`harness-docker` too. The supported path on such hosts is the **Linux workspace image**:
the unchanged runtime, system Bubblewrap and `prlimit`, and root-owned host CLIs on
Ubuntu 24.04, run through Docker. The container is a Linux host substitute, not a
sandbox: Bubblewrap inside it remains the execution boundary, every runtime check is
unchanged, and the Docker daemon (Docker Desktop's VM on macOS) is root-equivalent on
the host. A container is not a supported release host and closes no release gate.

### Build the image

Requirements: Docker Desktop (macOS, Apple silicon or Intel) or Docker Engine 20.10 or
later (for `--security-opt systempaths`), and the installed Harness wheel, which
brings `harness-docker`. Both builders request BuildKit (`DOCKER_BUILDKIT=1`, the
default from Docker Engine 23), which provides the `TARGETARCH` the Codex step needs:

```bash
harness-docker build
harness-docker doctor --json
```

`harness-docker build` needs no checkout. It reads the installed distribution's
`RECORD` and checks the SHA-256 of every file the wheel shipped (the `harness` package
and the wheel's own dist-info; installer files such as `INSTALLER` or
`direct_url.json` are left out). A changed, missing, linked or unhashed file, an
editable install and a version mismatch are refused. It then rebuilds the wheel from
those files in a fresh temporary context, next to the packaged
`harness/project/Dockerfile`, and builds the runtime image `harness:1.0.0` for the
host's own architecture with the invoking non-root user's UID and GID. `--image NAME`
before `build` names another tag and `--show` prints the `docker build` command
instead; `build --json` prints `command`, `image`, `version`, `content_digest` and
`published: false` on stdout and the build log on stderr. The build downloads the
inputs pinned below, the Dockerfile frontend `docker/dockerfile:1` and Ubuntu's own
packages (bubblewrap, util-linux, python3, ca-certificates, curl, gnupg) in the
versions the Ubuntu archive serves at build time; Harness itself comes only from the
installation, and nothing is pushed.

In a checkout after `make setup`, `make docker-build` first runs `make dist`, then
builds the same runtime image from the `dist/` wheel plus `harness:1.0.0-dev` (the
pinned development tools and the root-owned stand-in CLI for the live native test):

```bash
make docker-build
make docker-doctor
```

Both builders label each image with `org.opencontainers.image.version` and
`harness.content-digest`, a SHA-256 over the version and every module and the
Dockerfile in the wheel's `harness` package. Before every command `harness-docker`
computes the same digest from the Harness it runs and refuses an image whose label is
missing or different (exit 3, `unsupported_environment`), so after an upgrade the
previous image cannot keep running: rebuild it with `harness-docker build`. The image
pins:

| Input | Pin | Verification at build time |
| --- | --- | --- |
| Base image | `ubuntu:24.04` by manifest-list digest (resolves to linux/amd64 or linux/arm64) | Docker verifies the digest |
| Claude Code | apt package `claude-code=2.1.292-1` from Anthropic's signed stable repository, installed at `/usr/bin/claude` | The repository key's fingerprint must equal `31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE` before apt trusts it |
| Codex CLI | release `rust-v0.163.0`, `codex-{x86_64,aarch64}-unknown-linux-musl.tar.gz`, installed at `/opt/codex/bin/codex` | The SHA-256 of each tarball is pinned in the Dockerfile and checked with `sha256sum -c` |
| Harness | the wheel `make dist` just built, or the installed wheel that `harness-docker build` rebuilt, in `/opt/harness/venv` | Built from the positive-inventory clean export, or rebuilt only from RECORD-checked installed files; the image label carries its content digest |

Move these pins together (the `ARG`s in `harness/project/Dockerfile`, this table, CHANGELOG.md) and re-run
`make docker-test`, whose host-fidelity group re-verifies both CLIs. The container
account `workspace` is created with the invoking user's UID and GID (`make docker-build`
reads them from `DOCKER_UID` and `DOCKER_GID`), so bind mounts on Linux hosts are owned
by it; Harness refuses root, and `harness-docker build` refuses to run as root. It is not called `harness` because `/home/harness` is the private home
every sandboxed session gets, and the host home must stay distinguishable from it; nor
a name Ubuntu ships (`operator` is a system group), so creating the group for an unused
GID cannot collide. `DOCKER_PLATFORM=linux/amd64` cross-builds the other architecture;
running an emulated image is not supported, because Bubblewrap needs the native kernel.

### Run commands through `harness-docker`

The wheel installs `harness-docker` next to `harness`. Put it in front of the unchanged
command line, once the image is built:

```bash
harness-docker build
harness-docker doctor --json
harness-docker login claude
harness-docker login codex
harness-docker init --project /absolute/project --json
harness-docker refine --project /absolute/project --task-file /absolute/work/task.md --config /absolute/work/harness-config.json --mode parallel --k 1 --dry-run --json
harness-docker evaluate --project /absolute/project --task-file /absolute/work/task.md --config /absolute/work/harness-config.json --candidate-dir /absolute/work/candidate --json
harness-docker inspect RUN_ID --json
harness-docker --mount /absolute/project:ro diff RUN_ID --candidate CANDIDATE_ID
harness-docker --mount /absolute/project adopt RUN_ID --candidate CANDIDATE_ID
```

The wrapper validates the harness arguments with the runtime's own parser, rewrites
relative paths to canonical absolute ones, and starts one container per command with
`--rm --init --pull never --cap-drop ALL --security-opt no-new-privileges --security-opt seccomp=unconfined --security-opt systempaths=unconfined --pids-limit 4096`
(the Makefile's `docker-*` targets use the same flags). The two `unconfined` options
are what an unprivileged Bubblewrap needs inside Docker and nothing more: Docker masks
`/proc` paths, so bwrap cannot mount its private `/proc` (the EPERM already recorded in
`evidence/sandbox-validation.json`), and Docker's default seccomp profile blocks the
namespace syscalls (`CAP_SYS_ADMIN` instead does not help; it fails at `pivot_root`).
The runtime process therefore runs without a seccomp filter, as on a bare Linux host;
the sessions it starts are still confined by Bubblewrap. `--privileged` is never used,
and `HARNESS_DOCKER_RUN_ARGS` refuses it.

| What | How it reaches the container |
| --- | --- |
| `--project` | Bind-mounted read-only at the same absolute path; `diff`, `adopt`, `rollback` and `recover` take it from `--mount` instead (read-write for the last three) |
| `--task-file`, `--config`, `--candidate-dir` | Their directories, read-only, at the same paths |
| `--output` | Its directory, read-write |
| Run state | The named volume `harness-state` at the container's default state root (`--state-volume NAME`, `HARNESS_DOCKER_STATE_VOLUME`); `--state-dir DIR` or `HARNESS_STATE_DIR` mounts that host directory read-write instead |
| Subscription sign-ins | The named volume `harness-auth` (`--auth-volume NAME`, `HARNESS_DOCKER_AUTH_VOLUME`), mounted on every command as the container's `HARNESS_AUTH_DIR` and `CODEX_HOME`; `harness-docker login claude` / `login codex` fill it, and nothing else is mounted for `login` |
| API keys | `-e NAME` for `CLAUDE_CODE_OAUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY`, `ANTHROPIC_API_KEY` and `HARNESS_<NAME>_API_KEY` variables set in your shell, only for `doctor` and `refine`; the value never appears in the command line |
| Network | `--network none`, except `login` (the vendor's sign-in flow) and `refine --allow-model-calls`, whose gateway must reach the provider; sessions stay network-denied by Bubblewrap |
| Terminal | `-i`, plus `-t` when stdin is a terminal, so the typed adoption digest works |

`diff`, `adopt`, `rollback` and `recover` read the project path from the run or
adoption record, so pass `--mount /absolute/project` before the command (`--mount
/absolute/project:ro` for `diff`); `inspect` needs no project. `harness-docker --show ...` prints the exact `docker run` command
without running it. `--image`, `--engine` (any docker-compatible CLI; only Docker is
verified) and the variables `HARNESS_DOCKER_IMAGE`, `HARNESS_DOCKER_ENGINE` and
`HARNESS_DOCKER_RUN_ARGS` override the defaults. The exit status is the inner
`harness` exit status; a missing engine, a missing image and an image that does not
contain this Harness are exit 3 (`unsupported_environment`), and the wrapper never
pulls an image.

On Docker Desktop, bind-mounted host files appear root-owned inside the container.
Harness only needs to read the project, so that is fine, but its state root must be
owned by the running user, which is why the state lives in a named volume by default;
a pre-existing host `--state-dir` is refused there by the ownership checks. Back the
volume up with
`docker run --rm -v harness-state:/state -v "$PWD":/backup ubuntu:24.04 tar -C /state -czf /backup/harness-state.tgz .`
and keep it with the adopted project, because rollback needs the state root's
`.integrity-key` and the adoption directory.

### Test everything inside the image

```bash
make docker-test
make docker-shell
```

`docker-test` mounts the checkout read-only, exports the same clean source copy
`make test` uses, and runs every group inside the dev image: the core group with the
Linux-only sandbox tests and the shipped example evaluated in Bubblewrap, real-CLI
fidelity with the image's Claude Code and Codex, and the live native launch
through the gateway with the root-owned stand-in CLI (`HARNESS_LIVE_SANDBOX=1`). The
summary is written to `evidence/docker-workspace.json`.

### Troubleshooting

- `harness-docker doctor --json` (or `make docker-doctor`) reports `container.detected`
  and, for a failed probe, `sandbox.advice` with the exact flag that is missing:
  `Can't mount proc` means `systempaths=unconfined` is missing; `No permissions to
  create new namespace` or `pivot_root: Operation not permitted` means
  `seccomp=unconfined` is missing.
- Docker Desktop's Enhanced Container Isolation (a Business setting) can block these
  options; the probe then fails closed. Do not use `--privileged`.
- `does not record which Harness it contains` or `contains a different Harness`: the
  image predates the installed Harness (an upgrade or reinstall, or an image built by
  hand). Run `harness-docker build`, or `make docker-build` in the checkout.
  `harness-docker build` itself refuses an editable install and an installation whose
  files no longer match its `RECORD`; reinstall the wheel.
- On an Ubuntu 23.10+ Linux *host*, AppArmor restricts unprivileged user namespaces for
  containers too: the `docker-default` profile denies the mounts Bubblewrap needs, and
  `apparmor=unconfined` is denied user namespaces. Load a named profile that is
  otherwise unconfined but grants `userns` (the hosted CI job `linux-workspace-image`
  in `.github/workflows/ci.yml` shows the exact profile) and pass it with
  `HARNESS_DOCKER_RUN_ARGS='--security-opt apparmor=PROFILE'` for the wrapper or
  `DOCKER_RUN_EXTRA='--security-opt apparmor=PROFILE'` for the `make docker-*`
  targets. This is the profile the hosted CI job loads:

  ```bash
  printf '%s\n' 'abi <abi/4.0>,' 'include <tunables/global>' '' \
    'profile harness-docker flags=(unconfined) {' '  userns,' '}' \
    | sudo tee /etc/apparmor.d/harness-docker >/dev/null
  sudo apparmor_parser -r /etc/apparmor.d/harness-docker
  export HARNESS_DOCKER_RUN_ARGS='--security-opt apparmor=harness-docker'
  ```

  On a Linux host, prefer installing Bubblewrap natively.
- Podman and other engines are untested; `--engine podman` exists, but rootless Podman
  needs `--security-opt unmask=ALL` instead of `systempaths=unconfined`.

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

`stage-marketplace` copies both catalogs and the exact twelve-file payload to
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

The source repository `devsolux/harness` stays private. The public plugin repository
`devsolux/harness-plugin` and its release `v1.0.0` were published on 2026-10-20 (see
[RELEASE.md](RELEASE.md#marketplace-publication)). With these commands both CLIs
installed the plugin from the public Git marketplace into disposable host homes on the
development Mac ([VERIFICATION.md](VERIFICATION.md)); installation on a clean host is
still unverified:

```bash
# Claude Code
claude plugin marketplace add https://github.com/devsolux/harness-plugin
claude plugin install harness@devsolux-harness

# Codex CLI
codex plugin marketplace add devsolux/harness-plugin
codex plugin add harness@devsolux-harness
```

The catalogs declare marketplace `devsolux-harness` and plugin `harness`.
Publication and installation success are independent checks. Do not advertise
these commands as verified on clean hosts until that check passes.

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
3. A way for the gateway to authenticate upstream, chosen with `native.auth_mode`:
   - `subscription` (the default `harness init` writes): your **Claude.ai** or
     **ChatGPT** sign-in, stored once by `harness login claude` or
     `harness login codex` (see [Sign in with a subscription](#sign-in-with-a-subscription)).
     Usage counts against the plan's own rate limits.
   - `api_key`: a provider **API key** (Codex: `OPENAI_API_KEY` or `CODEX_API_KEY`;
     Claude: `ANTHROPIC_API_KEY`; or `HARNESS_<NAME>_API_KEY`) exported in your terminal
     for the command, billed per token.

   Bedrock and Vertex are not supported for native runs.
4. A reviewed `native` section (`init` writes `auth_mode: subscription`; add
   `--auth-mode api_key` for a key):

```bash
harness init --project /absolute/path/to/project --host codex --native-model MODEL --output /absolute/path/to/harness-config.json --json
harness doctor --config /absolute/path/to/harness-config.json --json
```

`MODEL` is the provider's full model id. Every session of the run uses it (proposals,
rollouts, validation and, for Claude, Claude Code's background requests), and the
gateway refuses a request for any other model. Claude Code aliases such as `sonnet` or
`opus` are refused, because Claude Code requests the full id an alias resolves to. To
change the model, edit `native.model` in the configuration (in `api_key` mode together
with that model's prices) and preview again; the model is part of the run identity, so
the result is a separate experiment. The dry run does not contact the provider: an id
that the provider or the plan does not offer fails at run time with the provider's
error. The host CLI also bounds the models: the workspace image pins Claude Code
2.1.292 and Codex 0.163.0, and a model those versions cannot use needs a Harness
release that moves the pins.

In `api_key` mode fill in the provider's current per-million-token prices and a
nonzero `budget.max_estimated_cost_usd`; with a subscription both may stay `0` (the
plan meters usage, so the dollar estimate is informational), while the request,
token, session, concurrency and wall limits are mandatory in both modes. Choose
limits that cover the forecast (`minimum_native_sessions`). List your
acceptance-test files in `protected_paths`.

Size the limits from the forecast. `forecast.sizing` and
`native_readiness.advice` in the dry run do the arithmetic: whether
`native.max_sessions` covers `maximum_native_sessions` (so retried proposals can
finish), whether `budget.max_wall_seconds` covers the minimum sessions at
`native.session_timeout_seconds` with `budget.max_concurrency`, and, for Claude,
whether `budget.max_model_calls` allows `native.max_turns` requests per session.
Advice never raises a limit; a session that reaches its timeout or turn cap is
incomplete and its checks count as failed. Cache reads are charged at the input
price and cache writes at twice it, so the estimate errs high. In `api_key` mode set
`budget.max_estimated_cost_usd` to the amount you accept losing on a run that
ends `budget_exhausted`, and keep `budget.max_concurrency` at 1 until the host's
memory and per-user process limit have been checked. Then preview and, once you
authorize the spend or plan usage, run:

```bash
harness refine --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --mode parallel --k 1 --dry-run --json
harness refine --project /absolute/path/to/project --task-file /absolute/path/to/task.md --config /absolute/path/to/harness-config.json --mode parallel --k 1 --allow-model-calls --json
```

A non-default `native.upstream_base_url` (for example an organization gateway)
also requires `--allow-upstream HOST`. Exit status 0 means an eligible
improvement; 6 means no demonstrated improvement; 4 a budget limit; 9 a provider
or execution failure; 130 an interruption. Every outcome records its evidence.
Do not call internal modules as a workaround for a refused run.

### Sign in with a subscription

`harness login` wraps each vendor's own sign-in. It needs your terminal (a URL or a
device code is shown there) and stores only what the gateway needs:

```bash
harness login claude
harness login codex
```

- **Claude.** `claude setup-token` runs Claude Code's browser sign-in for a long-lived
  subscription token (Anthropic documents it for CI pipelines and scripts): open the URL
  it shows, sign in, then paste the code back at its prompt. Harness
  stores it with mode `0600` in
  `${HARNESS_AUTH_DIR:-${XDG_CONFIG_HOME:-~/.config}/harness}/claude-oauth-token` and
  replaces it in the echoed output. Alternatively export `CLAUDE_CODE_OAUTH_TOKEN`
  yourself for the command; the variable wins over the file, and
  `native.credential_file` points at another file.
- **Codex.** `codex login --device-auth` writes Codex's own `auth.json` under
  `${CODEX_HOME:-~/.codex}` with `auth_mode: "chatgpt"`. Harness reads that file
  (`native.credential_file` overrides the path) for the access token and the ChatGPT
  account id, never writes or refreshes it, and refuses a token that is expired or
  within 15 minutes of expiry: run any `codex` command (which refreshes it) and retry.
  A file holding an API-key sign-in is refused in `subscription` mode.

Both files must be regular files without group or world permissions. Inside the
sandbox the CLI still holds only the revocable session token: Claude Code receives it
as `CLAUDE_CODE_OAUTH_TOKEN` and the gateway swaps in your token upstream; Codex keeps
using the custom `harness_gateway` provider and the gateway translates its requests
to the ChatGPT backend (`chatgpt.com/backend-api/codex`) with your account id.
`harness doctor --config` reports `native_readiness.auth_mode`, `billing` and
`credential_present` without reading the token's value.

Read the vendors' terms before relying on this. Anthropic documents `setup-token` for
automation but states that Claude.ai subscription credentials may not be used by
third-party products: Harness runs the unmodified Claude Code and relays only its own
requests (the documented `ANTHROPIC_BASE_URL` proxy case), but a policy change or an
upstream 401/403 stops a run (`execution_failed`) instead of being retried. OpenAI
documents reusing a ChatGPT sign-in only for trusted private automation and
recommends an API key for most automation. A subscription has no spending cap: the
hard request, token, session and wall limits are the only brakes, and heavy runs
consume your plan's usage window. Stop using a stored sign-in by deleting the token
file (or the `harness-auth` volume) or with `codex logout`.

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
  configuration in version control; in a checkout, re-run `make test-host` after a
  CLI upgrade.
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
  billing cap. Export the key for the run only, then unset it. A subscription sign-in
  has no spending limit: the hard request, token, session and wall caps are the only
  brakes and a run draws on your plan's usage window, so keep the stored sign-in
  private and delete it when you stop using Harness. Use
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
from the result. It repeats `--state-dir` only when `--state-dir` or
`HARNESS_STATE_DIR` chose the state root; the default root is found again without it.
Inside the container `harness-docker` starts (it sets `HARNESS_DOCKER=1`), `next_argv`
is already the wrapper's command line,
`harness-docker --mount /absolute/project:ro diff RUN_ID --candidate ID`, whose
default state root is the `harness-state` volume, and sign-in hints name
`harness-docker login`.

## Upgrade or remove

Review and verify a replacement wheel before upgrading. Recheck plugin/runtime
version agreement and retain the prior wheel and checksum. Never auto-update
during a run or assume state-schema downgrade compatibility.

Runs and adoption transactions are bound to the Harness version that made them: after
an upgrade, `inspect`, `diff` and `adopt` of an earlier run and `rollback` and
`recover` of an earlier adoption are refused (`integrity_error`, "Run belongs to a
different Harness runtime"). Adopt or roll back before upgrading, or keep the prior
wheel to do it later (through the workspace image, also rebuild its image with
`harness-docker build`). The image tag follows the version (`harness:1.0.0`), so run
`harness-docker build` after every upgrade; `harness-docker` refuses an image that
does not contain the installed Harness. Update a marketplace-installed plugin with the
host's own commands:

```bash
claude plugin marketplace update devsolux-harness
claude plugin update harness@devsolux-harness
codex plugin marketplace upgrade devsolux-harness
codex plugin add harness@devsolux-harness
```

Claude Code refreshes a plugin only when its version changes: with an unchanged
version (observed with Claude Code 2.1.282), `claude plugin update` reports
`already at the latest version` and keeps the cached copy. Uninstall and install the
plugin to load changed Skills, then start a new session, because a running session
keeps the Skill text it loaded when it started:

```bash
claude plugin uninstall harness@devsolux-harness
claude plugin install harness@devsolux-harness
```

To remove only the relevant installed component when requested:

```bash
claude plugin uninstall harness@devsolux-harness
codex plugin remove harness@devsolux-harness
uv tool uninstall harness
```

Removing a plugin and removing its runtime are independent actions. Neither
means that project instructions, run evidence, approved experience, or rollback
backups should be deleted. Uninstalling the wheel leaves the workspace image and the
Docker volumes `harness-state` (run state and rollback backups) and `harness-auth`
(the stored Claude token and Codex sign-in); remove them separately with
`docker image rm` and `docker volume rm` once nothing in them is needed. Review the intended data separately before removing
it. Claude marketplace removal also uninstalls plugins from that marketplace;
use individual plugin removal when that is the intended scope.

## Authentication and troubleshooting

Run `harness doctor --json` (add `--config` for native readiness) and read its
named checks; `native_readiness.auth_mode`, `billing` and `credential_present` say
which sign-in a run would use. Sign in only through `harness login` in your own
terminal, or export API keys there. Do not paste keys or tokens into chat, task
files, project configuration, logs, or plugin metadata. A present credential is not
successful authenticated execution; an upstream 401/403 stops the run with
`execution_failed`. Typical refusals: `No Claude subscription sign-in` (run
`harness login claude` or export `CLAUDE_CODE_OAUTH_TOKEN`), `No Codex ChatGPT
sign-in` or `is not a ChatGPT sign-in` (run `codex login` with your ChatGPT account,
or switch to `api_key` mode), and a Codex access token that is expired or about to
expire (run any `codex` command to refresh it).

Plugin invisibility, wrong runtime version, sandbox unavailability, and
authentication failure are distinct problems. Resolve the reported condition
without weakening a gate. If the host cannot provide a direct user terminal,
review remains available and adoption remains unapplied. Broader desktop,
web, cloud, and mobile support requires separate testing; CLI marketplace
packaging does not establish it.
