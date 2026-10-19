# Research experiments and evidence

This guide covers the optional benchmark workflow through `harness-research`,
`harness-judge`, and `harness-report`. The product's local-project workflow is
covered by [INSTALL.md](INSTALL.md). Research evidence is not product adoption
authorization.

## Execution boundary

> **Research only:** some vendored benchmark executors retain approval and
> sandbox bypass flags. They must run in a disposable environment with
> independently enforced filesystem, process, secret, and network boundaries.
> A working directory, a copied harness tree, or an environment opt-in is not
> that boundary. The product CLI never uses these launchers as a fallback.

The canonical research entry point refuses a real experiment unless
`HARNESS_ALLOW_REFERENCE_EXECUTION` is exactly `1`. This check happens after
argument parsing and before task-adapter construction, preflight, or model
execution. Help and `--dry-run` remain available without opt-in:

```bash
harness-research --help
harness-research --bench lab --mode parallel --k 1 --max-tasks 1 --dry-run
```

The dry run needs installed task data to enumerate its actual stream. It does
not create a proposer, execute a rollout, run the judge, or write experiment
state. Review its tasks and namespaces before authorizing execution.

After the operator has verified confinement, provider access, task scope, and
budget, the explicit opt-in can be limited to that one command:

```bash
HARNESS_ALLOW_REFERENCE_EXECUTION=1 harness-research --bench lab --mode parallel --k 1 --max-tasks 1
```

Do not set the opt-in automatically from a Skill, plugin hook, or model-generated
workaround. It deliberately enables reference behavior; it does not grant any
permission to modify a live user project or bypass product release gates.
Direct Python calls and vendored entry points are reference implementation APIs,
not an alternative product execution path.

## Method and budget interpretation

For each requested mode, the retained method uses `R=4k` rollout sessions and
`P=3k` improvement stages per task, before accounting for retries, nontrivial
selection, and reflection. A native CLI session can itself make several model
requests. These counts are not a provider-call quota or a hard currency limit.

Use one mode per comparison unless running both is an explicit experiment
choice. Keep the approved task stream, solver/improver/judge models, provider,
network policy, and validation configuration fixed. Start with a narrowly
scoped task selection and inspect costs while operating the research run.
This research path does not provide the product's enforceable budget contract.

The selector chooses from composed finals. At `k=1`, selecting the sole final
is trivial and does not demonstrate improvement against the original baseline.
Use separately measured baseline results and report uncertainty, regressions,
missing evaluations, and failed provider calls explicitly.

## Judge and report

After an authorized experiment, use matching benchmark, substrate, `k`, mode,
and seed arguments:

```bash
harness-judge --bench lab --k 1 --mode parallel
harness-report --bench lab --k 1 --mode parallel
```

Judging can call a model and incur charges. Review its intended namespace and
configuration separately before invoking it. `harness-judge --bases` scores the
namespace's baseline executions and writes `base_judged.json` beside
`judged.json`. The regular report describes the refined harness. Do not treat
an unscored or incomplete evaluation as a passing result or silently assign it
a zero score.

A research library records experimental selection/reflection within its run
scope. That is not an approved cross-project knowledge store and never grants
permission to install candidate instructions into a live repository.

## Shell workflow helpers

The source helpers `scripts/run_lab.sh`, `scripts/run_jobbench.sh`, and
`scripts/run_workbuddy.sh` call `harness-research`, then judge and report only
after successful execution. They stop on failure. Help and dry-run arguments
are passed straight to the research CLI and never fall through to preflight
or judging.

Use the reviewed active runtime on `PATH`. Helpers do not inject a repository
virtual environment or enable reference execution themselves. Configuration
variables are `SUBSTRATE`, `K`, `MODE`, and WorkBuddy's `SUBSET`:

```bash
bash scripts/run_lab.sh --only-domains antitrust-competition --max-tasks 1 --dry-run
SUBSTRATE=cx K=3 MODE=sequential bash scripts/run_jobbench.sh --max-tasks 1 --dry-run
SUBSET=web bash scripts/run_workbuddy.sh --max-tasks 1 --dry-run
```

Running a helper without dry-run requires the same operator opt-in and includes
model-backed judging. Its authorization and cost scope must include those
later stages.

## Reproducibility and resume

The default research run root is
`$XDG_STATE_HOME/harness/research/runs`, with `$HOME/.local/state` as the
fallback for `XDG_STATE_HOME`. `HARNESS_RUNS_DIR` can select another absolute
root. Benchmark outputs are beneath its `lab/`, `jb/`, and `wb/<subset>/`
subdirectories; they include summaries, trajectories, candidate trees,
experimental reflections, and grading results.

Repeat the same authorized command to resume. The research CLI checks its
recorded model/task identity, while the core validates reusable evidence.
Use a distinct run root when changing models, tasks, provider routes, permission
or network policy, or evaluation settings. The research cache identity is not
the product's complete project-freshness and authorization contract.

JobBench records its downloaded dataset revision at
`<research-dependencies>/job-bench-eval/dataset/main/.harness-download.json`.
Report that revision, dependency pins, tool versions, and the actual
confinement configuration with results. Preserve the exact baseline and
candidate evidence used for a comparison.

### Task partitions

From the source checkout, create a deterministic domain-stratified partition:

```bash
python scripts/split_tasks.py --bench lab --seed 42 --output splits/lab.json
harness-research --bench lab --split-file splits/lab.json --split test --mode parallel --dry-run
```

The partitioner defaults to a train fraction of `0.5` and refuses to overwrite
an existing partition. The partition file is experiment input; retain it with
the results and include it when identifying the task stream.

## Web access

The supplied benchmark launchers do not collectively enforce restricted
executor egress. An executor with network access may retrieve public benchmark
repositories, task data, or grading criteria. Task isolation inside the
method's context does not prevent retrieval from a public source.

Provision dependencies and datasets separately from runtime execution. Enforce
the approved runtime egress policy outside the reference processes and record
it with the experiment. Consider benchmark data hosts, repositories, package
registries, and arbitrary destinations, not only the configured model API.
Network and DNS restrictions must cover the actual host/container route.

The shared first-party Codex builder now requests native sandboxing and denies
approval escalation. Vendored LAB, JobBench, and WorkBuddy launchers can build
independent command lines and retain bypasses. The first-party Claude improver
uses a restricted file-tool set in bare mode, which does not itself supply
OS-level confinement. Neither change is evidence of secure native execution
on an untested host. Required real-host and negative isolation tests remain
release gates.
