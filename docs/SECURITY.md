# Security boundaries

Harness treats project files, candidate instructions, model output, terminal
output, and stored records as untrusted at their respective boundaries. Offline
checks and native host sessions share one Bubblewrap boundary. Native execution
runs only with an explicit `--allow-model-calls`; live acceptance on a release
host is still outstanding (see RELEASE.md).

## Project and instruction scope

Product configuration names individual input files and individual editable
instruction files. Traversal, ambiguous paths, symlinks, hard links, devices,
FIFOs, socket files, credential/configuration basenames, and executable candidate
instructions are rejected. Exact-file snapshots do not recursively inspect a
directory supplied in place of a file. Parent directories are opened through
no-follow descriptors; captured file bytes must match the approved snapshot.

Only the host's root `AGENTS.md` or `CLAUDE.md` and approved host Skill `SKILL.md`
files may be changed. Hooks, executable scripts, MCP settings, subagents,
provider settings, and permission policies are outside this surface. Candidate
directories and runtime state remain outside the live project. An instruction
asking for more permission does not change the deterministic policy.

An approved input file is limited to 2 MiB and the full source snapshot to
50 MiB. Existing baseline instructions have a separate 2 MiB total limit; the
complete candidate instruction tree is limited to 64 KiB and the core host/Skill
validator. The larger original limit preserves legitimate pre-existing content
for comparison and restoration without relaxing candidate requirements.

## Offline command confinement

The runner requires Linux, a non-root account, system-managed Bubblewrap and
`prlimit`, and a successful live namespace probe. It mounts only the staged
workspace, required system binary/library paths, a private bounded home and temp
filesystem, minimal `/dev`, and the new namespace's `/proc`. It does not mount
the user's home, project root, state store, other repositories, host config,
authentication files, or arbitrary network sockets. The system dynamic loader's
`/etc/ld.so.cache` is the sole explicit host `/etc` file mounted for runtime
compatibility; the rest of `/etc` is absent.

The default staged source workspace is read-only. The low-level runner API can
bind explicitly approved existing regular files writable; the product acceptance
workflow does not enable that option. Atomic replacement of a file-only write
mount is not supported. Acceptance checks that require build outputs should place
them in the private `/tmp` directory, or use a separately reviewed future runner.

The runner creates separate user, mount, PID, network, IPC, UTS and cgroup
namespaces where supplied by Bubblewrap, drops capabilities, disables nested user
namespaces, cleans the environment, and disables global Git configuration/hooks.
No outbound network is exposed. Merely copying a project or using a Git worktree
does not replace these capability boundaries.

Harness never changes host security settings. On Ubuntu 23.10 and later, AppArmor
restricts unprivileged user namespaces, so the probe fails closed until an
administrator allows them for Bubblewrap. Grant them to `/usr/bin/bwrap` alone
with a dedicated profile ([INSTALL.md](INSTALL.md)) rather than setting
`kernel.apparmor_restrict_unprivileged_userns=0` for every program. The profile
leaves `bwrap` otherwise unconfined, as it was, and only lets it create its
namespaces; the sandbox still drops capabilities and disables nested user
namespaces. The hosted CI job applies the same profile.

A static preflight in `refine --dry-run`, `harness doctor --config`, `evaluate`
and `refine` mirrors the launcher's executable resolution: a bare name must
resolve under `/usr/bin:/bin` on this host, a workspace-relative path must be an
executable approved input, and an absolute path must lie in a mounted system
directory. A configuration whose check could not start is refused before any
check, state write or model call. The preflight executes nothing and is not a
sandbox; the launcher repeats the resolution at run time.

Wall time includes materialization and sandbox startup, stdout/stderr are bounded,
and cancellation/timeouts terminate the supervised process group. PID namespace
teardown handles children that detach from that group. Invalid UTF-8 cannot expand
output past the text budget. A timeout/output-limit event is never a passing check.

## Resource limits and remaining limits

`prlimit` sets soft and hard process address-space, file-size, CPU, descriptor,
core-dump and process-count limits. Memory is **per process**, file size is **per
file**, and process/thread count is Linux's **per real user** RLIMIT_NPROC. The
default 128-process limit can fail early on a busy user account. It is not an
aggregate cgroup memory/cpu quota. Each writable tmpfs has its own size bound.
Root is rejected because the required process-count restriction cannot be
reliably enforced there.

Subprocess capture is capped separately from retained evidence. Each sample
stores at most 8 KiB of redacted stdout and 8 KiB of redacted stderr, with
explicit truncation markers. The maximum 200 samples fit the 32 MiB state
record ceiling even with JSON control-character expansion. Excerpt truncation
does not turn a subprocess output-limit failure into a passing check.

These controls still depend on a supported and patched host kernel, trusted
system binaries, and the configured runtime mounts. They do not defend against
kernel vulnerabilities, privileged administrators, or a malicious process
already acting with the state owner's complete privileges. Real negative
isolation tests must pass on each release platform; a skipped test is a blocker.

## The Linux workspace image (Docker)

Hosts without a Linux sandbox (macOS, Linux without Bubblewrap) run the unchanged
runtime through `harness-docker` in the image `harness/project/Dockerfile` defines. The
container is a **host substitute, not an additional boundary**: the probe, the trusted
executable checks, the mounts and the resource limits above are enforced by the
runtime inside it exactly as on a bare Linux host, and Bubblewrap inside the container
remains the only execution boundary. What the container changes:

- The runtime process runs without Docker's default seccomp filter
  (`--security-opt seccomp=unconfined`) and with the masked `/proc` paths unmasked
  (`--security-opt systempaths=unconfined`), because an unprivileged Bubblewrap cannot
  otherwise create its namespaces or mount its private `/proc`. Capabilities are
  dropped (`--cap-drop ALL`) and new privileges refused; `--privileged` is never used.
  This is the same trust the runtime has on a plain Linux account.
- The Docker daemon is root-equivalent on the host (on macOS inside Docker Desktop's
  VM). Anyone who can run `docker` can read every mount and the credential passed to a
  model-calling `refine` while that container exists; `docker inspect` shows a
  container's environment. The wrapper therefore passes credentials by variable name
  only, only to `doctor` and `refine`, and removes the container when the command ends.
  Subscription sign-ins live in the named volume `harness-auth`, owned by the container
  account and filled by `harness-docker login` (the only other command whose container
  has network); they never appear in a container's environment, but anyone who can
  run `docker` can read the volume.
- The image contains exactly one Harness: the `make dist` wheel, or the installed wheel
  that `harness-docker build` rebuilds only after checking every installed file against
  its RECORD (a changed, missing, linked or unhashed file and an editable install are
  refused). Its build downloads the digest-pinned base image, the fingerprint- or
  checksum-pinned host CLIs, the Dockerfile frontend and Ubuntu's own packages in the
  versions the archive serves at build time; Harness itself comes only from the
  verified wheel. Both builders label the image with the
  wheel's content digest, and `harness-docker` refuses an image whose label is missing
  or differs from the Harness it runs, so an upgrade cannot keep executing the previous
  runtime in the container.
- The project is mounted read-only at its real path; `diff` receives it read-only and
  `adopt`, `rollback` and `recover` read-write through an explicit `--mount`; task,
  configuration and candidate directories are read-only; the state root is a named
  volume owned by the container user (bind-mounted host files appear root-owned on
  Docker Desktop, so a host state directory there fails the ownership checks closed).
- The container has no network (`--network none`) except for `login` and
  `refine --allow-model-calls`, whose gateway must reach the provider; sessions inside
  it are still network-denied by Bubblewrap.
- Both host CLIs are root-owned system installs pinned by version and verified at build
  time (Anthropic's signed apt repository with a fingerprint check; the Codex release
  tarball's SHA-256). The run identity still records each CLI's path, version and digest.

The image provides no evidence for the release gates: a container is not a supported
non-root Linux host, and `make docker-test` results are recorded as such.

## Native host sessions

A native session uses the offline profile with exactly these differences:

- The private staged copy is mounted read-write at `/workspace` (never the live
  project); HOME, `/tmp`, CODEX_HOME and CLAUDE_CONFIG_DIR are fresh tmpfs.
- The only external path is the gateway socket, bound at `/run/harness/gateway.sock`.
  The network namespace is still empty apart from loopback. A small forwarder
  (`/usr/bin/python3 -I -S`) listens on `127.0.0.1:47110` inside the namespace and
  starts the host CLI as its child.
- Synthetic `/etc/passwd`, `/etc/group` and `/etc/hosts` make account lookups
  work; nothing from the host `/etc` besides `ld.so.cache` is mounted.
- Resource limits fit JavaScript/Rust CLIs: 16 GiB address space, 1024
  processes (per real user), 4096 descriptors, 64 MiB per file, 1 GiB tmpfs,
  CPU time up to 8x wall time. Wall time stays the hard bound. A watchdog stops a
  session whose workspace exceeds 256 MiB; there is no aggregate cgroup quota.
- The host executable must be a root-owned, non-writable system install below
  `/usr` or `/opt`, and its directory and every ancestor must be root-owned
  without group or world write; anything else is refused rather than mounted.
  A world-writable directory such as `/usr/local/bin` on GitHub's ubuntu-24.04
  image (`root:root 777`) is refused for that reason. It must also resolve
  inside a directory the session mounts (`/usr/bin`, `/bin`, `/usr/lib`, `/lib`,
  `/usr/lib64`, `/lib64`, or its own directory below `/opt`); a CLI elsewhere,
  `/usr/local` included, is refused as `unsupported_environment` by the static
  preflight instead of failing inside the sandbox.

Codex runs with its own `workspace-write` sandbox and `network_access=false` as
defense in depth. Inside the outer namespace that inner sandbox cannot start:
Codex 0.163.0's Linux sandbox is its bundled bwrap, which needs a nested user
namespace, and the session profile disables those (`--disable-userns`), so
`codex sandbox linux` fails with `Creating new namespace failed` and runs nothing
(verified in the workspace image on arm64; `make docker-probe-hosts` and the live
sandbox test re-check it). Model-issued shell commands in a Codex rollout therefore
fail closed, never unconfined; like Claude rollouts, which have no command tool at
all, Codex rollouts edit files while Harness itself runs the acceptance checks. A
Codex release whose sandbox behaves differently needs re-verification before use. Codex hooks require persisted trust that an
isolated CODEX_HOME never has; no bypass flag is ever passed. The staged
workspace cannot contain `.codex/`, `.claude/settings*.json`, `.mcp.json` or
other host configuration, because those are refused as inputs.

## Credentials and the provider gateway

The credential is read once in the Harness process and lives only in the gateway
thread. Harness never writes it to disk, logs it, stores it in evidence, puts it in
argv or passes it to the sandbox. Its source depends on `native.auth_mode`:

- `api_key`: the variable named by `native.credential_env`, which may only be a
  provider API-key variable (`OPENAI_API_KEY`, `CODEX_API_KEY`, `ANTHROPIC_API_KEY`)
  or `HARNESS_<NAME>_API_KEY`, so a shared configuration cannot point the gateway at
  an unrelated secret.
- `subscription` (default): for Claude, `CLAUDE_CODE_OAUTH_TOKEN` from the
  environment, else the token file `harness login claude` wrote (default
  `${XDG_CONFIG_HOME:-~/.config}/harness/claude-oauth-token`; `HARNESS_AUTH_DIR` or
  `native.credential_file` relocate it); for Codex, the `auth.json` Codex's own
  ChatGPT login wrote under `CODEX_HOME` (default `~/.codex`, or
  `native.credential_file`). Files must be regular, at most 64 KiB and without group
  or world permission bits. Harness never refreshes or rewrites them; it refuses a
  Codex access token that is expired or within 15 minutes of expiry and an
  `auth.json` whose `auth_mode` is not `chatgpt`.

What the gateway injects is fixed per provider profile: `x-api-key` for Anthropic
API keys; `Authorization: Bearer` for the Claude subscription token (Claude Code's
own `anthropic-beta` header passes through unchanged) and for OpenAI API keys;
`Authorization: Bearer` plus `ChatGPT-Account-ID` for the ChatGPT sign-in, whose
requests go to `https://chatgpt.com/backend-api/codex` (`/v1/responses` becomes
`/responses`, `/v1/models` becomes `/models`, and `store` is forced to `false`).
The credential is sent only to the provider's own host (`api.anthropic.com`,
`api.openai.com` or `chatgpt.com`); a different `upstream_base_url` requires the
user to repeat that host with `--allow-upstream` on the command line. Inside the
sandbox the CLI holds only the per-session token in either mode: Claude Code
receives it as `CLAUDE_CODE_OAUTH_TOKEN` (subscription) or `ANTHROPIC_API_KEY`
(API key); Codex always talks to the custom `harness_gateway` provider.

A subscription sign-in is the user's own account credential. Anthropic documents
`claude setup-token` for automation and states that Claude.ai subscription
credentials may not be used by third-party products; Harness runs the unmodified
Claude Code and relays only its own requests through the documented
`ANTHROPIC_BASE_URL` proxy path. OpenAI documents reusing a ChatGPT sign-in only for
trusted private automation. Either vendor can change these positions; an upstream
401/403 stops the run (`execution_failed`) instead of retrying, and a subscription
has no spending cap, so the hard request, token, session and wall limits are the
only brakes.

Sessions authenticate with random per-session tokens that are useless outside
the gateway and revoked when the session ends. Only fixed routes are forwarded
(Anthropic `POST /v1/messages`, `/v1/messages/count_tokens`, `GET /v1/models`;
OpenAI `POST /v1/responses`, `GET /v1/models`, which the ChatGPT profile maps to
the backend paths above) with fixed query values, as
uncompressed JSON naming the configured model. Client credentials and hop-by-hop
headers are dropped. Refusals are non-retryable 400s; both CLIs were observed to
stop after one. An upstream 401/403 stops the gateway and the run
(`execution_failed`) instead of letting the CLI retry. Bedrock and Vertex are not
supported for native runs.

| Limit | Enforcement |
| --- | --- |
| Provider requests (`budget.max_model_calls`) | Hard. Reserved under a lock before forwarding; never exceeded. |
| Native sessions, concurrency, wall time | Hard, in the run budget; a stop cancels every running session. |
| Tokens (`native.max_total_tokens`) | Checked before each request; one in-flight response can overshoot. |
| Estimated cost (`budget.max_estimated_cost_usd`) | Observed tokens × configured prices (cache writes at 2× input), checked before each request. An estimate, not a provider billing cap; required in `api_key` mode, optional (`0` disables it) with a subscription, which the plan meters instead. |
| Partial or interrupted responses | Charged at the request's declared maximum, else one token per relayed byte plus 4096. |
| Session transcript | Hard byte bound; an output flood ends the session as incomplete. |

Retained output passes exact-value redaction (credential and all session tokens)
on raw event streams, and pattern redaction on rendered text. Task text is kept
verbatim in the run manifest, so a task containing a credential-shaped value (a
provider key, a gateway token, an AWS, GitHub or Slack token shape, a private
key block, a bearer token, or an assigned `api_key`/`password` value) is refused
before the project is read; redaction stays defense in depth. The live project
is never written before an explicit adoption.

## Validation integrity

Native validation rollouts are independent of the rollouts the core saw.
Workspace capture refuses links, hard links, special files, unreadable
directories and oversize trees instead of skipping them. Before every check the
files named in `protected_paths` are restored to their snapshot bytes and files
a rollout added inside their (non-root) directories, such as a new
`conftest.py`, are removed; each restoration is recorded in the evidence.
Without `protected_paths` a rollout could edit the acceptance tests; `harness init`
protects the files it finds below `tests/` (the native template's placeholder test
file otherwise), and you should list every acceptance-test file you add. Claude
sessions whose reported tools or MCP servers exceed the requested profile are
marked incomplete.

## Evidence, approval, and restoration

Private owner-only state stores use authenticated immutable JSON records, SHA-256
content hashes, bounded artifacts, and project-scoped IDs. Seals detect corruption
and modifications outside the state API. A malicious same-user process able to
read the sealing key can forge local records; seals are not a separate security
principal. Never mount the state root into a worker.

The exact instruction diff and original revision are reviewed before adoption.
New adoption also requires the runtime source hash bound by the evaluation;
changing code without changing the version does not authorize cached evidence.
Inspection and restoration retain their separate historical-record semantics.
The user types the complete digest in their controlling terminal; automatic
Skills/agents must not supply it. This is a direct-user workflow boundary, not
hardware attestation that an operating-system user is human. There is no blanket
`--yes` permission and no policy controlled by model output.

Project-level locks serialize Harness transactions. Backups, journals and
per-file checks protect failures and observed concurrent edits. No `git reset`,
force checkout, commit, push, or deploy occurs. Independently running editors do
not honor the lock, so a write can race between a content check and filesystem
replacement. POSIX lacks a general content-CAS rename. Finish edits to the
approved instruction files before adopting; post-adoption edits cause rollback
to refuse rather than overwrite them.

Restoration uses the authenticated adoption transaction even if experimental
evidence is removed. Retain the state-root `.integrity-key` and the complete
adoption directory: `transaction.json`, `journal.json`, `backups/` and `staged/`.
Use the matching supported runtime and state schema. Keeping only backup bytes
or a transaction folder without the root key cannot restore a transaction.

## Continuous integration

The workflow (`.github/workflows/ci.yml`) runs only when dispatched manually,
grants `contents: read`, pins every action to a commit SHA, reads no repository
secrets and publishes nothing; it only retains unpublished candidate
distributions as a 14-day run artifact. `make check` enforces the trigger,
permission, pinning and no-publishing rules. The live native test uses a
stand-in CLI and a loopback fake provider, so CI never holds a provider
credential or makes a model call. The `linux-workspace-image` job builds the Docker
image from the vendors' pinned, verified packages and runs the suite inside it under
the same non-privileged flags, with an AppArmor profile that only grants the
container user namespaces; it pushes no image and reads no secret.
There is no automatic expiry, background deletion, cloud
sharing, or trusted experience import. Owner-requested removal of an entire
project state namespace removes its records and rollback capability; never remove
an active transaction. `inspect` reads individual known runs without global scans.
