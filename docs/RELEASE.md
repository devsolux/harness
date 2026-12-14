# Harness v1.0.0 release checklist

`devsolux/harness` is the source repository, GitHub marketplace, and publication
target for the `v1.0.0` runtime. See [release-status.json](../release-status.json)
for the open production readiness gates.

## Implementation and acceptance status

| Plan stage | Implemented or verified locally | Outstanding requirement |
| --- | --- | --- |
| M0: baseline | Original tests; the Apache-2.0 license in LICENSE and the provenance gap in the `source_rights` gate (the input archive digest was not retained). | Original upstream commit and first-party copyright provenance for `harness/core`. |
| M1: plugins | One shared Skill payload, both catalogs/manifests, schema tests, real Skill loading observed on Claude Code 2.1.282 (installed and `--plugin-dir`) and Codex 0.163.0-alpha.10.2 (installed, and after source removal); staged local marketplace. | Public Git-marketplace acceptance; Claude local installs need the staged marketplace to remain. |
| M2: distribution | Canonical CLI, zero required dependencies, clean export, installed-wheel verification. | Publication (hosted CI passed in runs 39262223263, 39274083864, 39287361487, 39315929825, 39336264264, 39436695122 and 39450442130). |
| M3: Codex | Native rollouts and proposals through the core, gateway transport, normalized events, independent validation; real-CLI fidelity verified with a loopback provider outside Bubblewrap and, in the workspace image, inside it, in both authentication modes (API key and the ChatGPT sign-in profile); Codex's inner sandbox verified to fail closed inside the outer namespace. | Live non-root Linux run inside Bubblewrap with an authenticated provider (API key or ChatGPT sign-in). |
| M4: Claude | Separate rollout and proposer profiles (default setting sources; no Skill tool for the proposer); tool/MCP profile assertion; real-CLI fidelity verified with a loopback provider outside Bubblewrap and, in the workspace image, inside it, in both authentication modes (API key and the Claude.ai subscription token profile). | Live non-root Linux run inside Bubblewrap with an authenticated provider (API key or Claude.ai sign-in). |
| M5: state/adoption | Native identity (`native-gateway-v1`, host digest), native evidence through the unchanged eligibility rules, protected inputs, digest-bound adoption and restoration. | Execution resume stays unsupported by design. |
| M6: release | Makefile and scripts for check/test/build/package/dist/verify, local live-native tests, documentation. | Live Linux acceptance on a supported host, provenance review, protected tag, publication. |

## Work required before a production release

1. **Live Linux acceptance.** Use a non-root Linux host with a passing sandbox
   probe. Run `make setup`, then use `.venv/bin/python -m unittest discover -s tests`
   with `-p test_project_runner.py -v` for the runner tests and with
   `-p test_project_cli.py -k ShippedExampleTests -v` for the example. For
   `-p test_native_sandbox_live.py -v`, set `HARNESS_LIVE_SANDBOX=1` and
   `HARNESS_FAKE_NATIVE_CLI` to the root-owned installation path of
   `tests/support/fake_native_cli.py` under `/usr/lib`. Record the results and any
   skips. A skipped confinement test leaves the acceptance gate open. See
   [INSTALL.md](INSTALL.md#set-up-native-refinement) for the sandbox prerequisites
   and [hosted-ci.json](../evidence/hosted-ci.json) for the earlier hosted runs.
2. **Authenticated native acceptance, per host.** With an explicitly authorized,
   small budget and the provider's real prices, run one controlled `refine` per
   host on a fixture whose baseline fails a check. Record: the native CLI version
   and digest, provider usage within limits, both trees' validation rows, the
   eligibility decision, an unchanged live project before adoption, and adoption
   plus rollback preserving unrelated files. Codex's inner sandbox is already known
   to fail closed inside the outer namespace (SECURITY.md); confirm the rollout still
   completes its edits with the real provider.
3. **Provenance and publication.** Run the local [publication checklist](#publication-checklist)
   on the release commit, complete the source-rights review, tag and publish the
   approved artifacts, and verify marketplace installs on clean hosts.

No environment variable enables native execution: it requires the `native`
section, its limits, a credential (a stored subscription sign-in or the API-key
variable) and `--allow-model-calls`, and it
still refuses without a working sandbox.

## Supported and unverified environments

| Environment | Current scope |
| --- | --- |
| Linux, Python 3.12, non-root, working Bubblewrap/prlimit namespaces | Required target for `evaluate` and native `refine`. Hosted CI (ubuntu-24.04, x86_64) passed the Bubblewrap tests and the live native launch with a stand-in CLI; Ubuntu 23.10+ needs the `bwrap` AppArmor profile from INSTALL.md. Acceptance on a supported host outside CI is pending. |
| macOS (development) | Offline runtime, tests, and real-CLI fidelity probes outside Bubblewrap; `evaluate`/`refine` refuse natively (no sandbox). Through the Linux workspace image (`harness-docker build` or `make docker-build`, then `harness-docker`) the unchanged runtime runs with Bubblewrap on Ubuntu 24.04 inside Docker Desktop; verified on the arm64 development host (VERIFICATION.md). A container is not a supported release host and closes no gate. |
| CPU architecture | Pure-Python `py3-none-any` wheel without architecture checks. Verified on Linux x86_64 (hosted CI) and macOS arm64 (offline). Linux arm64 and other architectures are unverified on bare hosts and also depend on Bubblewrap and host-CLI builds. The Linux workspace image builds for linux/arm64 and linux/amd64; the arm64 image was verified through Docker Desktop on the development host, and the amd64 image was built and passed its complete in-image suite (220/220, no skips) in hosted run 39315929825 on ubuntu-24.04. Neither is a supported bare host. |
| Claude Code 2.1.282, Codex CLI 0.163.0-alpha.10.2 | Argv, instruction/Skill loading and gateway transport verified with a loopback provider. Other versions need re-verification (`make test-host`). |
| Python 3.13+, Windows, desktop/cloud/mobile surfaces | No support claim. |

The earlier Linux evidence is retained: root execution was refused as designed,
and an unprivileged attempt was blocked by the host's private `/proc` mount
restriction (`evidence/sandbox-validation.json`). That restriction was not
bypassed. Hosted CI has since passed the confinement tests on ubuntu-24.04
(`evidence/hosted-ci.json`); live confinement acceptance stays open until a
supported non-root host outside CI passes them.

## Reproduce the local build

From a reviewed source checkout and pinned development environment:

```bash
make setup
make check
make test test-host
make build verify-build
make dist verify-dist
make package source skill
make release-status
```

The builder accepts a new external destination, uses a positive source
inventory, excludes transient data, builds with the
declared exact tooling, rewrites the sdist into its reproducible form, and writes
`SHA256SUMS`. The wheel builder clamps member times to `SOURCE_DATE_EPOCH`; the
sdist is rewritten with sorted members, that time on every member, owner 0 without
user or group names, modes 0644/0755 (the executable bit kept), and a gzip header
without name or time, so the same sources give byte-identical artifacts and an
unchanged `SHA256SUMS`. The verifier uses a fresh venv
without network dependency installation, changes to an unrelated directory with
a synthetic hostile `.env`, runs both deterministic
demo modes, checks truthful doctor failure, rebuilds a wheel from the sdist, checks
that the sdist is in its reproducible form, and writes `evidence/distribution.json`
with the SHA-256 of exactly the artifacts it verified. That record is excluded from
the sdist, which cannot contain its own checksum, and `make check` requires it to
match `SHA256SUMS`. `make release` runs `verify-dist` before `source`, so the source
archive holds the record of the build it accompanies, and a second `make release` of
an unchanged tree leaves every artifact, `SHA256SUMS` and the record byte-identical.
Development pins identify the exact tested tools; they are not a hash-locked
supply-chain attestation.

## Publication checklist

Run `make setup`, `make test-all`, `make validate-host` and `make release` on
the release candidate. Confirm Linux acceptance, review redistribution rights
and record the supported CLI and authentication versions. Agents run local checks
and push source changes only on request through `make github-push`. The maintainer
owns repository visibility, release tags and asset uploads, and directory
submissions. See [AGENTS.md](../AGENTS.md).

## Marketplace publication

`devsolux/harness` holds the source, both marketplace catalogs and the
`plugins/harness` payload. Use it for GitHub Releases and plugin directory submissions.

1. **Prepare v1.0.0.** Confirm version `1.0.0` in `pyproject.toml`, refresh the
   generated fields with `make build`, and run the publication checks. Push the
   reviewed `main` commit through `make github-push`.
2. **Publish the runtime.** The maintainer creates the protected `v1.0.0`
   tag and GitHub Release at the approved commit. Attach the verified wheel and
   a release `SHA256SUMS` containing the verified wheel digest and its bare
   filename. The repository checksum record uses the `dist/` prefix, so prepare
   the release checksum for files downloaded side by side. Download both assets
   into an empty directory and verify the checksum and the wheel against the
   approved local artifacts. Preserve existing tags and releases.
3. **Verify clean hosts.** Add the marketplace and install the plugin on clean
   hosts using the [GitHub marketplace commands](INSTALL.md#github-marketplace-commands).
   Record the results for the `clean_host_plugins` gate.

4. **Claude directory.** On a paid Claude plan, open
   [claude.ai/directory/manage](https://claude.ai/directory/manage), select **Submit
   new** and **Plugin bundle**, and enter repository `devsolux/harness`, plugin
   path `plugins/harness` and the tracked branch `main`. Resolve validation findings
   in the same repository, then complete the
   listing, data handling and compliance steps and submit. The compliance
   acknowledgements include the right to distribute the code, which the open
   `source_rights` review must settle first. A generic or brand-like name such as
   `harness` can be held for a reviewer; a hold is not a rejection.
5. **OpenAI plugin directory.** Harness runs local programs, so OpenAI lists it only
   as a desktop-only, Skills-only plugin: it shows a **Desktop only** badge and installs
   from the ChatGPT desktop app. The portable manifest `plugins/harness/plugin.json`
   carries the listing in `extensions.com.openai`: `requires_local_executor: true`; the
   `interface` fields within the directory's limits (display name and subtitle at most
   30 characters, long description at most 4000, developer name at most 80; `make check`
   enforces them), five capabilities, three default prompts, the public repository as
   website and support URL, the brand color, and `logo` and `composerIcon` (square SVGs
   in `assets/`; replace them with your own artwork if you have it); and
   `publication.release_notes`. A Skills-only plugin needs no review test cases, demo
   recording, privacy policy or terms of service, which OpenAI requires only for MCP
   review; screenshots are optional and none is included. The maintainer's steps:
   - Publish the source repository and matching release before submitting. The listing
     and setup Skill point to them.
   - In the OpenAI Platform, select the owning organization and project. Submitting
     needs the owner role or Apps Management write access, and individual or business
     identity verification. The directory shows the verified developer identity, so set
     `developerName` to match it.
   - Local execution is limited to approved partners: send the organization ID to your
     OpenAI representative and wait for the allowlisting.
   - In the plugin submission portal, select **Create plugin**, **Skills only** and
     **Upload ZIP**, and upload `dist/harness-plugin-1.0.0.zip` from `make package`. Its
     single folder `harness/` holds the portable manifest, whose inline
     `extensions.com.openai` takes precedence over any compatibility manifest. Resolve
     every validation and scan finding, review the listing, complete the policy
     attestations and submit for review; after approval, publish from the portal.

## Official reference snapshots

The implementation consulted the supplied plan and developer guide plus primary
documentation. Vendored schema provenance is recorded beside its test fixture.

- [OpenAI plugin packaging](https://developers.openai.com/plugins/build/plugins)
- [Claude plugin reference](https://code.claude.com/docs/en/plugins-reference)
- [Submit a plugin to the Claude directory](https://claude.com/docs/plugins/submit) and its [pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist)
- [OpenAI plugin submission](https://developers.openai.com/plugins/deploy/submission) and [desktop-only plugins](https://developers.openai.com/plugins/deploy/desktop-only)
- [Bubblewrap source and security model](https://github.com/containers/bubblewrap)

References describe interfaces; they do not constitute successful host execution.
