# Changelog

## v1.0.0

- Compare baseline and candidate agent instructions using the same task and approved
  checks. Review the evidence and exact diff before adopting a candidate, and use
  rollback to restore the previous instructions.
- Run native Claude Code and Codex refinement through Bubblewrap on non-root Linux.
  Harness enforces request, token, cost, and time limits and keeps provider
  credentials in the gateway.
- Use `harness-docker` for the Linux workspace image on macOS and other hosts
  without Bubblewrap.
- Install the shared setup, refine, and review Skills from the Claude Code and
  Codex catalogs in `devsolux/harness`. The same Skills provide the standalone
  Antigravity package, the DeepSeek workspace archive, and the VS Code and Windsurf
  workspace integrations.
- Build the wheel, source distribution, and plugin archives locally. The maintainer
  manages publication from `devsolux/harness`.

See the [release checklist](docs/RELEASE.md) for open acceptance gates and the
[verification record](docs/VERIFICATION.md) for tested hosts and versions.
