# Harness release decision

**Decision (maintainer, 2026-10-20): publish 1.0.0 through the public plugin
repository `devsolux/harness-plugin` with the open gates stated; do not advertise it
as production ready.** The requested name/version are applied consistently. Native Codex and
Claude Code refinement is implemented and hosted CI passes, but live acceptance
on a supported host with an authenticated provider is still missing, so this is
not a completed two-host refinement release. `release-status.json` is the machine-readable gate
record. `scripts/check_release.py --require-ready` must fail while any mandatory
gate remains unresolved. Editing the record is not a substitute for evidence.

## Implementation and acceptance status

| Plan stage | Implemented or verified locally | Outstanding requirement |
| --- | --- | --- |
| M0: baseline | Original tests; the Apache-2.0 license in LICENSE and the provenance gap in the `source_rights` gate (the input archive digest was not retained). | Original upstream commit and first-party copyright provenance for `harness/core`. |
| M1: plugins | One shared Skill payload, both catalogs/manifests, schema tests, real Skill loading observed on Claude Code 2.1.282 (installed and `--plugin-dir`) and Codex 0.163.0-alpha.10.2 (installed, and after source removal); staged local marketplace. | Public Git-marketplace acceptance; Claude local installs need the staged marketplace to remain. |
| M2: distribution | Canonical CLI, zero required dependencies, clean export, installed-wheel verification. | Publication (hosted CI passed in runs 39262223263, 39274083864, 39287361487, 39315929825, 39336264264, 39436695122 and 39450442130). |
| M3: Codex | Native rollouts and proposals through the core, gateway transport, normalized events, independent validation; real-CLI fidelity verified with a loopback provider outside Bubblewrap and, in the workspace image, inside it, in both authentication modes (API key and the ChatGPT sign-in profile); Codex's inner sandbox verified to fail closed inside the outer namespace. | Live non-root Linux run inside Bubblewrap with an authenticated provider (API key or ChatGPT sign-in). |
| M4: Claude | Separate rollout and proposer profiles (default setting sources; no Skill tool for the proposer); tool/MCP profile assertion; real-CLI fidelity verified with a loopback provider outside Bubblewrap and, in the workspace image, inside it, in both authentication modes (API key and the Claude.ai subscription token profile). | Live non-root Linux run inside Bubblewrap with an authenticated provider (API key or Claude.ai sign-in). |
| M5: state/adoption | Native identity (`native-gateway-v1`, host digest), native evidence through the unchanged eligibility rules, protected inputs, digest-bound adoption and restoration. | Execution resume stays unsupported by design. |
| M6: release | Makefile and scripts for check/test/build/package/dist/verify, CI live-native job, documentation. | Live Linux acceptance outside CI, provenance review, protected tag, publication. |

## Work required before a production release

1. **Live Linux acceptance.** On a non-root Linux host whose sandbox probe passes,
   run the CI `linux-confinement` job (real Bubblewrap negative tests plus
   `tests/test_native_sandbox_live.py`) and record the result. A skip is a blocker.
   The hosted ubuntu-24.04 runner passed it in runs 39262223263, 39274083864,
   39287361487, 39315929825, 39336264264, 39436695122 and 39450442130 (`evidence/hosted-ci.json`); a supported non-root host
   outside CI is still required.
2. **Authenticated native acceptance, per host.** With an explicitly authorized,
   small budget and the provider's real prices, run one controlled `refine` per
   host on a fixture whose baseline fails a check. Record: the native CLI version
   and digest, provider usage within limits, both trees' validation rows, the
   eligibility decision, an unchanged live project before adoption, and adoption
   plus rollback preserving unrelated files. Codex's inner sandbox is already known
   to fail closed inside the outer namespace (SECURITY.md); confirm the rollout still
   completes its edits with the real provider.
3. **Provenance and publication.** Re-run the workflow on the release commit
   (manual `workflow_dispatch` only: `make github-workflow`), complete
   the source-rights review, tag and publish only approved bytes, and verify the
   public marketplace installs on clean hosts.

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

Before any authorized publication, preserve the approved source commit, finish
all required implementation and acceptance, review redistribution rights, run
the clean-host commands in INSTALL.md, record actual supported CLI/auth versions,
verify exact artifact checksums, and review the gate evidence. Create and protect
the `v1.0.0` tag only from those approved bytes. Authenticate any published checksum
or signature through the maintainer's trusted release channel. The four desired
public install commands remain proposed until that process succeeds.

Agents publish only as [AGENTS.md](../AGENTS.md) describes: for a release the user
asked for, `make public-plugin-push` and `make public-release`; they never submit to
the plugin directories or edit the gate record. Source
changes reach GitHub only through `make github-push`, which refuses a branch
other than `main` (`GITHUB_COMMIT_FILE` supplies a multi-line message), and the
workflow runs only when dispatched with `make github-workflow`, which runs
`gh workflow run ci.yml --ref main` against the pushed `origin/main`.

## Marketplace publication

The source repository `devsolux/harness` stays private. Users reach the plugin through
the separate public repository `devsolux/harness-plugin`, which holds only both
catalogs, the twelve-file plugin payload, a root README
(`plugins/public-repository-README.md`) and the LICENSE. Its `v1.0.0` release carries
the wheel and a `SHA256SUMS` that names it. The wheel is pure Python, so everyone who
downloads it can read the runtime; what stays private is the history, the tests, the
evidence and the development tooling. Both directories need a public source: the
Claude directory can review a private repository but publishes only a public one, and
a submission's repository and folder cannot change later, so submit from
`devsolux/harness-plugin`, never from the private repository.

The public repository changes only with a release, never with an ordinary commit
(`make github-push` never touches it). Agents run steps 1 to 3 only for a release the
user asked for in the conversation; steps 4 to 6 stay the maintainer's.

1. **Build and export.** For a new version, raise it in `pyproject.toml` and run
   `make build`: a version whose tag exists is never changed. Run `make release` and
   push the result with `make github-push`. `make public-plugin` writes the
   repository tree to `PUBLIC_PLUGIN_DIR` (default `../harness-plugin`) and the release
   assets to `PUBLIC_RELEASE_DIR` (default `../harness-plugin-release`), refuses a
   destination that holds anything it does not write (a `.git` directory excepted, so a
   checkout of the public repository is updated in place), accepts only the wheel that
   `SHA256SUMS` and `evidence/distribution.json` both record, and runs
   `claude plugin validate --strict` on the repository and on the plugin folder.
2. **Push the public repository.** `make public-plugin-push` refuses unless this
   checkout is clean and at `origin/main`, exports the tree into the public checkout,
   commits it as "Harness plugin <version>" naming the source commit, and pushes `main`
   fast-forward only (never forced). Under a version whose tag `v<version>` exists it
   refuses any changed file except the plugin's three READMEs and the root README: a
   README-only change goes out as "Harness plugin <version>: documentation
   (v<version> unchanged)" without a new version, and the tag and release stay where
   they are. `make public-plugin-create` creates the repository once,
   and refuses when it exists: public, issues on (the listing's support URL), wiki off,
   topics set, and commits under the account's GitHub noreply address.
3. **Release the runtime.** `make public-release` refuses unless the public checkout is
   exactly the export at `origin/main`, then creates tag and GitHub Release
   `v<version>` at that commit with exactly the two files in `PUBLIC_RELEASE_DIR` and
   notes built from `publication.release_notes`, the install commands, the wheel's
   SHA-256 and the plugin README's status. It downloads both assets and compares them
   byte for byte. An existing tag is refused: a release is never replaced, moved or
   deleted.
4. **Verify clean hosts.** On a host without this checkout, add the marketplace with
   `claude plugin marketplace add https://github.com/devsolux/harness-plugin`, install
   `harness@devsolux-harness`, and do the same with Codex. Record the result as evidence
   for the `clean_host_plugins` gate; the export itself closes no gate.
5. **Claude directory.** On a paid Claude plan, open
   [claude.ai/directory/manage](https://claude.ai/directory/manage), select **Submit
   new** and **Plugin bundle**, and enter repository `devsolux/harness-plugin`, plugin
   path `plugins/harness` and the tracked branch `main`. **Validate**, fix every
   blocking finding in the private repository and publish the fix as a release (steps
   1 to 3), then complete the
   listing, data handling and compliance steps and submit. The compliance
   acknowledgements include the right to distribute the code, which the open
   `source_rights` review must settle first. A generic or brand-like name such as
   `harness` can be held for a reviewer; a hold is not a rejection.
6. **OpenAI plugin directory.** Harness runs local programs, so OpenAI lists it only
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
   - Publish the public repository and its release first (steps 2 and 3): the listing's
     URLs and the setup Skill's download point at them.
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
- [Checkout action v7.0.1](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1)
- [Setup Python action v7.0.0](https://github.com/actions/setup-python/commit/5fda3b95a4ea91299a34e894583c3862153e4b97)
- [Upload artifact action v7.0.2](https://github.com/actions/upload-artifact/commit/cf430e030ddbb5b0abf93d22962f4752f3646cd9)

References describe interfaces; they do not constitute successful host execution.
