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

- Python **3.12** only. Run `make setup` (or `make setup-render` for the Office
  rendering tests) before any other target; `make` then uses `.venv/bin/python`.
- The supported runtime target is non-root Linux with Bubblewrap. On macOS, sandboxed
  commands refuse by design; never weaken a gate to make them run.
- `make doctor` reports capabilities without installing anything.
- With Docker available, `make docker-build` builds the Linux workspace image (Ubuntu
  24.04, Bubblewrap, root-owned host CLIs, the `dist/` wheel) locally and
  `make docker-test` runs every test group inside it, including the Linux-only
  sandbox tests; `harness-docker` runs product commands there. The container is a Linux
  host substitute, never a sandbox or release evidence; it is never pushed, and never
  started with `--privileged`. Move the pins in `docker/Dockerfile`, `docs/INSTALL.md`
  and `CHANGELOG.md` together.

## Everyday commands

| Command | Use |
| --- | --- |
| `make check` | Syntax, JSON, plugin schema/payload, Skills, documented routes, links, release identity, pin references, provenance, scenarios, evidence paths, ruff, pyright. Must pass. |
| `make test` | Core tests in an isolated clean source copy. |
| `make test-all` | Every group (real-CLI fidelity and rendering run when available). |
| `make test-host` / `make probe-hosts` | Zero-cost real Claude Code / Codex fidelity (loopback provider). |
| `make docker-build` / `make docker-doctor` | Build the Linux workspace image locally from the `dist/` wheel; run the doctor inside it. |
| `make docker-test` / `make docker-shell` | Every test group inside the image (writes `evidence/docker-workspace.json`); an interactive shell there. |
| `make build` / `make verify-build` | Refresh / verify generated plugin fields. |
| `make dist` / `make verify-dist` | Clean wheel + sdist outside the checkout; installed-wheel verification. |
| `make outdated` | Compare upstream research pins with the latest commits (read-only). |
| `make release-status` | Outstanding release gates. Never edit gates to make this pass. |
| `make github-pull` / `make github-push` | Fast-forward `main` / commit everything and push `main`; push only when the user asks. |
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
- Keep the retained research core (`harness/core`, `harness/benchmarks`,
  `harness/substrate`) and `third_party/` assets; change `third_party/` only with
  matching `dependencies/ASSETS.json` hashes and provenance notes.

## Generated and coupled files

- `plugins/harness/LICENSE`, `plugins/harness/NOTICE` and both manifest `version`
  fields are generated: edit the root `LICENSE`/`NOTICE` or `pyproject.toml`, then
  run `make build`. The plugin payload is exactly eight files.
- Versions must agree everywhere (runtime, `pyproject.toml`, both plugin manifests,
  `release-status.json`); `make check` enforces it.
- Keep `README.md`, `README.DE.md` and `README.TR.md` factually identical; update
  all three in the same change.

## Upstream pins and `make outdated`

`make outdated` only reports. If you move any pin, the change is not done until
**every reference in the project** is updated and verified:

1. Prove the pin is usable: at the new commit, `git apply --check` for its patch in
   `third_party/patches/` (the same gate as `harness-setup`), and confirm the
   overlay targets and upstream modules used by `third_party/*_runner` still exist.
   If a patch does not apply, keep the pin and record why; porting a patch is a
   separate, reviewed change.
2. Update the pin in `harness/config.py` (`DEPENDENCY_PINS`, authoritative),
   the table and the dated review section in `dependencies/PINNED.md`, the
   `Pinned:` line in `NOTICE`, and `CHANGELOG.md`.
3. Run `make build` so `plugins/harness/NOTICE` matches the root `NOTICE`.
4. Search for the old commit (`grep -rn <old-sha> .`): nothing may remain except
   dated history in `CHANGELOG.md` and the review table in `PINNED.md`.
5. `make outdated` must show `Up to Date` for the moved pin; `make check` (which
   cross-checks every pin reference) and `make test-all` must pass.
6. Rebuild and verify: `make dist verify-dist`, then refresh `evidence/` and
   `SHA256SUMS`. A pin move changes `harness/config.py`, so the wheel changes too.

The same "update every reference" rule applies to versions, CLI flags, Makefile
targets and file paths: change code, tests, docs (all three READMEs), Skills,
NOTICE and evidence together.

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
