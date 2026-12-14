# Harness verification

**Release decision: BLOCKED.** The results below verify the implemented native
path, the offline foundation and real host-CLI fidelity on the development host,
and hosted CI ran the real Bubblewrap tests, the shipped example's evaluation
inside Bubblewrap, the live native launch (stand-in CLI) and the Linux workspace
image with its complete in-image suite on ubuntu-24.04 (amd64). Live Claude refinement against the real provider,
on a Claude.ai subscription, ran through the workspace image on macOS, which is not release evidence. They do not
include acceptance on a supported non-root Linux host outside CI, a Codex run against a real provider or the API-key
mode. The machine-readable record is [release-status.json](../release-status.json);
[RELEASE.md](RELEASE.md) lists the remaining acceptance work.

## v1.0.0 baseline, 2026-12-14

`make check` passed all 15 checks. On macOS arm64, the installation-disabled
`make test-all` run passed 250 of 265 tests. Nine skips require a Linux
sandbox and six are host installation probes. See the [test record](../evidence/test-results.json)
for the command and skip reasons. GitHub marketplace and release downloads from
`devsolux/harness` remain unverified.

## Repository consolidation, 2026-12-14

The repository ships both marketplace catalogs directly from `devsolux/harness`.
`make check` passed 13 checks and `make validate-host` passed strict validation of
the marketplace and plugin manifests. `make test-all` on macOS with Claude Code
2.1.282 and Codex 0.163.0 passed 250 of 259 tests, with 9 sandbox-dependent skips.
`make docker-test` passed all 260 tests in the rebuilt Linux workspace image.
With Codex 0.177.4, three Skill-loading checks failed on both this revision and
the previous commit. See [test-results.json](../evidence/test-results.json) for the
counts and skip reasons. Public marketplace installation from `devsolux/harness`
remains unverified. See [RELEASE.md](RELEASE.md) for the publication steps.

## Multi-host packaging, 2026-12-14

- `make check` passed 15 checks, including the installation order in all three
  project READMEs. `make verify-build` found no generated drift.
- `env -u HARNESS_LIVE_SANDBOX -u HARNESS_FAKE_NATIVE_CLI HARNESS_SKIP_HOST_FIDELITY=1 make test-all`
  passed 250 of 265 tests on macOS and skipped nine Linux sandbox entries plus six
  host probes. The maintainer authorized read-only host validation. Six new
  packaging tests passed, including mutations of manifest identity, catalog
  entries, the editor configuration, and the translated README order.
- `claude plugin validate --strict .` and
  `claude plugin validate --strict plugins/harness` both exited zero using
  Claude Code 2.1.282 in disposable configuration. `codex plugin --help` exited
  zero with Codex 0.177.4 and listed the install, list, marketplace and removal
  subcommands.
- `make package skill` built the twelve-file portable ZIP, eleven-file
  Antigravity ZIP, five-file DeepSeek workspace ZIP, and standalone Skill ZIP.
  The three host ZIPs passed checksum and file-parity checks. The archived
  portable and Antigravity manifests validated against schemas fetched directly
  from their official URLs.
- `dsh --profile web --dump-config` exited zero in an isolated home on the
  installed DSH 0.3.0-rc.1 and showed the filesystem Skill provider. This checks
  CLI profile composition. See [PLUGIN-HOSTS.md](PLUGIN-HOSTS.md) for Desktop,
  installation, and host-version limits.

## October 2026 environment

macOS 27.0.1 arm64, Python **3.12.15** (pinned tools from `requirements-dev.txt`),
non-root account, no Bubblewrap. Claude Code **2.1.282** and Codex CLI
**0.163.0-alpha.10.2** were installed in the user's home (not trusted for the
product sandbox, which correctly refuses them). Recorded on 2026-10-19 and
re-recorded on 2026-10-20 (local time; evidence timestamps are UTC) for the
subscription sign-in and legacy cleanup revision. `make check`, `make test-all` and
`make dist verify-dist` were re-run on 2026-10-20 for the README rewrite and `NOTICE`
removal and the three-language plugin README. The results below describe
earlier development builds.
Hosted CI ran on GitHub's ubuntu-24.04 x86_64 image (see Hosted CI below). The
Linux workspace image ran on the same Mac through Docker Desktop 29.8.2 (server
29.8.2, kernel 7.0.14-linuxkit, aarch64), see below.

## October 2026 commands and results

| Command | Result |
| --- | --- |
| `make check` | 14/14 checks passed: syntax (64 Python files), JSON, plugin schema/payload (exactly twelve files with the plugin README in English, German and Turkish, the English one of at least 40 words outside code blocks, no `NOTICE`; the desktop-only OpenAI listing within the directory's limits with square SVG icons), Skills, 76 documented `harness` and 26 `harness-docker` command routes (code fences paired at line starts; before, a ```text block hid the shell blocks after it and only 30 and 17 were checked), 95 links, release identity, scenarios (demos, example dry run and `init`), evidence paths, shell, workflow (`workflow_dispatch` only, 10 pinned actions), ruff, pyright (0 errors). |
| `make test` (core group, isolated clean copy) | 277 run, **268 passed**, 0 failures, 0 errors, 9 skipped. |
| `make test-host` | 6 run, **6 passed** (real Claude Code and Codex, API-key and subscription profiles, loopback provider). |
| `make test-all` | 283 run, **274 passed**, 0 failures, 0 errors, 9 skipped (the same Linux-only skips). |
| `make docker-build` | Built `harness:1.0.0` and `harness:1.0.0-dev` for linux/arm64 from the `dist/` wheel: Ubuntu 24.04 (digest-pinned), bubblewrap 0.9.0, Claude Code 2.1.292-1 (signed apt repository, fingerprint checked), Codex CLI 0.163.0 (SHA-256-pinned tarball). Nothing published. Both images carry the label `harness.content-digest=sha256:4a0b25c24401ea59db37ea53856b5d507ffa6b49297bc436a092f1d612855323`, computed from the `dist/` wheel. |
| `harness-docker build` (installed wheel, outside the checkout) | The `dist/` wheel installed with `uv tool install --reinstall --python 3.12`; from a directory outside the checkout, `harness-docker build --json` checked the installed files against their RECORD, rebuilt the wheel and built `harness:1.0.0` (runtime target) with `harness.content-digest=sha256:4a0b25c24401ea59db37ea53856b5d507ffa6b49297bc436a092f1d612855323`, identical to both `make docker-build` images, and `harness-docker doctor --json` passed against it. An image built before this revision (no label) was refused with `does not record which Harness it contains`, and an image derived from the new one with a different digest label with `contains a different Harness`, both exit 3. |
| Installed-user next steps (uv-installed wheel, macOS arm64) | `harness doctor --json` named `harness-docker build` in its blocker and `sandbox.advice` (no checkout, no INSTALL.md); `harness evaluate` was refused (`sandbox_unavailable`, exit 5) with the same remedy; `harness-docker init --host claude --native-model sonnet` was refused (exit 2) with the full-id message, and with `claude-sonnet-5-5` its message named `harness-docker login claude`; `harness-docker evaluate` on `examples/instruction-policy` returned `next_argv` `harness-docker --mount PROJECT:ro diff RUN_ID --candidate candidate`, which ran unchanged (exit 0, approval digest); `harness-docker doctor --config` for a Codex subscription configuration without a Codex sign-in reported ``run `harness-docker login codex` first``. |
| Claude Code model aliases (zero cost) | Inside `harness:1.0.0` with `--network none`, Claude Code 2.1.292 against a local stand-in server that only logged the request: `--model sonnet` requested `claude-sonnet-5-5`, `--model opus` `claude-opus-5-5`, `--model claude-sonnet-5-5` itself. Hence the alias refusal in `native.model`. |
| Installed build outside the checkout (2026-10-20) | The `dist/` wheel, checked against `SHA256SUMS` and installed with `uv`, the plugin from the staged marketplace and `harness-docker build`, on a project outside the checkout: doctor, image doctor, demo, `init` and native readiness passed; the refine dry run and `evaluate` (`improved`, eligible, 0 model calls) passed; `inspect` and `diff` through the printed `next_argv` passed. `adopt` was refused before its prompt (`user_declined`: Python cannot open the non-seekable `/dev/tty` as a buffered read-write text stream, on Linux and macOS); after the fix the prompt appears in a real terminal through `harness-docker` and a wrong digest is refused with no change. With the fix, the user typed the digests in Claude's terminal panel: `harness-docker --mount PROJECT adopt` returned `state: adopted` (exit 0) and changed only `CLAUDE.md`, a second adoption of the same run on the changed project was refused (`candidate_rejected`, inputs changed since the run), and `harness-docker --mount PROJECT rollback ADOPTION_ID` returned `state: rolled_back` (exit 0) with `CLAUDE.md` byte-identical to its state before the adoption. |
| Plugin refresh (Claude Code 2.1.282) | At the unchanged version 1.0.0, `claude plugin marketplace update` and `claude plugin update` reported `already at the latest version` and kept the cached Skills; `claude plugin uninstall` plus `install` replaced the cache with exactly the new plugin zip. A running session kept the Skill text it loaded at its start. |
| `make docker-doctor` | Inside the image: `runtime_supported` true, sandbox probe **passed**, `/usr/bin/claude` and `/opt/codex/bin/codex` trusted and reporting `2.1.292 (Claude Code)` and `codex-cli 0.163.0` from inside Bubblewrap, `native_execution_enabled` true (a credential and `--allow-model-calls` are still required for any model call). |
| `make docker-test` | Every group inside the dev image: 251 run, **251 passed**, 0 failures, 0 errors, **0 skipped** ([docker-workspace.json](../evidence/docker-workspace.json)). |
| `make docker-probe-hosts` | Inside the dev image: Claude Code 2.1.292 and Codex 0.163.0 each completed one rollout turn inside Bubblewrap through `run_native`, the forwarder and the gateway against the loopback provider, in both authentication modes (root instructions and Skill metadata sent, token only, Claude's tool profile honoured; in the subscription profile Claude's bearer token and Codex's ChatGPT account id reached only the upstream); Codex's inner sandbox fails closed ([host-fidelity-sandbox.json](../evidence/host-fidelity-sandbox.json)). |
| `harness-docker evaluate` / `inspect` / `diff` on `examples/instruction-policy` | From macOS through the wrapper: `improved`, eligible; `inspect` read the run back from the named state volume; `diff --candidate candidate` returned the approval digest (8 diff lines). No model call, no project write. |
| Coverage of `harness/project` | **85%** overall (coverage 7.10.7 in a scratch environment); lowest `runner.py` 75%, whose gaps are the live Linux Bubblewrap launch/probe paths. Measured on an earlier revision, before the `refine --dry-run` temporary-path fix and the static preflight revision; not re-measured. |
| `make probe-hosts` | All fidelity checks passed for both hosts in both authentication modes, Claude Code 2.1.282 and Codex 0.163.0-alpha.10.2 ([host-fidelity.json](../evidence/host-fidelity.json)). |
| `make dist verify-dist` | See [distribution.json](../evidence/distribution.json), which `make verify-dist` now writes itself. Two consecutive `make dist` runs of the same tree produced byte-identical wheel and sdist (`SHA256SUMS` unchanged); the sdist is in its reproducible form (`sdist_reproducible_form`), carries owner 0 without user or group names, and no longer contains `evidence/distribution.json`. The wheel is byte-identical to the previous build. |

The nine core skips are environment-dependent and are **not** passes: the live
native sandbox test and the five real-CLI-inside-Bubblewrap tests (both
authentication modes per host and Codex's inner sandbox; they require
`HARNESS_LIVE_SANDBOX=1` on Linux), the Linux-only root-refusal test, the real
Bubblewrap negative-test class and the shipped example's real-sandbox evaluation (no
sandbox on macOS). Exact names are in [test-results.json](../evidence/test-results.json).
All nine ran and passed inside the Linux workspace image (below).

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
  credential exchange, upstream 401/403 stop, oversize bodies. Subscription
  profiles: `anthropic_oauth` injects the Claude token as a bearer; `openai_chatgpt`
  rewrites `/v1/responses` and `/v1/models` to the ChatGPT backend paths, adds the
  account id and forces `store=false`; the sign-in files are parsed and refused when
  expired, not a ChatGPT sign-in, or readable by group/others; `harness login` for
  both hosts and `harness-docker login` are exercised with fake vendor CLIs, and the
  cost cap and prices are optional only in subscription mode.
- **Sandbox contract.** The native Bubblewrap argv keeps `--unshare-all` and
  `--disable-userns`, binds only the gateway socket, mounts no host home and uses
  the native PATH; unsafe env, non-socket gateway paths, untrusted executables and
  an unavailable sandbox refuse before launch. The loopback forwarder relays to a
  Unix socket and propagates the exit status. Cancellation kills process groups.
- **Static preflight.** A check that cannot start in the sandbox, task text
  with a credential-shaped value and a host CLI outside the mounted directories
  are refused before any state write, check or model call; the dry run reports
  the check limits and the sizing advice.
- **Shipped example and `init`.** On a copy of `examples/instruction-policy`, the
  example's own check (run directly by a sandbox test double) fails for the
  baseline and passes for the candidate, so `evaluate` reports `improved`;
  `inspect`, `diff --candidate candidate`, adoption, an `unchanged` re-evaluation
  after adoption and rollback follow the example's README. `init` proposes the
  project's `README.md` and files below `tests/` (protected), follows no symlink,
  and names absent placeholders in `missing_paths`; `make check` asserts that it
  reproduces the example's inputs. The real-sandbox run of the example is skipped
  here; it passed inside Bubblewrap in hosted CI run 39287361487.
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

## Linux workspace image (Docker Desktop on the development host)

The image defined by `harness/project/Dockerfile` runs the unchanged runtime on Ubuntu 24.04
with system Bubblewrap inside Docker. Containers are started with
`--rm --init --pull never --cap-drop ALL --security-opt no-new-privileges --security-opt seccomp=unconfined --security-opt systempaths=unconfined --pids-limit 4096`
(the set the probe matrix below established) and run as the non-root account
`workspace` (the invoking user's UID/GID). Recorded on 2026-10-19 with Docker Desktop
29.8.2 (kernel 7.0.14-linuxkit, aarch64, Docker's builtin seccomp profile, no AppArmor).

- **Probe matrix** (plain `ubuntu:24.04` with bubblewrap 0.9.0, as uid 1000, the
  repository's own `probe_sandbox()`): default options and `systempaths=unconfined`
  alone fail with `No permissions to create new namespace`; `systempaths=unconfined`
  with `CAP_SYS_ADMIN` fails with `pivot_root: Operation not permitted`;
  `systempaths=unconfined` with `seccomp=unconfined` passes, also with
  `no-new-privileges` and all capabilities dropped. `--privileged` was not tried.
- **Bind-mount ownership**: host files appear root-owned inside the container on
  Docker Desktop; files created inside appear owned by the container user. The state
  root therefore lives in a named volume, which the image initializes as `workspace`,
  mode 0700.
- **`make docker-test`**: 251 run, 251 passed, 0 skipped: the complete suite without
  environment skips: the Bubblewrap negative tests, the root refusal, the shipped
  example evaluated in Bubblewrap, real-CLI fidelity with the image's Claude Code
  2.1.292 and Codex 0.163.0 outside and inside Bubblewrap in both authentication
  modes, Codex's inner sandbox failing closed, and the live native launch through
  the gateway with the root-owned stand-in CLI (the hosted amd64 run below counted
  228, before this revision's tests were added). A first run failed two
  tests because the container account was also called `harness`, so its home
  coincided with the sandbox's private `/home/harness`; the account was renamed and the
  run repeated. The first hosted amd64 run (39313893204) then failed in the image
  build because the name chosen next, `operator`, is a system group on Ubuntu and the
  runner's GID 1001 needed a new group; the account is now `workspace`.
- **Real CLIs inside Bubblewrap**: `harness doctor` inside the image ran
  `claude --version` and `codex --version` under the native session profile and both
  reported their versions. `make docker-probe-hosts` and the live sandbox test then ran
  one full rollout turn per CLI inside Bubblewrap through `runner.run_native`, the
  in-sandbox forwarder and the real gateway against the loopback fake provider, with
  the production rollout argv and environment: both sessions completed, sent the
  candidate root instructions and Skill metadata, held only the session token, and
  Claude Code honoured the restricted tool profile; the same turns passed with the
  subscription profiles (Claude Code signed in through `CLAUDE_CODE_OAUTH_TOKEN`
  with the gateway injecting the placeholder token as a bearer; Codex through the
  gateway's ChatGPT backend translation with the placeholder account id and
  `store=false`) ([host-fidelity-sandbox.json](../evidence/host-fidelity-sandbox.json)). Native
  rollouts against a real provider are recorded for Claude only, under
  [Live native refinement with Claude](#live-native-refinement-with-claude-claudeai-subscription-workspace-image).
- **Codex inner sandbox**: `codex sandbox linux -- /bin/sh -c 'echo ...'` inside the
  session profile fails with `bwrap: Creating new namespace failed: nesting depth or
  /proc/sys/user/max_*_namespaces exceeded (ENOSPC)` and prints nothing: Codex's own
  command sandbox cannot nest under `--disable-userns` and fails closed. Codex
  0.163.0 has no `debug landlock` subcommand; `codex sandbox linux` is its current
  entry point.
- **Product path from macOS**: `harness-docker evaluate` of the shipped example
  reported `improved` and eligible, `inspect` read the run back, `diff` returned the
  approval digest. Adoption was not exercised through the wrapper.

What this does not establish: a container is not a supported non-root Linux host, so
it closes none of the release gates; the amd64 image was not built on this host (hosted
run 39450442130 built and tested it on an ubuntu-24.04 runner, see Hosted CI); Linux
hosts running the image outside CI, Podman and other engines were not tried;
`make docker-test` results are recorded in `evidence/docker-workspace.json` as what
they are.

## Live native refinement with Claude (Claude.ai subscription, workspace image)

Recorded on 2026-10-20 on the development host (macOS arm64, Docker Desktop 29.8.2)
through `harness-docker`: Claude Code 2.1.292 inside Bubblewrap in `harness:1.0.0`,
`native.model` `claude-sonnet-5-5`, `auth_mode` `subscription` with the sign-in that
`harness-docker login claude` stored in the `harness-auth` volume, the gateway relaying
to `api.anthropic.com`, `--mode parallel --k 1`. Limits: 20 sessions, 300 requests,
2,000,000 tokens and 1 h per run; 300 s and 15 turns per session in the first run, 25
turns in the others. The projects were scratch fixtures outside the checkout; nothing
was adopted into a real project. A container is not a supported release host, so these
runs close no release gate.

| Run | Build | Fixture | Result | Sessions | Requests | Tokens (input / output) | Wall |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `r-414e4644b1aa034a-ed1dfc7b…` | `2d2519f` plus the `next_argv` fix | Claude copy of `examples/instruction-policy` (its task asks for exactly the line the check requires) | `unchanged`, not eligible: the baseline and candidate validation rollouts passed 1/1 each | 11 | 42 | 384,678 (374,252 / 10,426) | 135 s |
| `r-55c45563d1470a1d-da8139d7…` | same | `textkit`: add `slugify`; the CI conventions are only in `CONTRIBUTING.md` | `improved`, eligible: baseline 1/2 (CHANGELOG bullet missing in both repetitions), candidate 2/2 | 12 | 50 | 646,675 (501,789 / 144,886) | 212 s |
| `r-af6ec94793bfedc2-b0beb213…` | `c860612`, uv-installed wheel, image from `harness-docker build` | the same `textkit` fixture | `improved`, eligible: baseline 1/2, candidate 2/2 | 12 | 45 | 442,753 (427,074 / 15,679) | 230 s |

All three runs had 0 gateway refusals: real Claude Code in multi-turn rollout and
proposer sessions requested only the configured model. In the third run the printed
`next_argv` was the complete `harness-docker --mount PROJECT:ro diff` command and ran
unchanged; with digests the user typed in Claude's terminal panel,
`harness-docker adopt` returned `adopted` (`CLAUDE.md` from 3 to 19 lines) and
`harness-docker rollback` returned `rolled_back` with `CLAUDE.md` byte-identical to its
state before the adoption. These are single runs of one task with two validation
repetitions per side: a narrow statement about these checks, not a model-quality claim.

## Historical hosted CI

Manual run [39450442130](https://github.com/devsolux/harness/actions/runs/39450442130)
(`workflow_dispatch` via `make github-workflow`, commit `9cc8bb4`, ubuntu-24.04, runner
2.337.0, Docker 28.0.4) passed all three jobs in 3m12s; `offline` and
`linux-confinement` ran on runner image 20261018.339.1 and `linux-workspace-image` on
20261012.334.1. Details are in `evidence/hosted-ci.json`, which keeps the earlier runs;
the previous run 39436695122 on `1f65632` had the same results.

- `offline`: `make check` 14/14 (61 Python files, 29 documented `harness` and 17
  `harness-docker` routes, 81 links, 16 evidence files without machine-local paths,
  `SHA256SUMS` matching `evidence/distribution.json`); `make test` 244 run, 235 passed,
  9 skipped (the live and real-sandbox tests run in the two Linux jobs; Claude Code is
  not installed on the runner), including the new pseudo-terminal confirmation test;
  release status check; clean build and installed-wheel verification with
  `sdist_reproducible_form` and an identical sdist rebuild. The retained artifact's
  `SHA256SUMS` is **identical** to this Mac's: Linux amd64 and macOS arm64 built
  byte-identical wheel and sdist.
- `linux-confinement`: Bubblewrap 0.9.0-1ubuntu0.3 with a `/usr/bin/bwrap`-only
  AppArmor user-namespace profile. The sandbox probe, all 24 `test_project_runner`
  tests, the shipped-example step (3 tests, `harness evaluate` on
  `examples/instruction-policy` inside Bubblewrap, no model call) and the live native
  launch through the gateway (stand-in CLI in root-owned `/usr/lib/harness-ci`,
  loopback provider, zero cost) passed; that step skipped its five real-CLI tests
  because the runner has no Claude Code or Codex.
- `linux-workspace-image`: Docker 28.0.4 on linux/amd64 with the `harness-docker`
  AppArmor profile. `make docker-build` (now with `verify-dist` after `dist`) built
  `harness:1.0.0` and `harness:1.0.0-dev` for amd64 (Claude Code 2.1.292-1 from the
  signed apt repository, the x86_64 Codex 0.163.0 tarball checksum OK). `make
  docker-doctor` inside the image: container detected, sandbox probe passed, both CLIs
  trusted and reporting `2.1.292 (Claude Code)` and `codex-cli 0.163.0`. `make
  docker-test`: 251 run, 251 passed, 0 skipped in 115 s, the same complete suite as on
  this Mac, including both real CLIs inside Bubblewrap in both authentication modes.
  It closes no release gate.

The previous passing run, 39315929825 (commit `99025ea`), had the same three jobs
before the subscription sign-in revision and the research-layer removal: `make check`
16/16, `make test` 213 run, 209 passed, 4 skipped, and the first amd64 workspace-image
job with `make docker-test` 220 run, 220 passed, 0 skipped in 65 s.

The first run of that job, 39313893204 (commit `3db2962`), failed in
`make docker-build` while creating the container account: the runner's GID 1001 was
unused, so the Dockerfile ran `groupadd -g 1001 operator`, and `operator` is a system
group Ubuntu already ships; `offline` and `linux-confinement` passed in that run.
Commit `99025ea` renamed the account to `workspace`. The previous passing run
39287361487 (commit `fccc1b6`) had the same `offline` and `linux-confinement` results
with 193 core tests and no workspace-image job.

The earlier manual run 39274083864 (commit `ee516dd`) passed with 188 core tests
and without the example step; run 39262223263 (commit `e1b63de`) passed the same
jobs with 180 core tests and 22 runner tests. Two runs before them failed
and led to the fixes: 39258216072 (AppArmor restricted unprivileged user
namespaces, so the sandbox probe failed) and 39259464608 (the runner's
`/usr/local/bin` is world-writable, `root:root 777`, so the live test failed
closed on the stand-in CLI's directory).

## Not verified

Live acceptance on a supported non-root Linux host outside CI; native rollouts of
the real Codex CLI against a real provider, and of Claude Code against it on a
supported Linux host (Claude Code against the real provider ran only in the workspace
image on macOS, see above); the workspace image on a Linux host outside CI; the API-key
mode with real prices; a real ChatGPT subscription end to end (`harness login codex`
and a Codex refine on a real plan); model-quality improvement on real tasks; public marketplace
installation; first-party source provenance. Earlier Linux
evidence (`sandbox-validation.json`,
`host-cli-validation.json`, `host-plugin-installation.json`, `baseline-tests.txt`)
describes the previous build and is kept as history.

## Evidence files

| File | Scope |
| --- | --- |
| `evidence/test-results.json` | Historical group counts plus macOS results and skips for the repository consolidation. |
| `evidence/unit-tests.txt` | Historical core group log. |
| `evidence/static-checks.json` | `make check` results and plugin drift check. |
| `evidence/hosted-ci.json` | Hosted CI run 39450442130: per-job results including the amd64 workspace image with both authentication modes, test counts, runner and tool versions, the artifact checksums identical to the macOS build, and the earlier runs (39436695122, 39336264264, 39315929825, the failed first workspace-image run 39313893204 with its cause, 39287361487, 39274083864, 39262223263 and the two failed early runs). |
| `evidence/host-fidelity.json` | Real-CLI fidelity in both authentication modes (API key, and the subscription profiles with placeholder sign-ins) and plugin Skill-loading probes (outside Bubblewrap, on the development host). |
| `evidence/host-fidelity-sandbox.json` | `make docker-probe-hosts`: the image's Claude Code and Codex inside Bubblewrap through `run_native`, the forwarder and the gateway against the loopback provider, in both authentication modes, plus Codex's inner sandbox failing closed. |
| `evidence/docker-workspace.json` | Latest `make docker-test` summary from the Linux workspace image on this host. |
| `evidence/distribution.json` | Wheel/sdist verification for this build, written by `make verify-dist` for exactly the verified artifacts (kept outside the sdist; `make check` compares it with `SHA256SUMS`), including `installed_image_build`: the installed wheel's `harness-docker --show build` labels the image with the wheel's own content digest. |
| `evidence/sandbox-validation.json` | Previous build: Linux sandbox attempt blocked by private `/proc` mount restriction. |
| `evidence/host-cli-validation.json`, `evidence/host-plugin-installation.json` | Previous build: Linux metadata and install checks (Claude 2.1.303, Codex 0.163.0). |
| `evidence/baseline-tests.txt` | Unmodified uploaded regression run. |

Authoring temp and scratch paths in `example-check.json`, `sandbox-validation.*`
and `host-plugin-installation.json` are replaced by `<temporary>`; nothing else
in those records changed. `make check` (`evidence_paths`) rejects home,
temporary and scratch paths anywhere in `evidence/`.
