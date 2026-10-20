# syntax=docker/dockerfile:1
# Harness Linux workspace image.
#
# The unchanged Harness runtime, system Bubblewrap and prlimit, and root-owned system
# installs of Claude Code and Codex CLI on Ubuntu 24.04 (the image hosted CI
# verifies), for hosts that have no Linux sandbox of their own: macOS on arm64 or
# x86_64, and Linux hosts without bubblewrap. The container is a Linux host
# substitute, not a sandbox: Bubblewrap inside it remains the execution boundary,
# so the runtime's fail-closed checks are unchanged. Build it with
# `harness-docker build` (from the installed Harness; this file ships in the wheel) or
# `make docker-build` (from a checkout); nothing here publishes anything.
#
# Pinned inputs (move them together, see docs/INSTALL.md and CHANGELOG.md):
#   - ubuntu:24.04 by manifest-list digest (resolves to linux/amd64 or linux/arm64)
#   - Claude Code apt package version from Anthropic's signed stable repository
#   - Codex CLI release tag and the SHA-256 of each architecture's musl tarball

FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac AS runtime

ARG HARNESS_VERSION
ARG HARNESS_UID=1000
ARG HARNESS_GID=1000
ARG CLAUDE_CODE_VERSION=2.1.292-1
ARG CLAUDE_CODE_SIGNING_FINGERPRINT=31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE
ARG CODEX_VERSION=0.163.0
ARG CODEX_SHA256_ARM64=a7261e65f4a96d8f4ca65a069c6cf2dc2c33defc341e48078acefda9461fffe4
ARG CODEX_SHA256_AMD64=beb339e8ecd9ba057a6bb2dc81ad8ca474812edfbf0fc5056ca818797648dde4
ARG TARGETARCH

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Distribution-managed sandbox launchers, the system /usr/bin/python3 (3.12) that the
# in-sandbox gateway forwarder requires, and the tools the two CLI installs need.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bubblewrap util-linux python3 python3-venv ca-certificates curl gnupg \
 && rm -rf /var/lib/apt/lists/*

# Claude Code from Anthropic's signed apt repository. The package installs
# /usr/bin/claude root-owned, inside a directory the sandbox mounts. The repository
# key must match the published fingerprint before apt is allowed to trust it.
RUN install -d -m 0755 /etc/apt/keyrings \
 && curl -fsSL https://downloads.claude.ai/keys/claude-code.asc \
      -o /etc/apt/keyrings/claude-code.asc \
 && actual="$(gpg --show-keys --with-colons /etc/apt/keyrings/claude-code.asc \
      | awk -F: '/^fpr/ {print $10; exit}')" \
 && test "$actual" = "$CLAUDE_CODE_SIGNING_FINGERPRINT" \
 && echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
      > /etc/apt/sources.list.d/claude-code.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends "claude-code=${CLAUDE_CODE_VERSION}" \
 && rm -rf /var/lib/apt/lists/* \
 && test -x /usr/bin/claude

# Codex CLI: the static musl release binary for this architecture, checksum-pinned,
# root-owned below /opt, where the sandbox mounts the executable's own directory.
RUN set -eu; \
    case "$TARGETARCH" in \
      arm64) triple=aarch64-unknown-linux-musl; sha="$CODEX_SHA256_ARM64" ;; \
      amd64) triple=x86_64-unknown-linux-musl;  sha="$CODEX_SHA256_AMD64" ;; \
      *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /tmp/codex.tar.gz \
      "https://github.com/openai/codex/releases/download/rust-v${CODEX_VERSION}/codex-${triple}.tar.gz"; \
    echo "${sha}  /tmp/codex.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/codex.tar.gz -C /tmp; \
    install -d -m 0755 -o root -g root /opt/codex /opt/codex/bin; \
    install -m 0755 -o root -g root "/tmp/codex-${triple}" /opt/codex/bin/codex; \
    ln -s /opt/codex/bin/codex /usr/local/bin/codex; \
    rm -f /tmp/codex.tar.gz "/tmp/codex-${triple}"

# The Harness wheel: the one `make dist` built from the positive-inventory clean
# export, or the one `harness-docker build` rebuilt from the installed distribution
# after checking every file against its RECORD. It is installed into its own virtual
# environment on the system interpreter. The CLI itself runs
# outside Bubblewrap, so /usr/local is fine for it. curl and gnupg are not needed
# at run time and are removed.
COPY dist/harness-${HARNESS_VERSION}-py3-none-any.whl /tmp/
RUN python3 -m venv /opt/harness/venv \
 && /opt/harness/venv/bin/pip install --no-index --no-deps \
      "/tmp/harness-${HARNESS_VERSION}-py3-none-any.whl" \
 && ln -s /opt/harness/venv/bin/harness /usr/local/bin/harness \
 && rm -f /tmp/harness-*.whl \
 && apt-get purge -y curl gnupg \
 && apt-get autoremove -y --purge \
 && rm -rf /var/lib/apt/lists/*

# A non-root account (Harness refuses root). Its UID/GID default to 1000 and are set
# by both builders to the invoking user's, so bind mounts on Linux hosts are
# owned by this user. The name `workspace` is deliberate: not `harness`, because the
# sandbox gives every session a private /home/harness and the host account's home must
# stay distinct so "the host home is not visible" remains checkable; and not a name
# Ubuntu already ships (such as `operator`, a system group), so creating the group for
# an unused GID cannot collide. The state root exists in the image with private
# permissions, so a named volume mounted there inherits them on first use.
RUN if id ubuntu >/dev/null 2>&1; then userdel -r ubuntu; fi \
 && (getent group "${HARNESS_GID}" >/dev/null || groupadd -g "${HARNESS_GID}" workspace) \
 && useradd -u "${HARNESS_UID}" -g "${HARNESS_GID}" -m -s /bin/bash workspace \
 && install -d -m 0700 -o workspace -g "${HARNESS_GID}" \
      /home/workspace/.local /home/workspace/.local/state /home/workspace/.local/state/harness \
      /home/workspace/.harness-auth /home/workspace/.harness-auth/codex

ENV DISABLE_UPDATES=1 \
    DISABLE_AUTOUPDATER=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/workspace
USER workspace
CMD ["harness", "--help"]

# Development stage for `make docker-test` and `make docker-shell`: the exact pinned
# development tools and the stand-in native CLI in the root-owned location hosted CI
# uses, so the live native sandbox test can run here.
FROM runtime AS dev
USER root
COPY requirements-dev.txt /tmp/
RUN /opt/harness/venv/bin/pip install -r /tmp/requirements-dev.txt \
 && rm -f /tmp/requirements-dev.txt
COPY --chmod=0755 tests/support/fake_native_cli.py /usr/lib/harness-ci/harness-fake-native-cli
RUN chown -R root:root /usr/lib/harness-ci && chmod 0755 /usr/lib/harness-ci
USER workspace
