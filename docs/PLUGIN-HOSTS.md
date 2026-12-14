# Plugin host contracts

Recorded on 2026-12-14. The authored plugin lives in `plugins/harness`. Its
portable manifest records the name `harness`, package version, description,
author `devsolux`, repository URL, and license `Apache-2.0`.
`pyproject.toml` supplies the runtime name, version and license. No separate
homepage is declared. The portable OpenAI listing supplies presentation and
icons. The payload contains the three Skills under `skills/`, the runtime
setup reference, two icons, translated listing READMEs and a license. It
registers no agents, commands, hooks, rules or MCP servers.

| Surface | Install or discovery route | Components and evidence |
| --- | --- | --- |
| Claude Code | `devsolux-harness` Git marketplace or a staged local marketplace | Three Skills. Strict validation passed with 2.1.282 on the repo catalog and plugin root in disposable configuration. Historical tests loaded the Skills from a staged copy. |
| Codex CLI | Same repository via its Codex catalog or a staged local marketplace | Three Skills and the portable OpenAI listing. Catalog and manifest checked offline. Codex 0.177.4 CLI help checked this session. Historical 0.163.0 tests loaded the Skills. |
| Antigravity CLI | Extract the standalone Antigravity ZIP and install its nested plugin directory with `agy plugin install` | Three Skills, reference and logo. The generated manifest passed the downloaded official schema. No `agy` binary was available for loader verification. |
| DeepSeek Harness Desktop | Open the generated workspace in Desktop | Three Skills under `.dsh/skills` and the reference under `.dsh/references`. Offline archive checks. DSH 0.3.0-rc.1 showed the filesystem provider in a read-only web-profile configuration dump. Desktop loading and native installation were not run. |
| GitHub Copilot CLI | Install `./plugins/harness` as an Agent Plugins 1.0 plugin | Documented loader route, using the existing schema-validated portable manifest. No Copilot install or load was tested. |
| VS Code | Open the source repository with a local chat session | Offline-checked workspace Skill path. No editor load was tested. |
| Windsurf | Open the source repository in a Windsurf release with Cascade | Offline-checked workflow and rule pointers. No editor load was tested. |
| ChatGPT desktop | Portable listing for a reviewed directory submission | Listing constraints checked offline. Publication and desktop loading are pending. |

## Upstream contracts

- The reference is [google/elephant-goldfish-model at 0ea9ff6](https://github.com/google/elephant-goldfish-model/tree/0ea9ff6db731676878ede3385cf99a2e4fdf0c16).
  Compared with [e295575](https://github.com/google/elephant-goldfish-model/compare/e295575105a0877cf5773d315001192d2993b775...0ea9ff6db731676878ede3385cf99a2e4fdf0c16),
  the inspected packaging and harness files added an `egm` workflow, updated
  harness guidance and tests, and included the new Skill in its package. The
  manifest files did not change between those revisions. Its portable-shaped
  root and strict `.plugin/plugin.json` already differ in more than the schema
  key. Harness keeps its existing strict, schema-declared portable root.
- [Agent Plugins 1.0.0](https://agent-plugins.org/schemas/1.0.0/plugin.schema.json)
  returned HTTP 200 without a redirect and matched the pinned fixture. It
  requires `$schema` and `name`, forbids additional top-level properties and
  permits `$schema`, `author`, `description`, `extensions`, `homepage`,
  `keywords`, `license`, `name`, `repository`, and `version`.
- Claude's [installation guide](https://code.claude.com/docs/en/plugins/install)
  is the same-origin target of the earlier `/docs/en/discover-plugins` route.
  The [OpenAI packaging guide](https://developers.openai.com/plugins/build/plugins)
  documents the inline OpenAI extension taking precedence over a Codex overlay.
  The general Codex plugins URL now redirects to the official ChatGPT Learn site.
- Google documents precedence for `.antigravity-plugin/plugin.json` in a
  multi-host directory and the standalone native manifest at the plugin root.
  Both discover Skills at `skills/<name>/SKILL.md`. The native schema returned
  HTTP 200 with no redirect. The locally generated standalone package exercises
  the native root layout and carries no launcher configuration. The existing
  12-file Claude and Codex payload and the documented local-directory route
  allow the generated package to avoid a remote subdirectory assumption.
  [Antigravity build guide](https://antigravity.google/docs/build-plugins/) ·
  [CLI installation and inspection](https://antigravity.google/docs/plugins/?tab=cli) ·
  [Native schema](https://antigravity.google/schemas/v1/plugin.json)
- [DeepSeek Harness Desktop/DSH 0.3.0-rc.1](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.3.0-rc.1)
  is tagged at [bb6cdc3](https://github.com/deepseek-ai/deepseek-harness/tree/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87).
  The release landing link directed to the same-origin release list. The
  [filesystem provider](https://github.com/deepseek-ai/deepseek-harness/tree/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/packages/skill/skill-filesystem)
  reads `.dsh/skills` and `.agents/skills` from the nearest Git workspace, or the
  workspace directory when there is no Git ancestor. The ZIP targets one root
  with regular files and keeps the setup reference at its existing relative
  path, including on filesystems without symlink support.
- DeepSeek's [publishing guide](https://github.com/deepseek-ai/deepseek-harness/blob/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/docs/user/develop/basic/publish.md)
  and [install-source parser and tests](https://github.com/deepseek-ai/deepseek-harness/tree/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/packages/boot/plugin-manager)
  support native bundle patches and local tarballs. The [badge Skill bundle](https://github.com/deepseek-ai/deepseek-harness/tree/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/packages/experimental/badge-skill-bundle)
  mounts a compiled provider. The [patch loader](https://github.com/deepseek-ai/deepseek-harness/blob/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/packages/boot/app-boot/src/index.ts)
  anchors inserted **plugin module** paths beside the patch. The filesystem
  provider resolves `customSkillDirs` with process-relative `resolve(root)`.
  A package-local literal path therefore does not suffice, and a native
  install would require a verified package-relative expression or runtime
  module. The standalone workspace avoids altering provider rows. The
  [CLI reference](https://github.com/deepseek-ai/deepseek-harness/blob/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/apps/cli/reference/README.md)
  documents the configuration dump without starting an app. Desktop owns
  its own profile, so the web-profile dump is separate evidence. The
  [upstream composer test](https://github.com/deepseek-ai/deepseek-harness/blob/bb6cdc38265d7e445b9ae6e18ff025cc918a9b87/apps/web/tests/skill-user-invoke.e2e.ts)
  documents workspace Skill selection from the slash menu.
- [Copilot CLI](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference)
  gives a schema-declared portable root precedence and defaults to `skills/`.
  [VS Code](https://code.visualstudio.com/docs/agents/reference/agent-skills-reference)
  documents its deprecated custom-location setting for local sessions. The
  Windsurf workflow documentation now redirects to [Devin Desktop's legacy Cascade guide](https://docs.devin.ai/desktop/cascade);
  the rules documentation redirects to [Devin Local customizations](https://docs.devin.ai/desktop/devin-local/customizations).
  These pointers target existing Cascade workspaces. They do not establish
  compatibility with new Devin Desktop sessions.

## Packaging decisions

The permanent marketplace payload stays at twelve files. A separate
`.plugin/plugin.json` mirror, `.codex-plugin` overlay, Antigravity overlay, and
Cursor manifest would extend that payload. Copilot documents direct use of
the portable root, and Codex already uses the inline extension. Cursor's
catalog cannot resolve to a Cursor-native manifest in the canonical payload,
so there is no Cursor catalog. The optional Gemini Code Assist review config
is omitted because it configures a GitHub App rather than loading Skills.
No DeepSeek index or runtime bundle is published.

The user authorized read-only host validation. Test installs, model sessions,
live host settings changes, and Desktop UI validation were excluded. See
[VERIFICATION.md](VERIFICATION.md) for the current gate results.
