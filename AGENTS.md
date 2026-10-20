# AGENTS.md — working on the Harness repository

Instructions for coding agents (Codex, Claude Code and others) and humans changing
this repository. Product behaviour is described in [README.md](README.md),
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/SECURITY.md](docs/SECURITY.md);
release gates live in [release-status.json](release-status.json). When these
instructions and a document disagree, fix the document in the same change.

## Branch policy

- Work only on `main`. Do not create, switch to or push other branches.
- Never rewrite history: no force-push, no hard reset, no rebase of published
  commits and no forced checkout over local work.
- Update from `origin` with `make github-pull` (fast-forward only).

## Commit, push and release

- **No automatic releases.** A release is the maintainer's decision for one version,
  stated in the current conversation; nothing releases on a commit, a push or a CI run.
  Agents never upload packages (PyPI, `twine`, `uv publish`), never submit to the
  Claude or OpenAI plugin directories, never upload `dist/` artifacts other than
  through `make public-release`, and never edit the gates or `release_ready` in
  `release-status.json`.
- `make dist`, `make package` / `source` / `skill` and `make release` only build
  and verify locally and publish nothing. Run them for verification; their output
  is not a release.
- **Public plugin repository.** The source repository stays private. Users get the
  plugin from the public repository `devsolux/harness-plugin` (checkout in
  `PUBLIC_PLUGIN_DIR`, default `../harness-plugin`): the Claude directory follows its
  `main`, and its releases carry the wheel. It changes **only with a release or a
  documentation update the user asked for, never with an ordinary commit**;
  `make github-push` never touches it. Every release must
  update it, in this order, and only for a release the user asked for in the current
  conversation (one approval covers one release):
  1. For a new version, raise it in `pyproject.toml` and run `make build`: a version
     whose tag `v<version>` exists is never changed. After a release, a change to the
     plugin or to a wheel input (the `harness` package, `README.md`, `pyproject.toml`)
     belongs to the next version: at the released version the local wheel would no
     longer match the published one. The one exception is documentation: the
     plugin's `README.md`, `README.DE.md` and `README.TR.md` and the public root
     README may go out under the released version (below). Run `make release`, then commit
     and push this repository with `make github-push`.
  2. `make public-plugin-push` exports the tree from that clean, pushed commit,
     commits it as "Harness plugin <version>" naming the source commit, and pushes
     `main` fast-forward only. Under a released version it refuses any changed file
     except those READMEs; a README-only change is committed as "Harness plugin
     <version>: documentation (v<version> unchanged)", and the tag and release stay
     where they are. Such a documentation update needs no release, only the user's
     request for it in the current conversation (one approval covers one push), after
     the source is pushed with `make github-push`.
  3. `make public-release` creates tag and GitHub Release `v<version>` at the pushed
     public commit with exactly the verified wheel and its `SHA256SUMS`, then downloads
     both and compares them. It refuses an existing tag; a release is never replaced,
     moved or deleted.
  `make public-plugin` only writes and validates the tree and the release assets
  locally. `make public-plugin-create` creates the repository once (public, issues
  on, wiki off, commits under the account's GitHub noreply address) and refuses when
  it exists; never create another. Updating the directory listings stays the maintainer's step
  (docs/RELEASE.md).
- The only outward-facing actions an agent may take are `make github-push` when the
  user asks for it in the current conversation (one approval covers one push),
  `make public-plugin-push` and `make public-release` for a release the user asked
  for, and `make public-plugin-push` alone for a documentation update the user asked
  for.
- Do not run `git commit`, `git push`, `git tag`, `gh release` or `gh repo create`
  directly; the make targets carry the guards.
  `make github-push` runs `verify-build`, refuses a branch other than `main` and a
  stale generated plugin, stages **everything** (`git add -A`), commits and pushes
  `origin main`.
- Before pushing, meet the definition of done below and review `git status` and
  `git diff`: every non-ignored file is committed, so no credential, `.env`, local
  path or scratch file may be present. Give a descriptive message: a single line
  with `make github-push GITHUB_COMMIT_MSG='Fix dry-run temp path on macOS'`, or a
  multi-line message (make cannot pass newlines in a variable) from a file outside
  the checkout with `make github-push GITHUB_COMMIT_FILE=/path/to/message.txt`. The
  default message is a timestamp; `make github-bootstrap` honours the same
  variables for its first commit (default "Initial commit").
- Run `make release` before every `make github-push` and push only if it passes:
  `make github-push` rebuilds none of the artifacts, so without it the plugin,
  skills and source zips in `dist/` lag behind the pushed commit. With the
  reproducible sdist an unchanged tree leaves `SHA256SUMS` and
  `evidence/distribution.json` unchanged; when they change, they belong in the same
  commit.
- CI (`.github/workflows/ci.yml`) runs on `workflow_dispatch` only, never on push
  or pull requests (`make check` enforces it). Start a run with
  `make github-workflow` (`gh workflow run ci.yml --ref main`) only when the user
  asks: it uses the account's Actions minutes and tests the pushed `origin/main`,
  so push first. Keep every action pinned to a full commit SHA of its
  latest release, with the version in a trailing comment.
- If the checkout is not a git repository or has no `origin`, stop and ask.
  `make github-bootstrap` creates a GitHub repository and runs only on the user's
  explicit request.

## Environment

- Python **3.12** only. Run `make setup` before any other target; `make` then uses
  `.venv/bin/python`.
- The supported runtime target is non-root Linux with Bubblewrap. On macOS, sandboxed
  commands refuse by design; never weaken a gate to make them run.
- `make doctor` reports capabilities without installing anything.
- With Docker available, `make docker-build` builds the Linux workspace image (Ubuntu
  24.04, Bubblewrap, root-owned host CLIs, the `dist/` wheel) locally and
  `make docker-test` runs every test group inside it, including the Linux-only
  sandbox tests; `harness-docker` runs product commands there, and
  `harness-docker build` builds the same runtime image from an installed wheel. Both
  label it with the wheel's content digest, which `harness-docker` checks before every
  run. The container is a Linux host substitute, never a sandbox or release evidence;
  it is never pushed, and never started with `--privileged`. Move the pins in
  `harness/project/Dockerfile`, `docs/INSTALL.md` and `CHANGELOG.md` together.
- Keep the installed tool current: after a build changes the wheel, reinstall it with
  `uv tool install --reinstall --python 3.12 dist/harness-1.0.0-py3-none-any.whl`, so
  `harness` and `harness-docker` in `~/.local/bin` match `dist/`. A change to the
  `harness` package also changes the content digest, so rebuild the image as well
  (`make docker-build` or `harness-docker build`); `harness-docker` refuses an image
  with another digest. A docs-only change touches just the wheel's metadata.

## Everyday commands

| Command | Use |
| --- | --- |
| `make check` | Syntax, JSON, plugin schema/payload, Skills, documented routes, links, release identity, scenarios, evidence paths, shell, workflow, ruff, pyright. Must pass. |
| `make test` | Core tests in an isolated clean source copy. |
| `make test-all` | Every group (real-CLI fidelity runs when a host CLI is installed). |
| `make test-host` / `make probe-hosts` | Zero-cost real Claude Code / Codex fidelity (loopback provider). |
| `make docker-build` / `make docker-doctor` | Build the Linux workspace image locally from the `dist/` wheel; run the doctor inside it. |
| `make docker-test` / `make docker-shell` | Every test group inside the image (writes `evidence/docker-workspace.json`); an interactive shell there. |
| `make build` / `make verify-build` | Refresh / verify generated plugin fields. |
| `make dist` / `make verify-dist` | Clean wheel + sdist outside the checkout; installed-wheel verification. |
| `make release-status` | Outstanding release gates. Never edit gates to make this pass. |
| `make github-pull` / `make github-push` | Fast-forward `main` / commit everything and push `main`; push only when the user asks. |
| `make public-plugin` | Write the public plugin repository and its release assets outside the checkout and validate them; publishes nothing. |
| `make public-plugin-push` / `make public-release` | Release only: push the exported tree to `devsolux/harness-plugin`, then tag and release `v<version>` with the verified wheel. |
| `make github-workflow` | Start one hosted CI run of `origin/main`; only when the user asks (uses Actions minutes). |

## Safety rules (non-negotiable)

- Fail closed. A missing sandbox, credential, budget, trusted host binary or
  evidence is an error, never a fallback to unconfined execution.
- Never add `--dangerously-bypass-approvals-and-sandbox`,
  `--dangerously-bypass-hook-trust`, `--dangerously-skip-permissions`,
  `bypassPermissions`, `--share-net` or `--bare` to product code.
- Do not reintroduce `--setting-sources` for Claude. The default sources load the
  candidate `CLAUDE.md` and Skills; an empty list loads neither (verified on Claude
  Code 2.1.282). Re-verify with `make test-host` after any Claude argv change.
- Credentials exist only in the gateway process. Never write, log, print or pass a
  real key to the sandbox, argv, evidence or chat. Test keys must be obvious
  placeholders.
- Model execution requires a reviewed `native` section, enforced limits and the
  explicit `--allow-model-calls` flag. Never trigger billable runs without the
  user's authorization.
- Never write the live project except through `harness adopt` with the user's typed
  digest. Selection is not eligibility; report "No demonstrated improvement" when
  checks do not show one.
- Do not weaken, skip or delete tests to get green. A changed contract needs a
  test that states the new contract and the evidence for it.
- Keep `harness/core` (the retained Propose-Probe-Compose method) intact; the
  product layer attaches to it through adapters. Do not add vendored upstream code
  without a provenance review.

## Generated and coupled files

- `plugins/harness/LICENSE` and both manifest `version` fields are generated: edit
  the root `LICENSE` or `pyproject.toml`, then run `make build`. The plugin payload
  is exactly twelve files; its `README.md` is the Claude directory listing and must name
  everything the plugin runs, sends and fetches. Keep the plugin's `README.md`,
  `README.DE.md` and `README.TR.md` factually identical (`tests/test_public_plugin.py`
  compares their headings, code, tables, lists and URLs), and the root `plugin.json` carries the
  desktop-only OpenAI listing (`requires_local_executor`, the `interface` fields within
  the directory's limits, the two `assets/` icons), which `make check` enforces. `plugins/public-repository-README.md`
  becomes the public repository's root README. The project ships no `NOTICE` file.
- Versions must agree everywhere (runtime, `pyproject.toml`, both plugin manifests,
  `release-status.json`); `make check` enforces it.
- Keep `README.md`, `README.DE.md` and `README.TR.md` factually identical; update
  all three in the same change.

## Update every reference

When changing a version, CLI flag, Makefile target, configuration key or file path,
the change is not done until **every reference in the project** is updated and
verified: code, tests, docs (all three READMEs), Skills, evidence and
`CHANGELOG.md` together. `grep -rn` for the old name; nothing may remain except
dated history in `CHANGELOG.md`. Then `make check`, `make test-all`,
`make dist verify-dist`, which rewrite `SHA256SUMS` and `evidence/distribution.json`
together (both builds are reproducible, so an unchanged tree leaves them unchanged and
`make check` refuses the two disagreeing), and refresh the other `evidence/` files when
the wheel changes.

## Evidence and documentation

- Record only what was actually run, with exact commands and counts. Skipped is
  not passed; a mocked test is not live acceptance; a dry run is not execution.
- Shipped evidence must not contain secrets, home directories or temp paths.
- Keep `release_ready` false until every mandatory gate has real evidence. Never
  claim production readiness from offline tests, manifests or demos.

## Definition of done

Before reporting a change complete: `make check` and `make test-all` pass (state
any skips and why), `make verify-build` shows no drift, affected docs and
evidence are updated, and the final report lists what was not verified.
