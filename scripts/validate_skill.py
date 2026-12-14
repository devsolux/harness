#!/usr/bin/env python3
"""Offline repository check: syntax, schemas, routes, links, metadata and scenarios.

``make check`` runs this. It never installs, publishes, contacts a provider or
changes host configuration. Each check reports passed, failed or skipped; any
failure (or a missing required tool unless ``--no-tools``) exits nonzero.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

PLUGIN = ROOT / "plugins" / "harness"
PAYLOAD = {
    ".claude-plugin/plugin.json",
    "plugin.json",
    "LICENSE",
    "README.md",
    "README.DE.md",
    "README.TR.md",
    "assets/composer-icon.svg",
    "assets/logo.svg",
    "references/runtime-setup.md",
    "skills/setup/SKILL.md",
    "skills/refine/SKILL.md",
    "skills/review/SKILL.md",
}
PYTHON_ROOTS = ("harness", "tests", "scripts", "examples")
SKIP_PARTS = {"__pycache__", ".venv", ".venv-dev", ".git", "dist"}
DOCUMENTS = (
    "AGENTS.md",
    "README.md",
    "README.DE.md",
    "README.TR.md",
    "CHANGELOG.md",
    "docs",
    ".windsurf",
    "examples/instruction-policy/README.md",
    "plugins/harness",
)


class CheckFailure(Exception):
    pass


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)


def _files(root: Path, suffix: str):
    for path in sorted(root.rglob("*" + suffix)):
        if not SKIP_PARTS.intersection(path.relative_to(ROOT).parts):
            yield path


def check_python_syntax() -> str:
    count = 0
    for name in PYTHON_ROOTS:
        for path in _files(ROOT / name, ".py"):
            compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
            count += 1
    return f"{count + 1} Python files compile"


def check_json_documents() -> str:
    paths = [
        ROOT / "release-status.json",
        ROOT / ".claude-plugin/marketplace.json",
        ROOT / ".agents/plugins/marketplace.json",
        ROOT / ".vscode/settings.json",
        *_files(PLUGIN, ".json"),
        *_files(ROOT / "tests/fixtures", ".json"),
        *_files(ROOT / "evidence", ".json"),
        *_files(ROOT / "examples", ".json"),
    ]
    for path in paths:
        try:
            _json(path)
        except ValueError as exc:
            raise CheckFailure(f"{path.relative_to(ROOT)}: {exc}") from exc
    return f"{len(paths)} JSON documents parse with unique keys"


def check_manifest_schema(manifest: dict, fixture: str) -> None:
    try:
        from jsonschema import Draft202012Validator
    except ImportError as exc:
        raise CheckFailure("jsonschema is required (run: make setup)") from exc
    schema_path = ROOT / "tests/fixtures" / f"{fixture}.schema.json"
    source = _json(schema_path.with_suffix(".source.json"))
    content = schema_path.read_bytes()
    if hashlib.sha256(content).hexdigest() != source["sha256"] or len(content) != source["bytes"]:
        raise CheckFailure(f"{fixture} schema fixture does not match its provenance record")
    schema = _json(schema_path)
    if manifest.get("$schema") != schema["$id"] or manifest["$schema"] != source["resolved_url"]:
        raise CheckFailure(f"{fixture} manifest declares the wrong schema")
    Draft202012Validator.check_schema(schema)
    errors = sorted(error.message for error in Draft202012Validator(schema).iter_errors(manifest))
    if errors:
        raise CheckFailure(f"{fixture} manifest: " + "; ".join(errors))


def check_plugin_manifests() -> str:
    from build_plugin import IDENTITY_FIELDS, antigravity_manifest

    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    manifest = _json(PLUGIN / "plugin.json")
    check_manifest_schema(manifest, "agent-plugin-1.0.0")
    claude = _json(PLUGIN / ".claude-plugin/plugin.json")
    for field in ("name", "version", "license"):
        if manifest.get(field) != project[field]:
            raise CheckFailure(f"Portable plugin {field} differs from pyproject.toml")
    if claude.keys() - {*IDENTITY_FIELDS, "displayName"}:
        raise CheckFailure("Claude manifest contains unapproved fields")
    for field in IDENTITY_FIELDS:
        if claude.get(field) != manifest.get(field):
            raise CheckFailure(f"Claude manifest {field} differs from the portable manifest")
    extensions = manifest["extensions"]
    if extensions.keys() != {"com.openai"}:
        raise CheckFailure("Portable manifest contains unapproved namespaces")
    openai = extensions["com.openai"]
    if openai.keys() != {"onboardingSkill", "requires_local_executor", "interface", "publication"}:
        raise CheckFailure("OpenAI extension contains unexpected fields")
    interface = openai["interface"]
    if claude["displayName"] != interface["displayName"]:
        raise CheckFailure("Claude displayName differs from the portable listing")
    if openai["onboardingSkill"] != "./skills/setup/SKILL.md":
        raise CheckFailure("Codex onboarding must point to the shared setup Skill")
    if not (PLUGIN / openai["onboardingSkill"]).is_file():
        raise CheckFailure("Codex onboarding Skill is missing")
    _check_openai_listing(openai)
    check_manifest_schema(antigravity_manifest(manifest), "antigravity-plugin-v1")
    claude_catalog = _json(ROOT / ".claude-plugin/marketplace.json")
    codex_catalog = _json(ROOT / ".agents/plugins/marketplace.json")
    marketplace = f'{manifest["author"]["name"]}-{manifest["name"]}'
    for catalog in (claude_catalog, codex_catalog):
        if catalog["name"] != marketplace:
            raise CheckFailure(f"Both catalogs must use the marketplace name {marketplace}")
        if len(catalog["plugins"]) != 1 or catalog["plugins"][0]["name"] != manifest["name"]:
            raise CheckFailure("Each catalog must contain exactly one entry for the portable plugin")
    claude_entry, = claude_catalog["plugins"]
    codex_entry, = codex_catalog["plugins"]
    if claude_catalog.keys() != {"name", "description", "owner", "plugins"}:
        raise CheckFailure("Claude catalog contains unexpected fields")
    if codex_catalog.keys() != {"name", "interface", "plugins"}:
        raise CheckFailure("Codex catalog contains unexpected fields")
    if claude_entry.keys() != {"name", "source", "description"}:
        raise CheckFailure("Claude marketplace entry contains unexpected fields")
    if codex_entry.keys() != {"name", "source", "policy", "category"}:
        raise CheckFailure("Codex marketplace entry contains unexpected fields")
    source = "./" + PLUGIN.relative_to(ROOT).as_posix()
    if claude_entry["source"] != source or codex_entry["source"] != {"source": "local", "path": source}:
        raise CheckFailure("Both catalogs must point to the one shared plugin payload")
    if claude_catalog["owner"] != manifest["author"] or claude_entry["description"] != manifest["description"]:
        raise CheckFailure("Claude catalog publisher or description differs from the portable identity")
    if codex_catalog["interface"]["displayName"] != interface["displayName"] or codex_entry["category"] != interface["category"]:
        raise CheckFailure("Codex catalog presentation differs from the portable listing")
    if codex_entry["policy"] != {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}:
        raise CheckFailure("Codex catalog policy differs from the approved installation policy")
    return (
        f"schema-valid portable and Antigravity manifests for harness {manifest['version']}; "
        "Claude and Codex catalogs match the canonical identity"
    )


# The OpenAI plugin directory's listing limits (developers.openai.com/plugins/deploy/submission).
_LISTING_LIMITS = {"displayName": 30, "shortDescription": 30, "longDescription": 4000,
                   "developerName": 80}


def _check_openai_listing(openai: dict) -> None:
    """The desktop-only, Skills-only listing OpenAI reviews from the portable manifest."""
    if openai.get("requires_local_executor") is not True:
        raise CheckFailure("Harness runs local programs: set requires_local_executor to true")
    interface = openai.get("interface", {})
    for field, limit in _LISTING_LIMITS.items():
        if not 0 < len(interface.get(field, "")) <= limit:
            raise CheckFailure(f"OpenAI listing {field} must have 1-{limit} characters")
    if not interface.get("category"):
        raise CheckFailure("OpenAI listing needs a category")
    prompts, capabilities = interface.get("defaultPrompt", []), interface.get("capabilities", [])
    if len(prompts) > 3 or any(not 0 < len(prompt) <= 128 for prompt in prompts):
        raise CheckFailure("OpenAI listing allows up to 3 default prompts of 1-128 characters")
    if len(capabilities) > 20 or any(not 0 < len(item) <= 120 for item in capabilities):
        raise CheckFailure("OpenAI listing allows up to 20 capabilities of 1-120 characters")
    for field in ("websiteURL", "supportURL", "privacyPolicyURL", "termsOfServiceURL"):
        if field in interface and not interface[field].startswith("https://"):
            raise CheckFailure(f"OpenAI listing {field} must be an https URL")
    for field in ("logo", "composerIcon"):
        relative = interface.get(field, "")
        icon = (PLUGIN / relative).resolve()
        if not relative.startswith("./assets/") or not icon.is_relative_to(PLUGIN):
            raise CheckFailure(f"OpenAI listing {field} must be a path below ./assets/")
        if not icon.is_file() or icon.stat().st_size > 5 * 1024 * 1024:
            raise CheckFailure(f"OpenAI listing {field} is missing or larger than 5 MiB")
        match = re.search(r'viewBox="0 0 (\d+) (\d+)"', icon.read_text(encoding="utf-8"))
        if icon.suffix != ".svg" or not match or match[1] != match[2] or int(match[1]) < 48:
            raise CheckFailure(f"OpenAI listing {field} must be a square SVG of at least 48 px")


def check_plugin_payload() -> str:
    found = set()
    for path in PLUGIN.rglob("*"):
        if path.is_symlink():
            raise CheckFailure(f"Plugin payload contains a symlink: {path.relative_to(ROOT)}")
        if path.is_file():
            if path.name == ".DS_Store":
                continue
            if path.stat().st_mode & 0o111:
                raise CheckFailure(f"Plugin payload file is executable: {path.relative_to(ROOT)}")
            found.add(path.relative_to(PLUGIN).as_posix())
    if found != PAYLOAD:
        raise CheckFailure(
            f"Plugin payload drift: extra={sorted(found - PAYLOAD)} missing={sorted(PAYLOAD - found)}"
        )
    if (PLUGIN / "LICENSE").read_bytes() != (ROOT / "LICENSE").read_bytes():
        raise CheckFailure("plugins/harness/LICENSE differs from the root LICENSE")
    # The Claude directory lists the plugin README and blocks one under 40 words, not
    # counting code blocks.
    prose = re.sub(r"```.*?```", "", (PLUGIN / "README.md").read_text(encoding="utf-8"), flags=re.S)
    if len(prose.split()) < 40:
        raise CheckFailure("plugins/harness/README.md needs at least 40 words outside code blocks")
    return f"exact {len(PAYLOAD)}-file payload without links or executable files"


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def check_skills() -> str:
    names = []
    for skill in sorted((PLUGIN / "skills").glob("*/SKILL.md")):
        text = skill.read_text(encoding="utf-8")
        fields = _frontmatter(text)
        name = skill.parent.name
        if fields.get("name") != name:
            raise CheckFailure(f"{name}/SKILL.md frontmatter name must be {name!r}")
        description = fields.get("description", "")
        if not 20 <= len(description) <= 1024:
            raise CheckFailure(f"{name}/SKILL.md needs a 20-1024 character description")
        if len(text.split("---", 2)[-1].strip()) < 200:
            raise CheckFailure(f"{name}/SKILL.md body is too short to be a workflow")
        names.append(name)
    if names != ["refine", "review", "setup"]:
        raise CheckFailure(f"Unexpected shared Skill set: {names}")
    return "setup, refine and review Skills have matching names and descriptions"


def check_workspace_adapters() -> str:
    skills_dir = PLUGIN.relative_to(ROOT).as_posix() + "/skills"
    settings = _json(ROOT / ".vscode/settings.json")
    if settings != {"chat.agentSkillsLocations": {skills_dir: True}}:
        raise CheckFailure("VS Code settings must only register the canonical Skill location")
    paths = {path.relative_to(ROOT).as_posix() for path in (PLUGIN / "skills").glob("*/SKILL.md")}
    rule = (ROOT / ".windsurf/rules/harness.md").read_text()
    rule_fields = _frontmatter(rule)
    if (len(rule.splitlines()) > 20 or rule_fields.get("trigger") != "model_decision"
            or rule_fields.keys() != {"trigger", "description"}
            or set(re.findall(r"`([^`]+/SKILL\.md)`", rule)) != paths):
        raise CheckFailure("Windsurf rule must route to the canonical Skills within its line limit")
    workflows = {file.stem: file.read_text() for file in (ROOT / ".windsurf/workflows").glob("*.md")}
    if workflows.keys() != {Path(path).parent.name for path in paths}:
        raise CheckFailure("Windsurf requires one workflow per canonical Skill")
    for skill, content in workflows.items():
        target = f"{skills_dir}/{skill}/SKILL.md"
        if (len(content.splitlines()) > 15 or _frontmatter(content).keys() != {"description"}
                or content.split("---", 2)[2].strip() != f"Read `{target}` and follow it."):
            raise CheckFailure(f"Windsurf workflow {skill} must forward to {target}")
    return "VS Code and Windsurf discover the three canonical Skills without copying them"


def check_installation_order() -> str:
    titles = (
        ("README.md", "Installation", "Other hosts"),
        ("README.DE.md", "Installation", "Weitere Hosts"),
        ("README.TR.md", "Kurulum", "Diğer ana makineler"),
    )
    canonical_commands = None
    for file, section, other in titles:
        text = (ROOT / file).read_text()
        match = re.search(rf"^## {section}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
        headings = re.findall(r"^### (.+)$", match[1], re.M) if match else []
        if headings != ["Claude Code", "Codex CLI", "Antigravity CLI", "DeepSeek Harness Desktop", other]:
            raise CheckFailure(f"{file} installation host sections are missing or out of order")
        commands = re.findall(r"^```bash\n(.*?)^```$", match[1], re.M | re.S)
        if canonical_commands is None:
            canonical_commands = commands
        elif commands != canonical_commands:
            raise CheckFailure(f"{file} installation commands differ from README.md")
    return "all three READMEs share the required installation order and commands"


# A fence opens and closes at the start of a line; pairing them in order keeps a ```text
# block from shifting the pairs and hiding the shell blocks after it.
_FENCE = re.compile(r"^```([A-Za-z0-9_-]*)\n(.*?)^```", re.S | re.M)
_SHELLS = {"", "bash", "sh", "console"}


def shell_blocks(text: str) -> list[str]:
    """The bodies of the shell code blocks (bash, sh, console or no language)."""
    return [body for language, body in _FENCE.findall(text) if language in _SHELLS]


_COMMAND = re.compile(r"(?m)^\s*(?:\$\s*)?harness\s+([a-z][a-z-]*)((?:[ \t]+[^\s#`]+)*)")
_WRAPPED = re.compile(r"(?m)^\s*(?:\$\s*)?harness-docker((?:[ \t]+[^\s#`]+)*)")


def check_routes() -> str:
    from harness.project import cli, docker_cli
    from harness.project.errors import HarnessError

    parser = cli.make_parser()
    subparsers = next(
        action for action in parser._actions if action.__class__.__name__ == "_SubParsersAction"
    )
    commands = subparsers.choices  # type: ignore[attr-defined]
    global_flags = {"--json", "--state-dir", "--version", "--help", "-h"}

    def check(document: Path, prefix: str, command: str, rest: str) -> None:
        if command not in commands:
            raise CheckFailure(
                f"{document.relative_to(ROOT)} cites unknown command: {prefix} {command}"
            )
        flags = {
            option for action in commands[command]._actions for option in action.option_strings
        }
        for flag in re.findall(r"(?<!\S)(--?[a-z][a-z0-9-]*)", rest):
            if flag not in flags | global_flags:
                raise CheckFailure(f"{document.relative_to(ROOT)}: {prefix} {command} has no {flag}")

    checked = wrapped = 0
    for document in _documents():
        text = document.read_text(encoding="utf-8")
        for block in shell_blocks(text):
            joined = re.sub(r"\\\n\s*", " ", block)
            for match in _COMMAND.finditer(joined):
                check(document, "harness", match.group(1), match.group(2))
                checked += 1
            # harness-docker: its own leading options, then `build [--json]` or a harness
            # command line with the same subcommands and flags.
            for match in _WRAPPED.finditer(joined):
                try:
                    _, rest = docker_cli.split_arguments(match.group(1).split(), {})
                except HarnessError as exc:
                    raise CheckFailure(f"{document.relative_to(ROOT)}: harness-docker {exc}") from exc
                if rest[:1] == ["build"]:
                    if rest[1:] not in ([], ["--json"]):
                        raise CheckFailure(
                            f"{document.relative_to(ROOT)}: harness-docker build takes only --json"
                        )
                elif not rest:
                    raise CheckFailure(f"{document.relative_to(ROOT)}: harness-docker without a command")
                else:
                    check(document, "harness-docker", rest[0], " " + " ".join(rest[1:]))
                wrapped += 1
    if checked < 10 or wrapped < 5:
        raise CheckFailure(
            f"Only {checked} harness and {wrapped} harness-docker documented commands were found"
        )
    return (
        f"{checked} documented harness and {wrapped} harness-docker commands use real "
        "subcommands and flags"
    )


def _documents():
    for name in DOCUMENTS:
        path = ROOT / name
        if path.is_dir():
            yield from sorted(path.rglob("*.md"))
        elif path.is_file():
            yield path


def check_links() -> str:
    count = 0
    for document in _documents():
        text = document.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]]*\]\(([^)\s]+)\)", text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            resolved = (document.parent / target.split("#", 1)[0]).resolve()
            if not resolved.exists():
                raise CheckFailure(f"{document.relative_to(ROOT)}: broken link {target}")
            if document.is_relative_to(PLUGIN) and not resolved.is_relative_to(PLUGIN):
                raise CheckFailure(f"{document.relative_to(ROOT)}: link leaves the plugin")
            count += 1
    return f"{count} relative documentation links resolve"


def check_release_identity() -> str:
    import check_release

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = check_release.main([])
    report = json.loads(output.getvalue())
    if status != 0 or report["problems"]:
        raise CheckFailure("release-status.json: " + "; ".join(report["problems"]))
    blocked = [gate["id"] for gate in report["outstanding_gates"]]
    # Both name the same build: `make dist` writes SHA256SUMS, `make verify-dist` the record.
    sums = {
        name: digest
        for digest, name in (
            line.split() for line in (ROOT / "SHA256SUMS").read_text().splitlines() if line.strip()
        )
    }
    recorded = json.loads((ROOT / "evidence" / "distribution.json").read_text())["artifacts"]
    if sums != recorded:
        raise CheckFailure(
            "SHA256SUMS and evidence/distribution.json name different artifacts; run "
            "make dist verify-dist"
        )
    return (
        f"versions agree; release_ready={report['release_ready']}; outstanding={blocked}; "
        "SHA256SUMS matches evidence/distribution.json"
    )


def check_scenarios() -> str:
    from harness.project import cli
    from harness.project.run_config import RunConfig, native_template, template

    def invoke(*arguments: str) -> tuple[int, dict]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            status = cli.main([*arguments, "--json"])
        return status, json.loads(output.getvalue())

    for mode in ("parallel", "sequential"):
        status, result = invoke("demo", "--mode", mode, "--k", "1")
        if status or result["tasks_completed"] != 2 or result["model_calls"] != 0:
            raise CheckFailure(f"Offline {mode} demo failed: {result}")
    example = ROOT / "examples/instruction-policy"
    with tempfile.TemporaryDirectory(prefix="harness-check-") as temporary:
        project = Path(temporary).resolve() / "project"
        shutil.copytree(example / "project", project)
        status, result = invoke(
            "refine",
            "--project",
            str(project),
            "--task-file",
            str(example / "task.md"),
            "--config",
            str(example / "config.json"),
            "--dry-run",
        )
        if status or result.get("model_calls") != 0 or result.get("project_writes") != 0:
            raise CheckFailure(f"Example dry run failed: {result}")
        status, proposal = invoke("init", "--project", str(project))
        shipped = json.loads((example / "config.json").read_text(encoding="utf-8"))
        proposed = proposal.get("configuration", {})
        if status or proposal.get("missing_paths") or any(
            proposed.get(field) != shipped[field] for field in ("input_paths", "protected_paths")
        ):
            raise CheckFailure(f"init does not propose the example's inputs: {proposal}")
    for host in ("codex", "claude"):
        RunConfig.parse(template(host))
        RunConfig.parse(native_template(host, "model", f"/usr/bin/{host}"))
    return "both demo modes, the example dry run and init, and every template pass"


# Machine-local paths: a home directory other than the sandbox's /home/harness, a macOS
# temporary folder, a named entry below /tmp, or an authoring scratch directory.
_LOCAL_PATH = re.compile(
    r"/Users/[^/\s\"'\\]+|/home/(?!harness\b)[^/\s\"'\\]+|/root/|(?:/private)?/var/folders/"
    r"|/tmp/[^\s\"'\\]+|/workspace/scratch/"
)


def check_evidence_paths() -> str:
    files = sorted([*_files(ROOT / "evidence", ".json"), *_files(ROOT / "evidence", ".txt")])
    leaks = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            leaks.extend(
                f"{path.relative_to(ROOT)}:{number}: {match}"
                for match in _LOCAL_PATH.findall(line)
            )
    if leaks:
        raise CheckFailure("Evidence names machine-local paths: " + "; ".join(leaks[:10]))
    return f"{len(files)} evidence files name no home, temporary or scratch path"


def _tool(name: str) -> str | None:
    beside = Path(sys.executable).with_name(name)
    return str(beside) if beside.is_file() else shutil.which(name)


def _run_tool(name: str, argv: list[str]) -> str:
    executable = _tool(name)
    if executable is None:
        raise CheckFailure(f"{name} is required (run: make setup)")
    result = subprocess.run(
        [executable, *argv], cwd=ROOT, capture_output=True, text=True, timeout=600
    )
    if result.returncode:
        raise CheckFailure(f"{name} failed:\n{(result.stdout + result.stderr)[-3000:]}")
    return (result.stdout.strip().splitlines() or ["passed"])[-1]


def check_ruff() -> str:
    return _run_tool("ruff", ["check", "harness", "tests", "scripts"])


def check_pyright() -> str:
    return _run_tool("pyright", ["--pythonpath", sys.executable])


def check_shell() -> str:
    scripts = sorted((ROOT / "scripts").glob("*.sh"))
    for script in scripts:
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        if result.returncode:
            raise CheckFailure(f"{script.name}: {result.stderr.strip()}")
    return f"{len(scripts)} shell scripts parse"


CHECKS: dict[str, tuple[Callable[[], str], bool]] = {
    "python_syntax": (check_python_syntax, False),
    "json_documents": (check_json_documents, False),
    "plugin_manifests": (check_plugin_manifests, False),
    "plugin_payload": (check_plugin_payload, False),
    "skills": (check_skills, False),
    "workspace_adapters": (check_workspace_adapters, False),
    "installation_order": (check_installation_order, False),
    "routes": (check_routes, False),
    "links": (check_links, False),
    "release_identity": (check_release_identity, False),
    "scenarios": (check_scenarios, False),
    "evidence_paths": (check_evidence_paths, False),
    "shell": (check_shell, False),
    "ruff": (check_ruff, True),
    "pyright": (check_pyright, True),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-tools", action="store_true", help="Skip ruff and pyright")
    parser.add_argument("--only", action="append", choices=sorted(CHECKS))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    results = {}
    for name, (function, tool) in CHECKS.items():
        if args.only and name not in args.only:
            continue
        if tool and args.no_tools:
            results[name] = {"status": "skipped", "detail": "--no-tools"}
            continue
        try:
            results[name] = {"status": "passed", "detail": function()}
        except Exception as exc:  # report every failing check, then fail overall
            results[name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
    failed = [name for name, result in results.items() if result["status"] == "failed"]
    if args.json:
        print(json.dumps({"checks": results, "failed": failed}, indent=2))
    else:
        for name, result in results.items():
            print(f"{result['status'].upper():8} {name}: {result['detail']}")
        print(f"\n{'FAILED' if failed else 'PASSED'}: {len(results) - len(failed)}/{len(results)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
