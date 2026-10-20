# Changelog

## Unreleased

Changes after the 1.0.0 release. The plugin READMEs go out under 1.0.0 as a
documentation update; everything else reaches the public repository only with the next
version (AGENTS.md).

### Plugin README in English, German and Turkish

- `make public-plugin-push` may update the READMEs under a released version: when only
  the plugin's three READMEs or the public root README changed, it commits "Harness
  plugin <version>: documentation (v<version> unchanged)" and leaves the tag and release
  untouched; any other changed file under a released version is still refused.
  AGENTS.md and docs/RELEASE.md state the rule; `tests/test_public_plugin.py` covers both
  sides.

- `plugins/harness/README.md` takes over "Why Harness", "With and without Harness",
  "When Harness is worth it" and "How it works" from the project READMEs, and
  `README.DE.md` and `README.TR.md` carry the same content in German and Turkish, each
  linking the other two. The Skills and the reference document stay in English, which
  all three say. The plugin payload is twelve files.
- `tests/test_public_plugin.py` keeps the three factually identical: the same headings,
  code blocks, inline code, table rows, list items and URLs.
- `make check`: the route check pairs code fences at the start of a line, so a ```text
  block no longer shifts the pairs and hides the shell blocks after it. It now checks 76
  documented `harness` and 26 `harness-docker` commands instead of 30 and 17; the
  commands in the project READMEs, which open with such a diagram, had gone unchecked,
  and all of them pass. `tests/test_validate_skill.py` states the parser's contract.

## 1.0.0 — 2026-10-20

Published through the public plugin repository `devsolux/harness-plugin`: release
`v1.0.0` at its commit `30f1af3`, exported from source commit `ac70f7f`, with the wheel
(SHA-256 `b6a64b96f5584040d617500ca6e752a8d1749478c2133befe9d813e5e91707de`) and its
`SHA256SUMS`. The production/native release gates in `release-status.json` remain open;
it is not advertised as production ready.

### Releases update the public plugin repository (this revision)

- AGENTS.md: the public repository `devsolux/harness-plugin` changes only with a release
  the user asked for, never with an ordinary commit (`make github-push` never touches
  it), and every release must update it: raise the version for a new release,
  `make release` and `make github-push`, then `make public-plugin-push` and
  `make public-release`. Agents may run the last two only for such a release; they still
  never submit to the plugin directories or edit the gate record.
- `scripts/public_plugin.py` with `make public-plugin-create` (once: public, issues on,
  wiki off, topics, commits under the account's GitHub noreply address),
  `make public-plugin-push` (exports from the clean, pushed source commit, commits
  "Harness plugin <version>" naming it, pushes `main` fast-forward only, refuses a changed
  plugin under a released version) and `make public-release` (tags the pushed public
  commit, uploads exactly the verified wheel and `SHA256SUMS`, downloads and compares
  them, never replaces a tag). `tests/test_public_plugin.py` covers each refusal against
  local bare repositories and a stand-in `gh`.
- docs/RELEASE.md records the maintainer's decision to publish 1.0.0 through the public
  repository with the open gates stated, and the release steps.

### OpenAI desktop-only listing (this revision)

- `plugins/harness/plugin.json` carries the OpenAI plugin directory listing in
  `extensions.com.openai`: `requires_local_executor: true` (Harness runs local programs,
  so OpenAI lists it as a desktop-only, Skills-only plugin), a subtitle cut to the
  30-character limit, a long description, capabilities, default prompts, website and
  support URLs of the public plugin repository, a brand color, `logo` and `composerIcon`,
  and `publication.release_notes`.
- Two original square SVG icons in `plugins/harness/assets/`; the plugin payload is now
  ten files, and the plugin README shows the logo.
- `make check` enforces the listing: the local-executor flag, the directory's field limits,
  https URLs, and icons that are square SVGs of at least 48 px below `./assets/`.
  `tests/test_plugin_contract.py` states the extension keys, including that no hooks or app
  references are declared, which the public directory refuses.
- docs/RELEASE.md: the OpenAI steps now list what is prepared and what stays manual
  (identity verification, allowlisting through an OpenAI representative, the Skills-only
  ZIP upload). Review test cases and a demo recording are needed only for MCP review, not
  for this Skills-only plugin.

### Public plugin repository for the marketplaces (this revision)

- The source repository stays private; the plugin is published from the separate public
  repository `devsolux/harness-plugin`, whose `v1.0.0` release is to carry the wheel and
  a `SHA256SUMS` naming it. Both manifests' `repository` now name it, and
  `references/runtime-setup.md` and docs/INSTALL.md download the wheel from that release
  and verify it; the Git installation from the private repository is gone.
- The plugin payload gains `plugins/harness/README.md`, the Claude directory listing, and names everything the plugin runs, sends and fetches. `make check` blocks a
  README under 40 words outside code blocks, as the directory does.
- `make public-plugin` (`scripts/build_plugin.py --public-repo` and `--release-assets`)
  writes the public repository's tree (both catalogs, the payload,
  `plugins/public-repository-README.md` as its README, the LICENSE, a `.gitignore`) and
  the release assets outside the checkout, refuses entries it does not write except
  `.git`, accepts only the wheel that `SHA256SUMS` and `evidence/distribution.json` both
  record, and validates the result with `claude plugin validate --strict`. It publishes
  nothing. `tests/test_public_plugin.py` states the contract.
- docs/RELEASE.md: the manual marketplace steps for the maintainer (public repository,
  release, clean-host check, Claude directory, and what the OpenAI desktop-only listing
  still needs). AGENTS.md, README.md, README.DE.md and README.TR.md name the public
  repository. `release-status.json` is unchanged.

### Agent workflow (this revision)

- AGENTS.md: run `make release` before every `make github-push` (which rebuilds none
  of the artifacts, so the zips in `dist/` lagged behind each pushed commit), and
  reinstall the tool after a build changes the wheel so `harness` and
  `harness-docker` in `~/.local/bin` match `dist/`, with a rebuilt image when the
  package's content digest changes.
- README.md, README.DE.md, README.TR.md: the status banner says "feature-complete and
  extensively tested; not yet released" with the verified facts (250 tests on macOS,
  251 in the workspace image, hosted CI with real Bubblewrap, byte-identical artifacts
  on both platforms, the live Claude refinement with adopt and rollback) and the gates
  still open before a release. `release-status.json` is unchanged
  (`release_ready: false`); readiness stays the maintainer's decision.

### Hosted CI run 39450442130 (this revision)

- Run 39450442130 (`workflow_dispatch`, commit `9cc8bb4`) passed all three jobs on
  ubuntu-24.04 in 3m12s with the same results as run 39436695122: `make check` 14/14
  and the core group 244 run, 235 passed, 9 environment skips; the sandbox tests, the
  shipped example and the live native launch; `make docker-test` 251 run, 251 passed,
  0 skipped on amd64. `linux-workspace-image` ran on the older runner image
  20261012.334.1, the other jobs on 20261018.339.1; `evidence/hosted-ci.json` now
  records the image per job. The artifact's `SHA256SUMS` again equals the macOS arm64
  build. Recorded in `evidence/hosted-ci.json` (39436695122 moved to `earlier_runs`),
  VERIFICATION.md, RELEASE.md and the README status tables.

### Live Claude refinement recorded (this revision)

- VERIFICATION.md records the three live Claude refinements of 2026-10-20 against the
  real provider on a Claude.ai subscription, through `harness-docker` on macOS arm64
  (Claude Code 2.1.292, `claude-sonnet-5-5`): one `unchanged` (the instruction-policy
  copy, whose task names the required line) and two `improved`, the last with the
  `c860612` build installed as a user would, its `next_argv` run unchanged, and adopt
  and rollback with digests the user typed (`CLAUDE.md` restored byte-identical). 0
  gateway refusals in every run. A container closes no release gate.
- README.md, README.DE.md, README.TR.md: the status banner no longer says that no run
  against a real provider was recorded; the status table names the live Claude refine.
  VERIFICATION.md's summary and "Not verified" now leave open Codex against a real
  provider, Claude Code on a supported Linux host, the API-key mode and a real ChatGPT
  subscription.
- `release-status.json` is unchanged: agents do not edit gates, so the
  `native_provider_transport` reason ("Authenticated traffic to the real provider hosts
  has not been exercised") is now stale for Claude and is left to the maintainer.

### Hosted CI run 39436695122 (this revision)

- Run 39436695122 (`workflow_dispatch`, commit `1f65632`) passed all three jobs on
  ubuntu-24.04 in 3m09s: `make check` 14/14 and the core group 244 run, 235 passed, 9
  environment skips in `offline`; the sandbox tests, the shipped example and the live
  native launch in `linux-confinement`; and the amd64 workspace image with `make
  docker-test` 251 run, 251 passed, 0 skipped. The retained artifact's `SHA256SUMS`
  equals the one built on this Mac, so wheel and sdist are byte-identical across Linux
  amd64 and macOS arm64. Recorded in `evidence/hosted-ci.json` (the previous run
  39336264264 moved to `earlier_runs`), VERIFICATION.md, RELEASE.md and the README
  status tables.

### Adoption confirmation in a real terminal (this revision)

- `adopt`, `rollback` and `recover` could not be confirmed in any terminal: `_confirm`
  opened `/dev/tty` as a buffered read-write text stream, which Python refuses for a
  non-seekable file, so on Linux, macOS and inside `harness-docker` the command
  stopped with `user_declined` before the digest prompt appeared. Every test replaced
  `_confirm` with a stand-in. The terminal is now opened unbuffered in binary mode;
  the prompt, the exact-digest comparison, the refusal codes and the absence of any
  `--yes` or piped confirmation are unchanged. Found by testing the built wheel,
  plugin and `harness-docker` as an installed user outside the checkout.
- New test `test_confirmation_reads_the_typed_digest_from_a_real_terminal` drives
  `_confirm` in a child whose controlling terminal is a pseudo-terminal: the exact
  digest is accepted and another one refused. It fails against the former code.
- INSTALL.md: Claude Code refreshes a plugin only on a version change (`claude plugin
  update` reports `already at the latest version` and keeps its cache); uninstall and
  install it, and start a new session, because running sessions keep the Skill text
  they loaded.
- README (all three) and INSTALL.md: `uv tool install` places the commands in
  `~/.local/bin`; a terminal without it on its `PATH` reports `command not found`, which
  `uv tool update-shell` (once, then a new terminal) or the full path resolves. Seen
  when the macOS Terminal app could not find `harness-docker`.
- `make docker-build` runs `verify-dist` after `dist`, so its rebuilt `SHA256SUMS` and
  `evidence/distribution.json` stay one pair; before, the next `make check` refused
  the mismatch.
- Verified on this Mac: the new pseudo-terminal test passes and fails against the
  former code; `harness-docker adopt` with a wrong digest reaches the prompt and is
  refused without changes; `make test` 244 run, 235 passed, 9 skipped; `make test-all`
  250 run, 241 passed, 9 Linux-only skips; `make docker-test` 251 run, 251 passed, 0
  skipped. Afterwards, with digests the user typed: `harness-docker adopt` returned
  `adopted` (exit 0), a second adoption of the changed project was refused, and
  `harness-docker rollback` returned `rolled_back` with `CLAUDE.md` byte-identical to
  its state before the adoption.

### Reproducible sdist (this revision)

- `make dist` gave a different sdist on every build although its contents were
  byte-identical: `python -m build` stored each file's checkout mtime, the build time
  for every directory and `PKG-INFO`, the building account's uid, gid and user and
  group names (the maintainer's local account name was in every sdist), filesystem
  order, and the archive's name and time in the gzip header. `scripts/build_release.py`
  now rewrites the sdist (`normalized_sdist`): sorted members, `SOURCE_DATE_EPOCH` on
  every member, owner 0 without names, modes 0644/0755 keeping the executable bit, PAX
  extended headers only where needed, and a gzip header without name or time. Two
  consecutive `make dist` runs now give byte-identical wheel and sdist, so a local
  release no longer rewrites `SHA256SUMS`; the wheel was already reproducible and is
  unchanged.
- `evidence/distribution.json` names the sdist's own checksum, so it is excluded from
  the sdist (`MANIFEST.in`). `make verify-dist` writes it (`--evidence`) for exactly the
  artifacts it verified, checks that the sdist holds no such record and is in its
  reproducible form (`sdist_reproducible_form`), and `make check` (`release_identity`)
  refuses a `SHA256SUMS` that names other artifacts than the record.
- `make release` runs `dist verify-dist` before `package source skill`, so the source
  zip packs the record of the build it accompanies; before, the first release zipped
  the previous record and only a second run caught up.
- New `tests/test_release_artifacts.py`: two archives differing in member times, order,
  owner, modes and gzip header normalize to the same bytes, keep names, contents and
  executable bits, stay a fixed point, and refuse links; the record stays outside the
  sdist.
- Verified on this Mac: two consecutive `make dist` runs of one tree gave identical
  `SHA256SUMS` (wheel unchanged from the previous release); `make verify-dist` wrote
  the record with `sdist_reproducible_form` true; `make check` 14/14; `make test` 243
  run, 234 passed, 9 skipped; `make test-all` 249 run, 240 passed, 9 Linux-only skips;
  `make docker-test` 250 run, 250 passed, 0 skipped.

### Installed users, model selection and accuracy (this revision)

- `harness doctor` and the `evaluate`/`refine` refusals point an installed user at
  `harness-docker build` instead of a checkout and INSTALL.md: on macOS, and now also
  on Linux without system Bubblewrap (with the distribution packages as the other
  remedy). The AppArmor advice names `HARNESS_DOCKER_RUN_ARGS`, and INSTALL.md shows the
  container profile the hosted CI job loads.
- `harness-docker` marks its container with `HARNESS_DOCKER=1`. Next steps inside it
  name the command the user types on the host: `next_argv` is the complete
  `harness-docker --mount PROJECT:ro diff RUN_ID --candidate ID` command line, and the
  sign-in hints of `init` and the gateway say `harness-docker login claude|codex`
  (a sign-in on the host never reaches the container's auth volume).
- `native.model` for Claude refuses Claude Code's aliases (`sonnet`, `opus`, `haiku`,
  `default`, `opusplan`, `best`): Claude Code requests the full id an alias resolves to
  (observed in the image with Claude Code 2.1.292 against a local stand-in server,
  `--model sonnet` requested `claude-sonnet-5-5`), so the gateway's exact model pin
  would have refused every request of such a run.
- The refine and review Skills route every command through `harness-docker` (with the
  `--mount` that `diff`, `adopt`, `rollback` and `recover` need) when setup chose the
  workspace image; setup recognises that case from the doctor's advice, names
  `harness-docker login`, explains choosing and changing the model, and no longer says
  the user must enter limits that `init` already writes.
- Documentation: how to choose and change the model (full id, one model per run,
  prices with it in `api_key` mode, part of the run identity, provider errors only at
  run time, models bounded by the pinned CLIs); that runs and adoptions are bound to
  the Harness version, so rollback after an upgrade needs the earlier wheel; plugin
  update commands; removing the image and volumes; a Linux install from a wheel file
  without a checkout. Corrected: the image build also downloads the Dockerfile
  frontend and Ubuntu's own packages, and BuildKit is requested explicitly
  (`DOCKER_BUILDKIT=1` in `harness-docker build` and `make docker-build`), because
  Docker Engine 20.10 to 22 do not default to it.
- Verified on this Mac: `make check` 14/14 (29 `harness` and 17 `harness-docker`
  documented routes); `make test` 239 run, 230 passed, 9 skipped; `make test-all` 245
  run, 236 passed, 9 Linux-only skips; `make docker-test` 246 run, 246 passed, 0
  skipped. With the uv-installed wheel: host `doctor` and `evaluate` named
  `harness-docker build`; `harness-docker init` refused `sonnet` and named
  `harness-docker login claude`; the container's `next_argv` ran unchanged; the Codex
  hint named `harness-docker login codex`; `harness-docker build` and both
  `make docker-build` images carried the same content digest. Not verified: Linux
  without Bubblewrap (unit test only), BuildKit on Docker Engine 20.10 to 22, the
  plugin update commands, and the container AppArmor profile outside hosted CI.

### `harness-docker build` for installed users (this revision)

- An installed Harness builds its own workspace image: `harness-docker build` reads the
  installed distribution's RECORD, checks the SHA-256 of every file the wheel shipped
  (installer files, console scripts and bytecode are left out), refuses a changed,
  missing, linked or unhashed file, an editable install and a version mismatch, rebuilds
  the wheel deterministically in a fresh temporary context and runs
  `docker build --target runtime` there as the invoking non-root user's UID/GID.
  `--image`, `--show` and `build --json` are supported. No checkout is needed; Harness
  comes only from the installation and nothing is pushed. Before, the
  setup Skill told installed macOS users to build from a checkout with
  `make docker-build`.
- The image definition moved from `docker/Dockerfile` to `harness/project/Dockerfile`
  and ships in the wheel and sdist (package data, `MANIFEST.in`); `make docker-build`
  builds from the same file, and `docker/` and its source-inventory entry are gone.
- Both builders label the image with `org.opencontainers.image.version` and
  `harness.content-digest` (SHA-256 over the version and every module and the
  Dockerfile in the wheel's `harness` package; `python -m harness.project.docker_image
  WHEEL` prints the labels for the Makefile). `harness-docker` computes the same digest
  from the Harness it runs and refuses an absent image, an unlabelled one and one with a
  different digest (exit 3), so an upgrade cannot keep running the previous runtime.
  Images built before this revision carry no label and must be rebuilt.
- New module `harness/project/docker_image.py` and `tests/test_docker_image.py` (a
  uv-style installation with installer files, console scripts and an unhashed bytecode
  entry; tampering, a missing module, a symlink, an unhashed entry, an editable install,
  a version mismatch; pip installs the rebuilt wheel). RECORD is parsed directly because
  `importlib.metadata`'s `Distribution.files` drops entries whose file is missing.
  `tests/test_docker_cli.py` covers `build` and the label check;
  `scripts/verify_distribution.py` requires the Dockerfile in the wheel and checks that
  the installed wheel's `harness-docker --show build` labels with the wheel's own
  digest (`installed_image_build` in `evidence/distribution.json`); the `routes` check
  in `make check` now also validates every documented `harness-docker` command.
- README.md, README.DE.md, README.TR.md, INSTALL.md, ARCHITECTURE.md, SECURITY.md,
  RELEASE.md, VERIFICATION.md, AGENTS.md, the setup Skill and its runtime reference
  describe `harness-docker build` as the installed users' path.
- Verified on this Mac (Docker Desktop 29.8.2, arm64): `make check` 14/14 (60 Python
  files; 29 `harness` and 16 `harness-docker` documented routes); `make test` 237 run,
  228 passed, 9 skipped; `make test-all` 243 run, 234 passed, 9 Linux-only skips;
  `make docker-test` 244 run, 244 passed, 0 skipped; `make dist verify-dist` passed with
  `installed_image_build.matches_wheel`. The uv-installed wheel's `harness-docker build`
  built `harness:1.0.0` from outside the checkout with the same
  `harness.content-digest` as both `make docker-build` images, and
  `harness-docker doctor` passed; an unlabelled and a differently labelled image were
  refused (exit 3).

### Review command under harness-docker (this revision)

- `next_argv` from `evaluate` and `refine` repeats `--state-dir` only when
  `--state-dir` or `HARNESS_STATE_DIR` chose the state root. With the default root it
  is `harness diff RUN_ID --candidate ID`, so it runs unchanged after
  `harness-docker --mount /absolute/project:ro`; before, it named the container's
  state root, which the wrapper refused as a missing host directory. Found by running
  `examples/instruction-policy` through `harness-docker` on macOS; the new test
  `test_next_argv_names_the_state_root_only_when_it_was_chosen` states the contract.
- Verified on this Mac: `make check` 14/14; `make test` 222 run, 213 passed, 9
  skipped; `make test-all` 228 run, 219 passed, 9 Linux-only skips; `make docker-test`
  229 run, 229 passed, 0 skipped; `make dist verify-dist` passed. `SHA256SUMS` and
  `evidence/distribution.json` carry the rebuilt wheel and sdist checksums.

### README rewrite, NOTICE removal and legacy cleanup (this revision)

- `README.md`, `README.DE.md` and `README.TR.md` rewritten with one structure and the
  same facts: why Harness (the system, not the model) with a with/without comparison,
  when it is worth it, how it works, model usage and limits (only
  `refine --allow-model-calls` calls a model; the session forecast; the defaults
  `init --native-model` writes; cached input tokens count toward
  `native.max_total_tokens`; subscription versus API key; why `harness login` exists),
  requirements, installation for Linux and for macOS through the workspace image,
  usage, limitations (no shell in rollouts, one task per run, deterministic checks,
  small samples, the measurement environment, verified CLI versions), security,
  plugin, development, verification status and license. `evaluate` is described as
  running the approved checks only, without the agent. The READMEs end the
  verification status with a pointer to VERIFICATION.md, which keeps the list of what
  is not verified.
- The project ships no `NOTICE` file: the root `NOTICE` and the generated
  `plugins/harness/NOTICE` are removed, `pyproject.toml` lists only `LICENSE` in
  `license-files`, and `MANIFEST.in`, `scripts/build_plugin.py`,
  `scripts/build_release.py` and `scripts/validate_skill.py` no longer copy, export or
  expect it. The plugin payload is seven files, enforced by the exact payload
  inventory in `make check` and the plugin contract test. The `source_rights` gate
  keeps its status (`blocked`) and reason; its evidence is now `LICENSE`. INSTALL.md and
  RELEASE.md point at that gate.
- Legacy cleanup for the fresh project: `scripts/verify_distribution.py` loses its
  `REMOVED` list and every check for files of the former research layer (`harness/cli`,
  `harness/substrate`, `harness/benchmarks`, `harness/_assets`, `ASSETS`/`THIRD_PARTY`
  settings, the `harness-demo` alias); `scripts/build_release.py` loses the empty
  `REMOVED_PATHS` and the `dependencies/` checkout guard, so the positive source
  inventory alone defines the export. `.gitignore` drops `runs/` and `dependencies/`.
  Docstrings and comments in `harness/config.py`, `harness/demo.py`,
  `harness/project/codex_events.py` and `scripts/doctor.py`, and the related passages of
  AGENTS.md, ARCHITECTURE.md, INSTALL.md and RELEASE.md, describe the current project
  instead of removed components. `harness/core` is unchanged. Recorded evidence and the
  dated entries below keep their historical names.
- Recorded on the macOS arm64 development host: `make check` 14/14 (7-file payload,
  29 routes, 81 links); `make test-all` 227 run, 218 passed, 9 Linux-only skips;
  `make verify-build` without drift; `make dist verify-dist` passed, with the new wheel
  and sdist hashes in `SHA256SUMS` and `evidence/distribution.json`. The workspace
  image, `make docker-test` and hosted CI were not re-run for this revision.

### Subscription sign-in and legacy cleanup (this revision)

- Native refinement works with a Claude.ai or ChatGPT subscription, no API key:
  `native.auth_mode` (`subscription`, the new `harness init` default, or `api_key`),
  `harness login claude` (wraps `claude setup-token`; the token is stored 0600 under
  `~/.config/harness`, never echoed) and `harness login codex` (wraps
  `codex login --device-auth`; Harness only reads Codex's own `auth.json` and refuses an
  expired or non-ChatGPT sign-in). New gateway profiles `anthropic_oauth` (Bearer) and
  `openai_chatgpt` (Bearer plus `ChatGPT-Account-ID`, upstream
  `chatgpt.com/backend-api/codex`, `store=false`); the sandboxed CLI still holds only
  the per-session token. Token prices and the cost cap are optional in subscription
  mode; every other limit stays mandatory. Doctor and the dry run report `auth_mode`,
  `billing` and `credential_present`. `harness login claude` runs the vendor flow on a
  300-column pseudo-terminal so its sign-in URL and paste-the-code prompt render (a piped
  first version swallowed the prompt) and the token cannot wrap; the token is redacted
  in the relayed output even when it arrives split across chunks.
- `harness-docker login claude|codex` runs the sign-in inside the image with network
  and only the new named volume `harness-auth` mounted (`--auth-volume`,
  `HARNESS_DOCKER_AUTH_VOLUME`); every command mounts it; `CLAUDE_CODE_OAUTH_TOKEN`
  joins the by-name credential allowlist.
- Zero-cost verification of both modes: the fake provider serves the ChatGPT backend
  routes; host fidelity (`make test-host`, `make probe-hosts`), the in-sandbox probes
  (`make docker-probe-hosts`) and `tests/test_native_sandbox_live.py` run each real
  CLI in both authentication modes with placeholder credentials.
- Hosted CI run 39336264264 (`workflow_dispatch`, commit `0c96b10`) passed all three
  jobs on ubuntu-24.04: `make check` 14/14 and the core group 221 run, 212 passed,
  9 environment skips in `offline`; the sandbox tests, the shipped example and the
  live native launch in `linux-confinement`; and the amd64 workspace image with
  `make docker-test` 228 run, 228 passed, 0 skipped, including both real CLIs inside
  Bubblewrap in both authentication modes. Recorded in `evidence/hosted-ci.json`.
- Legacy research layer removed: `harness/benchmarks`, `harness/substrate`,
  `harness/cli` and its console scripts (`harness-research`, `-judge`, `-report`,
  `-setup`, `-check`, `-bridge`), `harness/install.py`, `harness/preflight.py`,
  `setup.py`, `third_party/`, `dependencies/` (pins and asset hashes), the `render`
  and `bridge` extras, `requirements-render.txt`, the research scripts and docs
  (`BENCHMARKS.md`, `EXPERIMENTS.md`, `SETUP.md`), the Make targets `outdated`,
  `provenance`, `test-rendering` and `setup-render`/`setup-pdf`, the `provenance`
  and `pins` checks, the rendering test group and the doctor field
  `research_assets_available`. `harness/core` is kept unchanged; the Codex event
  renderer moved to `harness/project/codex_events.py`; the demo uses its own
  surface-only substrate (run namespace `demo-stub-*`); `harness/config.py` keeps
  only the settings core reads; `NOTICE` is first-party only.

### Native execution (this revision)

- `harness refine --allow-model-calls`: native Codex CLI and Claude Code rollouts
  and proposals through the existing Propose–Probe–Compose core, followed by
  independent baseline/candidate validation rollouts and the unchanged
  eligibility rules. Selection is never reported as improvement.
- Provider gateway (`harness/project/gateway.py`): credential isolation with
  per-session tokens, fixed routes and model pin, hard request cap, token and
  estimated-cost limits, conservative charging of partial responses, upstream
  401/403 stop.
- Sandboxed native sessions (`runner.run_native`): writable private copy, gateway
  socket and loopback forwarder, synthetic account files, trusted system
  executables only, cancellation, workspace watchdog.
- Optional `native` and `protected_paths` configuration; `init --native-model`,
  `doctor --config`, `refine --allow-upstream`; native run identity.
- Real-CLI fidelity probes, live Linux sandbox test and CI step, rendering tests.
- Makefile targets now backed by `scripts/`: `doctor.py`, `validate_skill.py`,
  `run_tests.py`, `build_plugin.py`, `clean.py`, `probe_host_fidelity.py`; new
  `test-host`, `test-all`, `dist`, `verify-dist`, `provenance`, `release-status`,
  `release-ready`, `stage-marketplace`, `setup-render`.
- Hosted CI run 39262223263 (`workflow_dispatch`, `e1b63de`) passed both jobs,
  including real Bubblewrap tests and the live native launch on ubuntu-24.04;
  recorded in `evidence/hosted-ci.json` (`hosted_ci` gate passed).

### Linux workspace image (this revision)

- Real CLIs inside Bubblewrap: `host_fidelity.sandbox_probe` runs Claude Code and Codex
  through `runner.run_native`, the forwarder and the gateway against the loopback
  provider; `tests/test_native_sandbox_live.py` gains those two tests plus a check that
  Codex's own command sandbox fails closed inside the outer namespace (it cannot nest
  under `--disable-userns`; verified with Codex 0.163.0). `scripts/probe_host_fidelity.py
  --sandbox` and `make docker-probe-hosts` record the same in
  `evidence/host-fidelity-sandbox.json`.

- `docker/Dockerfile` and `.dockerignore`: Ubuntu 24.04 (manifest digest pinned) with
  system Bubblewrap and `prlimit`, Claude Code `2.1.292-1` from Anthropic's signed apt
  repository (key fingerprint checked at build time), Codex CLI `0.163.0` from the
  release tarballs (SHA-256 pinned for arm64 and amd64) below `/opt/codex`, and the
  `make dist` wheel; a `dev` stage adds the pinned tools, the rendering extra and the
  root-owned stand-in CLI. Built locally for the host's architecture by
  `make docker-build`; never published.
- `harness-docker` console script (`harness/project/docker_cli.py`): runs the unchanged
  CLI inside the image with identical-path mounts (project read-only; `diff`,
  `adopt`, `rollback` and `recover` take it from `--mount`, read-write for the last
  three), a named state volume, credentials by
  variable name only for `doctor` and `refine`, `--network none` except a model-calling
  `refine`, fixed non-privileged flags (`--cap-drop ALL`, `no-new-privileges`,
  `seccomp=unconfined`, `systempaths=unconfined`), and `--show`.
- `harness doctor`: `container` detection and `sandbox.advice` mapping known Bubblewrap
  failures to the exact container flag; non-Linux hosts are pointed at `harness-docker`.
- Make targets `docker-build`, `docker-doctor`, `docker-test` (every group inside the
  image, summary in `evidence/docker-workspace.json`) and `docker-shell`; `docker/` and
  `.dockerignore` join the positive source inventory.
- Recorded on the macOS arm64 development host with Docker Desktop 29.8.2:
  `make docker-test` 223 run, 223 passed, 0 skipped (the complete suite without
  environment skips, including the Bubblewrap negative tests, the live native launch
  and both real CLIs inside Bubblewrap); `harness doctor` inside the image reports both real CLIs trusted and
  versioned from inside Bubblewrap; `harness-docker evaluate`, `inspect` and `diff` of
  the shipped example work from macOS. Not release evidence: a container is not a
  supported non-root Linux host, and no gate changed.
- CI job `linux-workspace-image` (manual dispatch, ubuntu-24.04): builds the image for
  linux/amd64, applies an AppArmor profile granting the container user namespaces,
  checks `make docker-doctor` and runs `make docker-test` (any skip fails), retaining
  `evidence/docker-workspace.json` as an artifact. `DOCKER_RUN_EXTRA` carries such
  host-specific `docker run` additions for the `make docker-*` targets. Hosted run
  39315929825 (commit `99025ea`) passed all three jobs: the amd64 image built, both
  CLIs were trusted and versioned inside Bubblewrap, and the in-image suite ran
  220/220 with no skips. The first run, 39313893204, failed while creating the
  container account because `operator` is an Ubuntu system group; the account is now
  `workspace`. Recorded in `evidence/hosted-ci.json`; no release gate changed.

### Preflight and operating guidance (this revision)

- `refine --dry-run` and `harness doctor --config` preview the approved checks
  against the sandbox contract (`check_readiness`: the limits they run under and
  every command that could not start there); `evaluate` and `refine` refuse such
  a configuration before any check, state write or model call.
- `forecast.sizing` and `native_readiness.advice` do the limit arithmetic
  (sessions versus the forecast maximum, wall time versus session timeouts and
  concurrency, requests versus `native.max_turns`) without raising any limit.
- A task file containing a credential-shaped value is refused before it can be
  stored in a run manifest.
- The native host CLI must resolve inside a directory the sandbox mounts
  (`/usr/bin`, `/bin`, `/usr/lib`, `/lib`, `/usr/lib64`, `/lib64`, or its own
  directory below `/opt`); a CLI elsewhere, such as `/usr/local`, is refused as
  `unsupported_environment` instead of failing the sandboxed version probe.
- INSTALL.md gains an "Operate a run" section (one variable per experiment,
  committed and idle project, known roots, bounded credentials, reading
  evidence, adoption order, exit codes) and names the sandbox-mounted install
  locations. Its `npm install -g` into `/usr/local` example was wrong because
  `/usr/local` is never mounted.
- Hosted CI run 39274083864 (`workflow_dispatch`, `ee516dd`) passed both jobs
  with this revision: 188 core tests, 24 runner tests inside real Bubblewrap
  and the live native launch; recorded in `evidence/hosted-ci.json`.

### Dependencies

- workbuddy-bench pin moved to `625b2233093ae4f23e76be28c1f341d41cc70373` after
  `workbuddy-bench-runtime.diff` and the agent overlays were checked against it.
  job-bench-eval, harvey-labs and opencode stay pinned because their patches no
  longer apply upstream (see dependencies/PINNED.md). New `make outdated`.

### Fixed

- Claude rollouts used `--setting-sources ""`, which loads neither CLAUDE.md nor
  project Skills (verified on Claude Code 2.1.282). The flag is no longer passed;
  the default sources load the candidate instructions, and the proposer is
  separated by its workspace layout and tool set.
- Codex trajectories dropped `file_change` items.
- `make test`/`make test-all` without `make setup` failed with an import error in the
  plugin-contract tests; `scripts/run_tests.py` now stops first with a clear
  `make setup` remediation.
- The Makefile called scripts and files that did not exist and defaulted to an
  unsupported `python3`; local plugin installs depended on the checkout path.
- `harness refine --dry-run` refused a temporary directory reached through a
  symlink, such as macOS's default `/var/folders/...` TMPDIR ("Adapter staging
  must not traverse symlinks"); the preview now uses the canonical path like every
  other temporary root.
- CI `linux-confinement` failed on its first hosted run: the ubuntu-24.04 runner's
  AppArmor restricts unprivileged user namespaces, so the Bubblewrap probe failed
  (`Failed RTM_NEWADDR: Operation not permitted`). The job now loads an AppArmor
  profile that grants user namespaces to `/usr/bin/bwrap` only; `docs/INSTALL.md`
  documents the same host setup.
- CI's live native test installed the stand-in CLI in `/usr/local/bin`, whose
  directory chain on the hosted runner fails the trusted-executable check (root-owned,
  no group/world write), so the test failed closed. It now uses a dedicated
  root-owned `/usr/lib/harness-ci` and logs the ownership of both chains.
- CI hard-coded the version in distribution paths and the artifact name; it now
  reads it from `pyproject.toml`, and runs `make check` and `make test` instead of
  a partial lint and an in-checkout test discovery.
- CI runs on `workflow_dispatch` only (no push or pull-request runs);
  `make check` rejects any other trigger. Actions stay pinned to the latest
  releases: checkout v7.0.1, setup-python v7.0.0, upload-artifact v7.0.2.
- `make github-push` pushed local `main` from any checked-out branch; it now
  refuses a branch other than `main`, like `make github-pull`.
- `make github-push` and `make github-bootstrap` accept `GITHUB_COMMIT_FILE` for
  multi-line commit messages (make 3.81 breaks on a newline in
  `GITHUB_COMMIT_MSG`); the bootstrap commit also honours `GITHUB_COMMIT_MSG`
  instead of always using "Initial commit".
- `harness init` proposed `README.md` and `tests/test_harness.py` whatever the
  project held, so a written configuration failed the next documented step
  (`refine --dry-run`: "Approved input is missing: tests/test_harness.py"), for
  example on `examples/instruction-policy`. It now proposes the top-level
  `README.md` and the regular files below `tests/` (also as `protected_paths`),
  follows no symlink, and lists every absent proposed input in `missing_paths`.
  `make check` asserts that `init` reproduces the example's inputs.
- The example's evaluate, inspect, diff, adopt, re-evaluate and rollback flow from
  its README is now a test (the example's own check runs on each staged copy), and
  a real-sandbox variant runs where Bubblewrap is available.
- CI never ran the shipped example's real-sandbox test: `offline` has no
  Bubblewrap and `linux-confinement` ran only the runner and live native tests. A
  new `linux-confinement` step runs `ShippedExampleTests` inside Bubblewrap and
  fails if the real-sandbox test is skipped.
- New `make github-workflow` starts one hosted CI run with
  `gh workflow run ci.yml --ref main`; it prints the `origin/main` commit the run
  tests and notes when local `main` differs. No other target calls it.
- Re-running `make install-claude-local` after a same-version rebuild left Claude
  Code 2.1.282's cached plugin at the previous payload; INSTALL.md and the Makefile
  now say to uninstall the plugin first.
- Four shipped evidence files named authoring temp and scratch paths; they are
  replaced by `<temporary>`, and a new `evidence_paths` check in `make check`
  rejects home, temporary and scratch paths in `evidence/`.

### Added

- Canonical `harness` product CLI with strict scope preview, diagnostic JSON,
  repeated offline candidate checks, review, explicit adoption and restoration.
- One shared plugin Skill payload for Claude Code and Codex CLI, both marketplace
  catalogs/manifests, pinned portable-schema tests and onboarding documentation.
- Exact-file project snapshots, instruction-only host surfaces, bounded Linux
  command supervision and refusal when confinement is unavailable.
- Authenticated run evidence, stable project identities, independent eligibility,
  digest-bound terminal consent, durable transaction journals and conflict-aware
  rollback/recovery.
- Wheel-safe audited resources, clean-source export/build verification, exact
  development tools, CI, examples, test evidence and a blocked-release checklist.

### Changed

- Preserve the original Propose–Probe–Compose method, with narrow adapter/surface
  validation and protocol fixes. Deterministic demo uses private temporary state.
- Use explicit/XDG data and state roots; import no `.env` file and mutate no
  environment variables during configuration import.
- Separate opt-in `harness-research` from product execution. Remove dangerous
  first-party launcher defaults; retained vendor research paths stay quarantined.
- Correct seven asset hashes that were already stale in the upload, with exact
  input-byte evidence and the one two-line vendor remediation edit documented.
- Restrict advertised runtime support to Python 3.12, the exercised baseline.

### Removed

- Legacy `arm`/`arms` result fallbacks, old setup/check wrapper scripts, decorative
  README animation generator and the duplicate `harness-demo` command/module.
- Project-local implicit run/dependency paths, automatic `.env` loading, macOS
  archive metadata, transient outputs and build/cache files from the clean export.

### Known incomplete acceptance

Native refinement is implemented but has not passed live Bubblewrap acceptance on
Linux or an authenticated provider run. The dollar limit is an estimate, not a
provider billing cap. See [RELEASE.md](docs/RELEASE.md) before publishing.
