.DEFAULT_GOAL := help
# Python 3.12 is the supported runtime; a plain `python3` may be another version.
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3.12)
BOOTSTRAP_PYTHON ?= python3.12
CONSTRAINTS ?= constraints.txt
export PYTHONDONTWRITEBYTECODE := 1

VERSION := $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n 1)
# Clean builds must go to a new, symlink-free directory outside the checkout
# (see scripts/build_release.py). Expanded once, so every recipe line sees one path.
ifndef DIST_BUILD
DIST_BUILD := $(realpath $(or $(TMPDIR),/tmp))/harness-build-$(VERSION)-$(shell date +%Y%m%d%H%M%S)
endif
# Local installs register this self-contained copy, so the plugin keeps loading after
# the checkout moves (Claude Code stops loading a local marketplace whose source vanished).
LOCAL_MARKETPLACE ?= $(or $(XDG_DATA_HOME),$(HOME)/.local/share)/harness/marketplace
# The public plugin repository (devsolux/harness-plugin) and its release assets are
# written beside the checkout; publishing them is the maintainer's manual step.
PUBLIC_PLUGIN_DIR ?= $(abspath ../harness-plugin)
PUBLIC_RELEASE_DIR ?= $(abspath ../harness-plugin-release)
PUBLIC_GITHUB ?= devsolux/harness-plugin

# Distribution identity: install with $(PLUGIN)@$(MARKETPLACE).
PLUGIN := harness
MARKETPLACE := devsolux-harness
GITHUB_ORG  ?= devsolux
GITHUB_REPO ?= harness
GITHUB_FULL ?= $(GITHUB_ORG)/$(GITHUB_REPO)
REPO_URL    ?= https://github.com/$(GITHUB_FULL)
# Fallback if you add origin by hand instead of gh repo create:
GIT_REMOTE_SSH ?= git@github.com:$(GITHUB_FULL).git

.PHONY: help setup doctor check lint test test-host test-all \
	build verify-build package source skill dist verify-dist release-status \
	release-ready probe-hosts stage-marketplace public-plugin public-plugin-create \
	public-plugin-push public-release release clean \
	repo-access install-claude install-codex update-claude update-codex install-claude-local install-codex-local validate-host \
	docker-build docker-doctor docker-test docker-probe-hosts docker-shell

help:
	@printf '%s\n' \
	  'Harness — development and distribution' \
	  '  setup           Explicitly create .venv (Python 3.12) and install development dependencies' \
	  '  doctor          Report installed capabilities; does not install anything' \
	  '  check / lint    Offline syntax, schemas, routes, links, metadata, scenarios, ruff, pyright' \
	  '  test            Core tests in an isolated clean source copy' \
	  '  test-host       Real Claude/Codex fidelity probes (loopback, zero cost); missing CLIs fail' \
	  '  test-all        Every test group; unavailable environment-dependent tests skip' \
	  '  probe-hosts     Record host fidelity evidence in evidence/host-fidelity.json' \
	  '  build           Refresh generated plugin fields; preserve unexpected local edits' \
	  '  verify-build    Detect plugin drift without modifying generated files' \
	  '  package         Build reproducible plugin ZIP and checksum in dist/' \
	  '  source / skill  Build source or standalone-skill ZIP and checksum' \
	  '  dist            Clean-export wheel + sdist outside the checkout, copy to dist/, SHA256SUMS' \
	  '  verify-dist     Install the dist/ wheel outside the checkout and rebuild from the sdist' \
	  '  release-status  Check release identity and list outstanding gates' \
	  '  release-ready   Fail unless every recorded release gate passed' \
	  '  release         check, test, build, verify, package, dist, verify-dist; NO publishing' \
	  '  clean           Remove .build/ and dist/ only' \
	  '' \
	  'Install from the private GitHub repository (explicit host changes):' \
	  '  repo-access     Check non-interactive git read access to the private repository' \
	  '  install-claude / install-codex   Add the marketplace and install the plugin' \
	  '  update-claude / update-codex     Refresh the marketplace and update the plugin' \
	  '  stage-marketplace  Copy a self-contained marketplace to $$(LOCAL_MARKETPLACE)' \
	  '  install-claude-local / install-codex-local  Install from the staged local marketplace' \
	  '  validate-host   Run strict Claude CLI validation; absence is an error' \
	  '  public-plugin   Write the public plugin repository to $$(PUBLIC_PLUGIN_DIR) and its' \
	  '                  release assets to $$(PUBLIC_RELEASE_DIR); validate strictly; NO publishing' \
	  '' \
	  'Release to the public plugin repository $$(PUBLIC_GITHUB) (only for a release the user asked for):' \
	  '  public-plugin-push  Commit the exported tree from the pushed source commit; push main, fast-forward only' \
	  '  public-release      Tag and release v$$(VERSION) with the verified wheel and SHA256SUMS; never replaces one' \
	  '  public-plugin-create  Create the public repository once; refuses when it exists' \
	  '' \
	  'Linux workspace image (Docker; for macOS and hosts without Bubblewrap):' \
	  '  docker-build    Build harness:$(VERSION) and harness:$(VERSION)-dev locally from the dist/ wheel' \
	  '  docker-doctor   Run harness doctor --json inside the image (sandbox probe included)' \
	  '  docker-test     Every test group inside the image, incl. the Linux-only and live native sandbox tests' \
	  '  docker-probe-hosts  Real Claude Code / Codex inside Bubblewrap through the gateway; writes evidence/host-fidelity-sandbox.json' \
	  '  docker-shell    Interactive shell in the dev image with this checkout read-only at /src' \
	  '' \
	  'Private GitHub repository maintenance (explicit, never run by other targets):' \
	  '  github-auth       gh auth login + gh auth setup-git (credential helper for installs)' \
	  '  github-bootstrap  git init, first commit, create the PRIVATE repo and push' \
	  '  github-pull       Fast-forward main from origin when it is safe' \
	  '  github-push       On main only: verify the generated plugin, commit everything and push main' \
	  '  github-workflow   Start one hosted CI run of origin/main (gh workflow run; uses Actions minutes)' \
	  '  github-verify     Show remotes and branches'

setup:
	$(BOOTSTRAP_PYTHON) -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else "Harness development requires Python 3.12: make setup BOOTSTRAP_PYTHON=python3.12")'
	$(BOOTSTRAP_PYTHON) -m venv .venv
	.venv/bin/python -m pip install -r requirements-dev.txt $(if $(wildcard $(CONSTRAINTS)),-c $(CONSTRAINTS),)

doctor:
	$(PYTHON) scripts/doctor.py

check:
	$(PYTHON) scripts/validate_skill.py

lint: check

test:
	$(PYTHON) scripts/run_tests.py --group core

test-host:
	$(PYTHON) scripts/run_tests.py --group host

test-all:
	$(PYTHON) scripts/run_tests.py --group all

probe-hosts:
	$(PYTHON) scripts/probe_host_fidelity.py --output evidence/host-fidelity.json

build:
	$(PYTHON) scripts/build_plugin.py

verify-build:
	$(PYTHON) scripts/build_plugin.py --check

package: build
	$(PYTHON) scripts/build_plugin.py --package plugin

source: build
	$(PYTHON) scripts/build_plugin.py --package source

skill: build
	$(PYTHON) scripts/build_plugin.py --package skill

release-status:
	$(PYTHON) scripts/check_release.py

release-ready:
	$(PYTHON) scripts/check_release.py --require-ready

# Wheel and sdist from a positive-inventory clean export in a new external directory.
dist: verify-build
	$(PYTHON) scripts/build_release.py --output "$(DIST_BUILD)"
	mkdir -p dist
	cp "$(DIST_BUILD)/harness/dist/harness-$(VERSION)-py3-none-any.whl" "$(DIST_BUILD)/harness/dist/harness-$(VERSION).tar.gz" dist/
	cp "$(DIST_BUILD)/harness/SHA256SUMS" SHA256SUMS
	@echo "Built dist/ from $(DIST_BUILD); SHA256SUMS updated. Nothing was published."

# Writes evidence/distribution.json for exactly the verified artifacts; with the
# reproducible sdist, an unchanged tree leaves it and SHA256SUMS unchanged.
verify-dist:
	$(PYTHON) scripts/verify_distribution.py --wheel dist/harness-$(VERSION)-py3-none-any.whl --sdist dist/harness-$(VERSION).tar.gz --rebuild-sdist --evidence evidence/distribution.json

# Ordered sub-makes prevent validation/package races even under make -j.
release:
	$(MAKE) check
	$(MAKE) test
	$(MAKE) build
	$(MAKE) verify-build
	$(MAKE) dist
	$(MAKE) verify-dist
	$(MAKE) package
	$(MAKE) source
	$(MAKE) skill
	$(MAKE) release-status

clean:
	$(PYTHON) scripts/clean.py

# Hosts clone with prompts disabled, so a missing credential fails the install.
# This check fails the same way, before any host configuration changes.
repo-access:
	@GIT_TERMINAL_PROMPT=0 git ls-remote --exit-code "$(REPO_URL)" HEAD >/dev/null 2>&1 || { \
		echo "error: cannot read $(REPO_URL) without prompting (repository missing, no access, or no stored credential)."; \
		echo "Publish it (make github-bootstrap) or ask for access, then run: gh auth login && gh auth setup-git"; \
		exit 1; }
	@echo "Repository access OK: $(REPO_URL)"

install-claude: repo-access
	claude plugin marketplace add $(REPO_URL)
	claude plugin install $(PLUGIN)@$(MARKETPLACE)

install-codex: repo-access
	codex plugin marketplace add $(GITHUB_FULL)
	codex plugin add $(PLUGIN)@$(MARKETPLACE)

update-claude: repo-access
	claude plugin marketplace update $(MARKETPLACE)
	claude plugin update $(PLUGIN)@$(MARKETPLACE)

update-codex: repo-access
	codex plugin marketplace upgrade $(MARKETPLACE)
	codex plugin add $(PLUGIN)@$(MARKETPLACE)

stage-marketplace: verify-build
	$(PYTHON) scripts/build_plugin.py --stage-marketplace "$(LOCAL_MARKETPLACE)"

# Re-run to stage a new local build. At an unchanged version Claude Code keeps its
# cached copy ("already installed"); uninstall the plugin first to refresh it.
install-claude-local: stage-marketplace
	claude plugin marketplace add "$(LOCAL_MARKETPLACE)"
	claude plugin install $(PLUGIN)@$(MARKETPLACE)

install-codex-local: stage-marketplace
	codex plugin marketplace add "$(LOCAL_MARKETPLACE)"
	codex plugin add $(PLUGIN)@$(MARKETPLACE)

validate-host: verify-build
	claude plugin validate --strict .
	claude plugin validate --strict plugins/$(PLUGIN)

# Run after make release: the release assets are the wheel that verify-dist recorded.
public-plugin: verify-build
	$(PYTHON) scripts/build_plugin.py --public-repo "$(PUBLIC_PLUGIN_DIR)"
	$(PYTHON) scripts/build_plugin.py --release-assets "$(PUBLIC_RELEASE_DIR)"
	claude plugin validate --strict "$(PUBLIC_PLUGIN_DIR)"
	claude plugin validate --strict "$(PUBLIC_PLUGIN_DIR)/plugins/$(PLUGIN)"

# The public repository changes only with a release (AGENTS.md): never on an ordinary
# commit, and make github-push never touches it. PUBLIC_COMMIT_FILE adds a commit body.
PUBLIC_MESSAGE = $(if $(PUBLIC_COMMIT_FILE),--message-file "$(PUBLIC_COMMIT_FILE)")

public-plugin-create: public-plugin
	$(PYTHON) scripts/public_plugin.py create "$(PUBLIC_PLUGIN_DIR)" --repository "$(PUBLIC_GITHUB)" $(PUBLIC_MESSAGE)

public-plugin-push: public-plugin
	$(PYTHON) scripts/public_plugin.py push "$(PUBLIC_PLUGIN_DIR)" --repository "$(PUBLIC_GITHUB)" $(PUBLIC_MESSAGE)

public-release: public-plugin
	$(PYTHON) scripts/public_plugin.py release "$(PUBLIC_PLUGIN_DIR)" --assets "$(PUBLIC_RELEASE_DIR)" --repository "$(PUBLIC_GITHUB)"

# -----------------------------------------------------------------------------
# Linux workspace image — the unchanged runtime on Ubuntu 24.04 for hosts without
# Bubblewrap (macOS arm64/x86_64, Linux without bwrap). Built locally, never pushed.
# -----------------------------------------------------------------------------

DOCKER ?= docker
DOCKER_IMAGE ?= harness:$(VERSION)
DOCKER_DEV_IMAGE ?= harness:$(VERSION)-dev
# Cross-building another architecture: DOCKER_PLATFORM=linux/amd64 (or linux/arm64).
# Running an emulated image is not supported; Bubblewrap needs the native kernel ABI.
DOCKER_PLATFORM ?=
DOCKER_UID ?= $(shell id -u)
DOCKER_GID ?= $(shell id -g)
# What an unprivileged Bubblewrap needs inside Docker (verified; see docs/INSTALL.md):
# an unmasked /proc for its private proc mount and no seccomp filter on the namespace
# syscalls. Capabilities stay dropped and new privileges are refused. Never --privileged.
DOCKER_RUN_FLAGS := --rm --init --pull never --cap-drop ALL \
	--security-opt no-new-privileges --security-opt seccomp=unconfined \
	--security-opt systempaths=unconfined --pids-limit 4096
# Host-specific additions, e.g. an AppArmor profile that grants user namespaces on an
# Ubuntu 23.10+ host: DOCKER_RUN_EXTRA='--security-opt apparmor=harness-docker'
# (the hosted CI job does this). Never --privileged.
DOCKER_RUN_EXTRA ?=
DOCKER_BUILD_ARGS := $(if $(DOCKER_PLATFORM),--platform $(DOCKER_PLATFORM),) \
	--build-arg HARNESS_VERSION=$(VERSION) \
	--build-arg HARNESS_UID=$(DOCKER_UID) --build-arg HARNESS_GID=$(DOCKER_GID)

# The image installs the wheel that dist just built, so the two cannot drift. Both
# images carry that wheel's content digest, which harness-docker checks before every
# run; installed users build the runtime image with `harness-docker build` instead.
# BuildKit (TARGETARCH) is requested explicitly: Docker Engine 20.10 to 22 lack it by default.
# verify-dist follows dist, so SHA256SUMS and evidence/distribution.json stay one pair.
docker-build: dist
	$(MAKE) verify-dist
	labels="$$($(PYTHON) -m harness.project.docker_image dist/harness-$(VERSION)-py3-none-any.whl)" && \
	DOCKER_BUILDKIT=1 $(DOCKER) build $(DOCKER_BUILD_ARGS) $$labels --target runtime -t $(DOCKER_IMAGE) -f harness/project/Dockerfile . && \
	DOCKER_BUILDKIT=1 $(DOCKER) build $(DOCKER_BUILD_ARGS) $$labels --target dev -t $(DOCKER_DEV_IMAGE) -f harness/project/Dockerfile .
	@echo "Built $(DOCKER_IMAGE) and $(DOCKER_DEV_IMAGE) locally. Nothing was published."

docker-doctor:
	$(DOCKER) run $(DOCKER_RUN_FLAGS) $(DOCKER_RUN_EXTRA) --network none $(DOCKER_IMAGE) harness doctor --json

# Every group in an isolated clean copy inside the image: the Linux-only sandbox tests,
# the shipped example in Bubblewrap, real-CLI fidelity with the image's CLIs,
# and the live native launch with the root-owned stand-in CLI. The checkout is mounted
# read-only; evidence/ is the only writable path (docker-workspace.json).
docker-test:
	$(DOCKER) run $(DOCKER_RUN_FLAGS) $(DOCKER_RUN_EXTRA) --network none \
		-e HARNESS_LIVE_SANDBOX=1 -e HARNESS_FAKE_NATIVE_CLI=/usr/lib/harness-ci/harness-fake-native-cli \
		-v "$(CURDIR):/src:ro" -v "$(CURDIR)/evidence:/src/evidence" -w /src \
		$(DOCKER_DEV_IMAGE) /opt/harness/venv/bin/python scripts/run_tests.py --group all \
		--evidence /src/evidence/docker-workspace.json

# Real-CLI fidelity inside Bubblewrap: the image's Claude Code and Codex run through
# run_native, the forwarder and the gateway against the loopback provider, and Codex's
# own command sandbox is checked to fail closed; writes evidence/host-fidelity-sandbox.json.
docker-probe-hosts:
	$(DOCKER) run $(DOCKER_RUN_FLAGS) $(DOCKER_RUN_EXTRA) --network none \
		-v "$(CURDIR):/src:ro" -v "$(CURDIR)/evidence:/src/evidence" -w /src \
		$(DOCKER_DEV_IMAGE) /opt/harness/venv/bin/python scripts/probe_host_fidelity.py --sandbox \
		--output /src/evidence/host-fidelity-sandbox.json

docker-shell:
	$(DOCKER) run $(DOCKER_RUN_FLAGS) $(DOCKER_RUN_EXTRA) -it -v "$(CURDIR):/src:ro" -w /src $(DOCKER_DEV_IMAGE) bash

# -----------------------------------------------------------------------------
# GitHub — CLI auth, local repo init, private repo creation, pull/push
# -----------------------------------------------------------------------------

.PHONY: git-check github-check github-auth git-init git-main github-initial-commit \
	github-repo-create github-remote-ssh github-verify github-pull github-push github-workflow \
	github-bootstrap

git-check:
	@command -v git >/dev/null 2>&1 || { echo "error: git is required"; exit 1; }

github-check: git-check
	@command -v gh >/dev/null 2>&1 || { echo "error: GitHub CLI (gh) is required — https://cli.github.com"; exit 1; }

# Interactive: authenticate gh and register it as git's credential helper, which
# Claude Code and Codex rely on to clone the private marketplace (once per machine).
github-auth: github-check
	gh auth login
	gh auth setup-git

git-init:
	@if test -d .git; then \
		echo "Git repository already initialized (.git exists)."; \
	else \
		git init -b main; \
		echo "Initialized empty Git repository (branch: main)."; \
	fi

# Ensure current branch is named main (no-op if already main)
git-main:
	@git rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repository (run: make git-init)"; exit 1; }
	@BRANCH=$$(git symbolic-ref --short HEAD 2>/dev/null || true); \
	if [ -z "$$BRANCH" ]; then \
		git symbolic-ref HEAD refs/heads/main && echo "Default branch set to main (no commits yet)."; \
	elif [ "$$BRANCH" != "main" ]; then \
		git branch -M main && echo "Renamed branch to main."; \
	else \
		echo "Already on branch main."; \
	fi

# First commit only when there is no history yet
github-initial-commit:
	@git rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repository (run: make git-init)"; exit 1; }
	@if git rev-parse HEAD >/dev/null 2>&1; then \
		echo "Repository already has commits; skipping initial commit."; \
	else \
		git add -A && \
		if git diff --cached --quiet; then \
			echo "Nothing staged to commit; add files or adjust .gitignore, then commit manually."; \
			exit 1; \
		fi && \
		if [ -n "$(GITHUB_COMMIT_FILE)" ]; then \
			git commit -F "$(GITHUB_COMMIT_FILE)"; \
		else \
			git commit -m "$(or $(GITHUB_COMMIT_MSG),Initial commit)"; \
		fi && \
		echo "Created initial commit."; \
	fi

# Create private repo on GitHub and set origin (skips if origin already exists)
github-repo-create: github-check
	@if git remote get-url origin >/dev/null 2>&1; then \
		echo "Remote origin already exists:"; \
		git remote -v; \
		echo "Skipping gh repo create. Run: make github-push"; \
	else \
		gh repo create $(GITHUB_FULL) --private --source=. --remote=origin --push; \
	fi

# Optional: add SSH remote by hand (only if origin is missing)
github-remote-ssh: github-check
	@if git remote get-url origin >/dev/null 2>&1; then \
		echo "Remote origin already set:"; git remote -v; exit 1; \
	fi
	git remote add origin "$(GIT_REMOTE_SSH)"
	@echo "Added origin $(GIT_REMOTE_SSH) — run: git push -u origin main"

github-verify:
	@echo "=== git remote -v ==="
	@git remote -v
	@echo ""
	@echo "=== git branch ==="
	@git branch -a

# Fetch origin/main and update the local main branch only when GitHub has a newer commit.
# - Same commit: no-op.
# - Local commits ahead of origin/main: no-op; use github-push when ready.
# - Remote commits ahead of local main: fast-forward only.
# - Diverged history or a dirty worktree during an update: stop without changing files.
github-pull: git-check
	@git rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repository"; exit 1; }
	@git remote get-url origin >/dev/null 2>&1 || { echo "error: no origin remote (run: make github-repo-create or github-remote-ssh)"; exit 1; }
	@BRANCH=$$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true); \
	if [ "$$BRANCH" != "main" ]; then \
		echo "error: github-pull expects branch main (current: $${BRANCH:-detached})"; \
		exit 1; \
	fi
	@# A lock may belong to a running git process; never delete it automatically.
	@if test -f .git/index.lock; then \
		echo "error: .git/index.lock exists; finish the other git operation, or remove the lock manually if none is running"; \
		exit 1; \
	fi
	@git fetch origin main
	@REMOTE=$$(git rev-parse --verify refs/remotes/origin/main 2>/dev/null || true); \
	LOCAL=$$(git rev-parse --verify HEAD 2>/dev/null || true); \
	if [ -z "$$REMOTE" ]; then \
		echo "No commit found on origin/main; nothing to pull."; \
	elif [ -z "$$LOCAL" ]; then \
		if [ -n "$$(git status --porcelain)" ]; then \
			echo "error: local repository has no commit and the worktree is not clean; refusing to overwrite files"; \
			exit 1; \
		fi; \
		git checkout -B main origin/main && \
		echo "Updated main to remote commit $$REMOTE."; \
	elif [ "$$LOCAL" = "$$REMOTE" ]; then \
		echo "Already up to date ($$LOCAL); no committed change on GitHub."; \
	elif git merge-base --is-ancestor "$$REMOTE" "$$LOCAL"; then \
		echo "Local main contains origin/main and has committed changes; nothing to pull."; \
	elif git merge-base --is-ancestor "$$LOCAL" "$$REMOTE"; then \
		if [ -n "$$(git status --porcelain)" ]; then \
			echo "error: origin/main has a newer commit, but the worktree is not clean; commit or stash local changes first"; \
			exit 1; \
		fi; \
		git merge --ff-only origin/main && \
		echo "Updated main: $$LOCAL -> $$REMOTE"; \
	else \
		echo "error: local main and origin/main have diverged; resolve with an explicit merge or rebase"; \
		exit 1; \
	fi

# On branch main only: stages all changes, commits with message = short local datetime (YYYYMMDD-HHMMSS) if needed, then pushes.
# Custom message: make github-push GITHUB_COMMIT_MSG='wip'
# Multi-line message (make cannot pass newlines in a variable), from a file outside
# the checkout: make github-push GITHUB_COMMIT_FILE=/path/to/message.txt
# github-bootstrap's first commit honours both; its default stays "Initial commit".
# Installs read plugins/harness from the pushed commit, so a stale build is refused.
GITHUB_COMMIT_MSG ?=
GITHUB_COMMIT_FILE ?=

github-push: github-check verify-build
	@git rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repository"; exit 1; }
	@git remote get-url origin >/dev/null 2>&1 || { echo "error: no origin remote (run: make github-repo-create or github-remote-ssh)"; exit 1; }
	@BRANCH=$$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true); \
	if [ "$$BRANCH" != "main" ]; then \
		echo "error: github-push expects branch main (current: $${BRANCH:-detached})"; \
		exit 1; \
	fi
	@# A lock may belong to a running git process; never delete it automatically.
	@if test -f .git/index.lock; then \
		echo "error: .git/index.lock exists; finish the other git operation, or remove the lock manually if none is running"; \
		exit 1; \
	fi
	@if [ -n "$(GITHUB_COMMIT_FILE)" ] && ! test -f "$(GITHUB_COMMIT_FILE)"; then \
		echo "error: GITHUB_COMMIT_FILE does not exist: $(GITHUB_COMMIT_FILE)"; \
		exit 1; \
	fi
	@STAMP=$$(date +%Y%m%d-%H%M%S); \
	git add -A; \
	if git diff --cached --quiet; then \
		echo "No changes to commit; pushing."; \
	else \
		if [ -n "$(GITHUB_COMMIT_FILE)" ]; then \
			git commit -F "$(GITHUB_COMMIT_FILE)" && echo "Committed (message file)."; \
		elif [ -n "$(GITHUB_COMMIT_MSG)" ]; then \
			git commit -m "$(GITHUB_COMMIT_MSG)" && echo "Committed (custom message)."; \
		else \
			git commit -m "$$STAMP" && echo "Committed: $$STAMP"; \
		fi; \
	fi
	git push -u origin main

# Start one hosted CI run (workflow_dispatch) of origin's main. It uses the account's
# Actions minutes: run it only on an explicit request; no other target calls it. The run
# tests the pushed commit, so push first with github-push.
github-workflow: github-check
	@git remote get-url origin >/dev/null 2>&1 || { echo "error: no origin remote (run: make github-repo-create or github-remote-ssh)"; exit 1; }
	@REMOTE=$$(git ls-remote origin refs/heads/main 2>/dev/null | cut -f1); \
	if [ -z "$$REMOTE" ]; then \
		echo "error: origin has no main branch or cannot be read (run: make github-push or make github-auth)"; \
		exit 1; \
	fi; \
	LOCAL=$$(git rev-parse --verify --quiet refs/heads/main || true); \
	if [ "$$LOCAL" != "$$REMOTE" ]; then \
		echo "note: local main ($${LOCAL:-none}) differs from origin/main; CI tests origin/main $$REMOTE"; \
	else \
		echo "CI tests origin/main $$REMOTE"; \
	fi
	gh workflow run ci.yml --ref main
	@echo "Started ci.yml on main. Follow it with: gh run list --workflow ci.yml --limit 1"

# Full flow (sequential — safe with make -j): verify → init → main → commit → gh create → verify
github-bootstrap:
	@$(MAKE) github-check
	@$(MAKE) verify-build
	@$(MAKE) git-init
	@$(MAKE) git-main
	@$(MAKE) github-initial-commit
	@$(MAKE) github-repo-create
	@$(MAKE) github-verify
