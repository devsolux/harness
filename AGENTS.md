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

- **No automatic releases.** Agents never release: no tags, no GitHub releases
  (`gh release`), no package uploads (PyPI, `twine`, `uv publish`), no marketplace
  submissions, no upload of `dist/` artifacts and no edits to the gates or
  `release_ready` in `release-status.json`. A release is a manual maintainer
  decision.
- `make dist`, `make package` / `source` / `skill` and `make release` only build
  and verify locally and publish nothing. Run them for verification; their output
  is not a release.
- The source repository stays private; the plugin is published from the separate
  public repository `devsolux/harness-plugin`, whose `v1.0.0` release carries the
  wheel. `make public-plugin` (after `make release`) only writes that repository's
  tree to `PUBLIC_PLUGIN_DIR` and its release assets to `PUBLIC_RELEASE_DIR`,
  outside the checkout, and validates them. Agents never create, push or release
  that repository and never submit to the Claude or OpenAI plugin directories; the
  maintainer does each step by hand (docs/RELEASE.md).
- The only outward-facing action an agent may take is to commit and push `main`
  with `make github-push`, and only when the user asks for it in the current
  conversation. One approval covers one push.
- Do not run `git commit`, `git push`, `git tag` or `gh repo create` directly.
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
  is exactly ten files; its `README.md` is the Claude directory listing and must name
  everything the plugin runs, sends and fetches, and the root `plugin.json` carries the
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
