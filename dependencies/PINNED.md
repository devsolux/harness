# Upstream pins and patches

`harness/config.py` is the authoritative pin table. `harness-setup` fetches
these commits directly from the public remotes and refuses to overwrite a
checkout at another revision. Run `make outdated` to compare each pin with the
latest upstream commit (read-only; updating a pin is a reviewed change).

| Repository | Commit |
|---|---|
| job-bench-eval | `fa03a17f9ff662f136798a274e10011c3aa00fd0` |
| workbuddy-bench | `625b2233093ae4f23e76be28c1f341d41cc70373` |
| harvey-labs | `b58a28ae9fde5ee4b810e53b4fd0a1915325a35d` |
| opencode | `23fb5e0516c99ac04a1aa46c193efda2e1b9bb24` |

## Pin review (2026-10-19)

`make outdated` reported all four pins behind upstream. Each patch was checked
with `git apply --check`, the same gate setup uses, against the latest default
branch commit:

| Repository | Latest checked | Result |
|---|---|---|
| workbuddy-bench | `625b2233093ae4f23e76be28c1f341d41cc70373` | Patch applies; the overlay targets and the upstream module the overlay agents import are unchanged. **Pin updated.** |
| job-bench-eval | `660b33a86ed032559df0b2fdc1ad38cf7ceb83f3` | `job-bench-eval-judge.diff` no longer applies to `eval/judge.py`. Held. |
| harvey-labs | `e9b1f9f4dc25576f9a020d857e3e3a6420834dc3` | `evaluation/judge.py` no longer exists. Held. |
| opencode | `f394d9d410bc6bb7cafcebfc5e3180a9b80ebed9` | `opencode-compat.diff` conflicts in `bun.lock` and `packages/app/package.json`; `transform.ts` moved. Held. |

A held pin needs its patch ported to the new upstream code and the research
benchmark re-run before it can move. The updated WorkBuddy pin was checked
statically only; no benchmark was executed.

## Included patches

- `opencode-compat.diff`: fixes a moving Git dependency to the commit already in
  the upstream lock and adds Opus 4.8 adaptive-thinking support to the pinned
  provider adapter.
- `job-bench-eval-judge.diff`: passes reasoning effort, raises the judge output
  cap, and rejects empty completions.
- `harvey-labs-judge-vertex-anthropic.diff`: adds Claude and Gemini Vertex judges
  using ADC and improves malformed/ambiguous response handling.
- `workbuddy-bench-runtime.diff`: registers the release's executor adapters,
  preserves declared harness mounts, refreshes short-lived credentials, and
  preserves Gemini thought signatures across tool calls. It also fixes an
  undefined constant in the upstream Anthropic route support.

Patches are checked before applying and skipped if already applied. Derived
runner files are included in the source repository's
`third_party/{jb,lab,wb}_runner/` directories. The wheel packages their
manifest-listed files under `harness/_assets/third_party/`; setup resolves these
read-only assets and copies the LAB and WorkBuddy overlays into explicitly
provisioned research checkouts. Those checkouts live beneath the configured
research dependency root, not inside the installed package or invoking project.

The upstream dependency locks are used for Python installations. OpenCode uses
Bun 1.3.11 and the patched lock. Codex uses the version in `config.CODEX_VERSION`.
JobBench's Hugging Face revision is resolved once for a download and recorded in
`dataset/main/.harness-download.json`. WorkBuddy's dataset fetcher, as patched
by setup, verifies each archive against the dataset repository's `SHA256SUMS` and
refuses one it cannot verify; see
[the WorkBuddy guide](../docs/BENCHMARKS.md#workbuddy-bench). LAB task files are part of its pinned Git checkout.

These inputs support the optional research workflow. Retained reference runners
require independently verified isolation and an explicit execution opt-in;
they are not the product CLI's execution path. Historical paper runs may have
used different tasks, model deployments, and additional local tooling; see
[research experiment notes](../docs/EXPERIMENTS.md). Pinned inputs do not by
themselves prove authenticated upstream provenance or a reproducible model result.
