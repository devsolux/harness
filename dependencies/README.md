# Third-party research resources and data

This source directory contains the bundled resource manifest and documentation;
it is not the runtime download directory. Explicit research setup downloads tools,
upstream checkouts, and datasets under the absolute `HARNESS_DEPENDENCIES_DIR`,
or by default `$XDG_DATA_HOME/harness/research/dependencies` (falling back to
`$HOME/.local/share/harness/research/dependencies`). Pins are defined in
`harness/config.py`; setup commands and the research-only execution boundary are
documented in the [benchmark guides](../docs/BENCHMARKS.md).

| Upstream | License | Release integration |
|---|---|---|
| [Job-Bench/job-bench-eval](https://github.com/Job-Bench/job-bench-eval) | Apache 2.0 | Derived Codex shell runner, baseline harnesses, and judge patch |
| [harveyai/harvey-labs](https://github.com/harveyai/harvey-labs) | MIT | Derived LAB runners and Vertex judge patch |
| [Tencent/workbuddy-bench](https://github.com/Tencent/workbuddy-bench) | Custom Tencent license | Derived Harbor agents, harness configs, and runtime patch |
| [anomalyco/opencode](https://github.com/anomalyco/opencode) | MIT | Runtime dependency and compatibility patch |

The WorkBuddy license includes a territorial limitation concerning use within
the European Union. The derived runners, the patches, and the upstream license
notices that cover them are bundled in [`third_party/`](../third_party/README.md).

Dataset licenses are separate from software licenses. Data is downloaded from
its upstream distribution and is not redistributed in Harness. Generated
model configuration, cloud credentials, local task partitions, and run artifacts
are not release assets.

Installed wheels carry the manifest-listed resources under `harness/_assets`.
The runtime resolves them independently of the current working directory and
never writes research downloads into the installed package.

See [pins and patch purposes](PINNED.md).
