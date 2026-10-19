# Research benchmark guides

These optional integrations are for disposable, independently isolated research
environments. Read [research setup](SETUP.md) and the
[reference execution boundary](EXPERIMENTS.md#execution-boundary) before running
them. The canonical experiment command is `harness-research`. The product's
`harness` CLI uses its separate bounded project workflow.

Choose one `--mode parallel` or `--mode sequential` and a task-level `--k`.
Keep the mode, `k`, substrate, and task selection consistent when judging and
reporting. Use `--substrate cx` for the research Codex executor; OpenCode (`oc`)
is the default. All real research execution requires explicit operator opt-in.

Paths below use `<research-dependencies>` and `<research-runs>` as defined in
[SETUP.md](SETUP.md#explicit-writable-locations); they are never inferred from
the user's current working directory.

## LAB

Upstream: [harveyai/harvey-labs](https://github.com/harveyai/harvey-labs).
The retained adapter reads tasks with source documents, groups them by practice
area, and keeps grading criteria out of improver context. Document extraction
requires Pandoc and Poppler.

Review and authorize dependency installation, then inspect the task stream:

```bash
harness-setup lab --dry-run
harness-setup lab
harness-check --bench lab
harness-research --bench lab --k 1 --mode parallel --max-tasks 1 --dry-run
```

Tasks are under
`<research-dependencies>/harvey-labs/tasks/<practice-area>/<task>/task.json`.
Setup installs the pinned checkout, its dependency environment, the derived
runners, and the recorded judge patch. Read the retained licensing notices
before downloading or using the benchmark.

After an authorized experiment, judge and report the matching namespace with:

```bash
harness-judge --bench lab --k 1 --mode parallel
harness-report --bench lab --k 1 --mode parallel
```

The judge measures rubric criteria after selection. Reports retain separate
partial-credit and all-pass measures. Failed judging remains unscored; inspect
`judge.log` and resolve the actual failure before a retry. Do not assume every
provider failure is a transient quota condition. Outputs are under
`<research-runs>/lab/`.

## JobBench

Upstream: [Job-Bench/job-bench-eval](https://github.com/Job-Bench/job-bench-eval).
Data source: [JobBench/job-bench](https://huggingface.co/datasets/JobBench/job-bench).
The retained adapter groups professional tasks by the dataset's occupation
directories.

```bash
harness-setup jb --dry-run
harness-setup jb
harness-check --bench jb
harness-research --bench jb --k 1 --mode parallel --max-tasks 1 --dry-run
```

Setup downloads the `main` dataset subset, records its downloaded revision, and
places tasks at `<research-dependencies>/job-bench-eval/dataset/main/`. Review
the source's current access and license terms before authorizing the download.
The supplied research code includes document extraction and judge patches;
rubrics stay outside the improver's supplied evidence.

The Gemini judge route uses Vertex's OpenAI-compatible endpoint and Application
Default Credentials. To select another supported judge endpoint, explicitly
export `HARNESS_JUDGE_BASE_URL`, `HARNESS_JUDGE_API_KEY`, and the appropriate
`HARNESS_JUDGE_MODEL` in the private research environment. A configured route
must be tested against the actual provider before drawing measurement conclusions.

After authorized execution:

```bash
harness-judge --bench jb --k 1 --mode parallel
harness-report --bench jb --k 1 --mode parallel
```

Results are under `<research-runs>/jb/`; unscored tasks are reported separately.
An executor with unrestricted web access can retrieve benchmark material,
including grading data. Apply and report the independently enforced
[network boundary](EXPERIMENTS.md#web-access).

## WorkBuddy-Bench

Upstream: [Tencent/workbuddy-bench](https://github.com/Tencent/workbuddy-bench).
Data source: [tencent/workbuddy-bench](https://huggingface.co/datasets/tencent/workbuddy-bench).
This integration supports office, web, and code subsets and requires Docker.

Read the retained [WorkBuddy license](../third_party/wb_runner/LICENSE) and the
[current upstream license](https://github.com/Tencent/workbuddy-bench/blob/main/LICENSE)
before downloading or using it. Derived runners and patches retain the original
custom license; the root project's Apache-2.0 declaration does not replace it.

```bash
docker info
harness-setup wb --subset office --dry-run
harness-setup wb --subset office
harness-check --bench wb --subset office
harness-research --bench wb --subset office --k 1 --mode parallel --max-tasks 1 --dry-run
```

`harness-setup wb` without `--subset` installs all three subsets. Specify the
single subset you intend to use; execution, judging, and reporting operate on
one subset at a time.

Setup applies the recorded Harbor/adapter/transport patches, copies the
research runners, creates solver and judge routes from explicitly exported
environment variables, downloads the requested subset, and builds its image.
The current setup requires a `google-vertex/gemini...` executor, a bare
`gemini...` judge ID, and `GOOGLE_CLOUD_PROJECT`. Its dry run reports missing
configuration without installing anything. Provider access is not implied by
these syntactic requirements.

The supplied fetch patch requires the dataset's `SHA256SUMS` before unpacking
a downloaded archive. Include the verified dataset revision/checksum in your
experiment record. Tasks are discovered under
`<research-dependencies>/workbuddy-bench/datasets/wb-bench-<subset>-v1.0/tasks/`.
Library grouping uses the code tasks' `metadata.role` or the office/web tasks'
`metadata.category`. The adapter reads verifier output after execution; missing
verifier results remain unscored.

After authorized execution:

```bash
harness-judge --bench wb --subset office --k 1 --mode parallel
harness-report --bench wb --subset office --k 1 --mode parallel
```

Results are under `<research-runs>/wb/<subset>/`. A fresh benchmark container
alone does not establish adequate isolation of all mounted files, credentials,
or network access. The operator must verify those boundaries. For the optional
Codex bridge, review the explicit bind/address requirements in
[SETUP.md](SETUP.md#optional-research-codex-transport).
