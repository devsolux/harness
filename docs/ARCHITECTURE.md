# Harness architecture

## Ownership

| Component | Responsibility | Authority limit |
| --- | --- | --- |
| Host and shared Skills | Collect missing user intent, present commands and evidence. | Cannot grant adoption or replace runtime checks. |
| `project/cli.py` | Parse commands, normalize errors, coordinate operations, static preflight of checks, task and sizing, collect direct terminal consent. | Does not generate/select candidates or infer test success. |
| `project/run_config.py` | Parse the explicit scope, host surface, check argv and bounded budgets. | Rejects unknown fields and unsupported modes; no migration/default widening. |
| `project/project_adapter.py` | Capture approved bytes, implement `BenchmarkAdapter`, materialize snapshots, run native rollouts through an attached runtime, collect deterministic checks. | Does not redesign the recursive method; refuses `execute` without a verified native runtime. |
| `core/` | Existing proposal, probe, composition, selection, and experimental experience semantics. | Experimental selection never writes the user's project and is never eligibility. |
| `project/runner.py` | Probe Linux isolation; supervise offline checks and native host sessions in Bubblewrap; build the verified Codex/Claude argv profiles; the in-sandbox loopback forwarder. | Holds no credential; enforces no provider quota itself. |
| `project/native.py` | Host profiles, sandboxed sessions, event normalization, workspace capture, run budget (wall clock, sessions, concurrency, cancellation), the native proposer channel and independent validation. | Mechanics only: no planning, selection, eligibility or adoption. |
| `project/gateway.py` | The only provider route: per-session tokens, credential injection per provider profile (API key or subscription sign-in), route/model allowlist, hard request cap, metered token and estimated-cost limits. | Cost is an estimate from configured prices, not a billing cap. |
| `project/codex_events.py` | Render Codex `exec --json` event streams into the bounded trajectory text and final message kept as evidence. | Pure parsing; starts nothing. |
| `project/state.py` | Own private immutable identity, evidence comparison, local authentication seals and artifact integrity. | Cached records cannot receive a new execution budget. |
| `project/promotion.py` | Load verified eligibility, compute the diff, serialize adoption, stage/write/compensate, restore recorded changes. | Requires the exact reviewed digest and unchanged approved inputs. |
| `project/docker_cli.py` | `harness-docker`: run the unchanged CLI inside the Linux workspace image with identical-path mounts, credential names only, the `harness-auth` sign-in volume, the network policy and fixed non-privileged container flags. | Executes only the container engine; never pulls, falls back or adds `--privileged`; refuses an image that does not carry the running Harness's content digest; marks the container with `HARNESS_DOCKER=1` so next steps (`next_argv`, sign-in hints) name `harness-docker`. |
| `project/docker_image.py` | The workspace image's Harness: the content digest of the wheel's `harness` package, the RECORD-checked rebuild of the installed wheel and the `docker build` that `harness-docker build` runs, and the label check. | Builds only on `harness-docker build`, from RECORD-verified installed files; refuses editable or modified installations. |

## Data flow

The approved task and strict configuration produce one byte snapshot of exact
input files and existing instructions. The adapter verifies captured bytes
against that snapshot before they can become execution input. Its identity binds
the canonical project, allowed file hashes/modes, task, host, runtime/plugin/code
identity, check commands/repetitions, recursion choice, budgets, and sandbox
policy. No cwd or source checkout is assumed by installed resources.

For offline `evaluate`, the baseline and complete desired candidate instruction
trees are each combined with the same source bytes. Each validation repetition
gets a new private workspace, a read-only source tree, a clean home, and denied
network access. The parent records process return values, interruptions, bounded
redacted output, and timings. It never uses model prose as an observed result.

## Native refinement data flow

`harness refine --allow-model-calls` runs the following, in order, inside one
private temporary work root outside the project:

1. **Preflight.** Linux sandbox probe; `native` section present; complete limits
   (nonzero cost cap and token prices in `api_key` mode; `max_sessions` and
   `max_model_calls` at least the forecast minimum); credential destination is the
   provider's own host unless `--allow-upstream` names it; the credential is
   available (the subscription sign-in file or variable, or the API-key variable);
   the host CLI
   is a root-owned system install (its directory chain has no group or world
   write) inside a directory the sandbox mounts, and reports a version inside the
   sandbox; every approved check resolves in the sandbox toolchain or the staged
   inputs; the task contains no credential-shaped value. Its
   path, version and SHA-256 enter the run identity (`native_host`).
2. **Run identity.** The sealed manifest binds project, snapshot, task, config
   (including `native` and `protected_paths`), runtime source digest and host.
3. **Gateway.** A thread in the Harness process listens on a private Unix socket
   and holds the credential (and, for a ChatGPT sign-in, the account id). The
   provider profile chosen by host and `auth_mode` fixes the upstream
   (`api.anthropic.com`, `api.openai.com` or `chatgpt.com/backend-api/codex`) and
   the header it injects. Every session receives a random token that is revoked
   (and its in-flight requests aborted and charged) when the session ends.
4. **Core.** The unchanged `run_task` executes k baseline rollouts, the INV/DOM
   proposals, probe rollouts, compositions and selection (trivial at `k=1`). The
   adapter's `execute` stages approved inputs plus the instruction tree in a fresh
   private copy and runs the host CLI there. `NativeProposer` implements the
   existing `Proposer.call` contract with the same host in a profile that loads no
   project instructions.
5. **Independent validation.** If the selected tree differs from the baseline,
   `validation_repetitions` fresh rollouts of each tree run interleaved; each
   result is copied (links refused), `protected_paths` are restored, and every
   approved check runs network-denied. Rows use the existing evidence schema, so
   `evaluate_evidence` applies unchanged: inconsistent repetitions, incomplete or
   interrupted rollouts and regressions are never eligible.
6. **Persistence.** Usage, gateway records, session ledger, core summary and
   bounded rollout results/trajectories/diffs are immutable run artifacts whose
   digests are bound into the candidate evidence. The live project is checked
   fresh and never written.

| Host | Rollout profile | Proposer profile | Verified with |
| --- | --- | --- | --- |
| Codex CLI | `codex exec --json --sandbox workspace-write --ignore-user-config --ignore-rules --ephemeral` plus a custom Responses provider pointing at the forwarder; loads root `AGENTS.md` and `.agents/skills` | Same, in a workspace whose harness lies under `context/`, so it is not loaded | codex-cli 0.163.0-alpha.10.2 |
| Claude Code | `claude -p --output-format stream-json --permission-mode dontAsk --tools Read,Edit,Write,Glob,Grep,Skill --strict-mcp-config --mcp-config '{"mcpServers":{}}'` with the default setting sources; loads the workspace-root `CLAUDE.md` and `.claude/skills` | Same without the `Skill` tool, in a workspace whose harness lies under `context/`, so it is not loaded | Claude Code 2.1.282 |

No `--setting-sources` flag is passed. The default sources add nothing beyond
the workspace: user settings come from the empty private `CLAUDE_CONFIG_DIR`,
and project/local settings files (`.claude/settings*.json`) can never be staged.
An explicit empty source list was observed to load neither CLAUDE.md nor project
Skills, so it must not be used for rollouts. `--bare` is not used: it skips
CLAUDE.md and also removes Write/Glob/Grep. The Claude rollout has no Bash tool;
acceptance commands are executed by Harness.

## Evidence and comparison

Configured check arrays are immutable data. There must be exactly the configured
number of samples for each command and each tree. Completion, signaled exits,
timeouts, output-limit failures, and inconsistent sample outcomes are checked
separately from a conventional nonzero test exit.

| Comparison | Meaning | Eligible |
| --- | --- | --- |
| `improved` | All candidate checks pass; at least one completed baseline check failure is fixed; no pass is lost. | Only if the instruction diff is nonempty and integrity/freshness gates also pass. |
| `unchanged` | The observed check outcomes are equal. | No. |
| `regressed` | A previously passing check fails for the candidate. | No. |
| `indeterminate` | Structurally valid but incomplete, interrupted, variable, or insufficient evidence. | No. |

Malformed or schema-mismatched evidence raises a typed `candidate_rejected` or
`integrity_error` instead of returning a comparison.

This is a narrow statement about approved deterministic checks. For native runs
each repetition is an independent rollout, so consistent outcomes are required
across model samples as well; it is still not a general model-quality claim. Two to five identical-outcome repetitions make
observed variability rejectable; they do not establish statistical certainty or
detect an incorrectly written acceptance test.

## State and adoption

Run IDs encode a project namespace and unique identifier. Records and referenced
artifacts are bounded and authenticated with a private per-state-root HMAC key.
There is one project schema, no automatic schema migration and no product
execution-resume path. Every evaluation creates
a distinct run. Trusted cross-project/cross-run experience import is not offered.

Promotion requires the exact current runtime source hash, validates the sealed
candidate and evidence, reloads all approved
original files, and binds an exact diff to their revision. The CLI presents that
diff and obtains the user's typed digest from the controlling terminal. Under a
project lock, promotion rechecks the digest and freshness, stages content and
backups, records a journal, applies minimal per-file changes, and records a
receipt. Failures trigger conditional compensation, preserving new user edits.

Historical inspection remains available after a same-version code change, but
new adoption requires a fresh evaluation under the current code. Restoration
uses its sealed transaction and supported runtime/schema, not the current
experimental source fingerprint.

After adoption, the authenticated transaction owns restoration authority. A
rollback or recovery uses its before/after hashes and retained backup content;
experimental traces are not needed to authorize restoration. It still refuses
tampered records/backups or changes to adopted files. The CLI binds restoration
approval to the displayed restore diff and verifies that digest under the lock.
Retain the state-root `.integrity-key`, the complete adoption directory including
its transaction, journal, backups and staged files, and the matching runtime and
schema. A transaction directory alone without its integrity key is insufficient.

Multi-file updates are journaled transactions, not a filesystem-wide atomic
rename. Independent editors do not participate in the Harness lock. Filesystem
checks detect observed changes, but POSIX does not provide an arbitrary-content
compare-and-swap rename; the narrow remaining race is documented in SECURITY.md.

## Distribution

The plugin payload contains only metadata, the three shared Skills, their local
reference, and the license. It can be copied to a host cache without a
source checkout. The Python wheel is separately installed and version checked.

`plugins/harness/plugin.json` supplies the portable identity and presentation.
`pyproject.toml` supplies the runtime version. The Claude manifest and the two
repository catalogs are checked against the portable identity and point to the
same Skills. The Claude and Codex distribution contains exactly twelve files.

`make package` also builds a standalone Antigravity ZIP with a native manifest,
and a DeepSeek workspace ZIP with `.dsh/skills` and `.dsh/references`. Both
use the canonical Skill and reference bytes. VS Code and Windsurf use workspace
pointers into the source directory. Native refinement still selects Claude Code
or Codex through the existing gateway and sandbox. See the [host contract
record](PLUGIN-HOSTS.md) for scope and provenance.

The wheel contains the product layer, the retained `harness/core` method and the
deterministic demo. Nothing is downloaded or provisioned at run time. Runtime
state uses explicit/XDG paths.

`harness/project/Dockerfile`, which ships in the wheel, builds the Linux workspace
image for the host's architecture (linux/arm64 or linux/amd64) from one Harness wheel:
Ubuntu 24.04 by digest, system Bubblewrap and `prlimit`, and root-owned,
version-pinned Claude Code and Codex CLI installs. `harness-docker build` builds it
locally from the installed wheel, rebuilt from RECORD-checked files, and
`make docker-build` from the `make dist` wheel; both label it with the wheel's content
digest, and `harness-docker` refuses an image whose label differs from the Harness it
runs. It is never published.
