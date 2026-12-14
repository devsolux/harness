#!/usr/bin/env python3
"""Generate, verify, package and stage the one shared Harness plugin payload.

The plugin payload in ``plugins/harness`` is hand-maintained except for these
generated fields: the two manifest ``version`` values (from pyproject.toml) and the
LICENSE copy (from the repository root). ``build`` refreshes only those.
A generated file that was edited by hand since the last build is preserved and
reported instead of overwritten.

  build_plugin.py                      refresh generated fields; keep unexpected edits
  build_plugin.py --check              detect drift; never write
  build_plugin.py --package plugin     reproducible plugin ZIP + .sha256 in dist/
  build_plugin.py --package source     reproducible clean-source ZIP + .sha256 in dist/
  build_plugin.py --package skill      standalone shared-Skills ZIP + .sha256 in dist/
  build_plugin.py --package antigravity  standalone Antigravity plugin ZIP in dist/
  build_plugin.py --package dsh-workspace  DeepSeek workspace ZIP in dist/
  build_plugin.py --stage-marketplace DIR
                                       self-contained local marketplace outside the
                                       checkout, so a local install does not depend on
                                       the checkout staying in place

Nothing here installs, publishes or changes host configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
PLUGIN = ROOT / "plugins" / "harness"
STAMP = ROOT / ".build" / "plugin-stamp.json"
DIST = ROOT / "dist"
MANIFESTS = ("plugins/harness/plugin.json", "plugins/harness/.claude-plugin/plugin.json")
COPIES = {"plugins/harness/LICENSE": "LICENSE"}
CATALOGS = (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json")
MARKER = ".harness-marketplace"
ANTIGRAVITY_SCHEMA = "https://antigravity.google/schemas/v1/plugin.json"
IDENTITY_FIELDS = ("name", "version", "description", "author", "repository", "license", "homepage")


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _manifest(current: bytes) -> bytes:
    data = json.loads(current)
    data["version"] = version()
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def expected_outputs() -> dict[str, bytes]:
    """The exact bytes every generated output must have."""
    outputs = {target: (ROOT / source).read_bytes() for target, source in COPIES.items()}
    for relative in MANIFESTS:
        outputs[relative] = _manifest((ROOT / relative).read_bytes())
    return outputs


def _stamp() -> dict[str, str]:
    try:
        return json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _payload_problems() -> list[str]:
    import validate_skill

    problems = []
    for check in (
        validate_skill.check_plugin_manifests,
        validate_skill.check_plugin_payload,
        validate_skill.check_skills,
    ):
        try:
            check()
        except validate_skill.CheckFailure as exc:
            problems.append(str(exc))
    return problems


def drift() -> dict[str, str]:
    result = {}
    for relative, content in expected_outputs().items():
        path = ROOT / relative
        current = path.read_bytes() if path.is_file() else None
        if current != content:
            result[relative] = "missing" if current is None else "content"
    return result


def build() -> int:
    stamp = _stamp()
    preserved = []
    written = []
    for relative, content in expected_outputs().items():
        path = ROOT / relative
        current = path.read_bytes() if path.is_file() else None
        if current == content:
            stamp[relative] = _sha(content)
            continue
        # Manifest updates keep every hand-maintained field; only "version" is generated.
        safe = current is None or relative in MANIFESTS or stamp.get(relative) == _sha(current)
        if not safe:
            preserved.append(relative)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(content)
        os.replace(temporary, path)
        stamp[relative] = _sha(content)
        written.append(relative)
    STAMP.parent.mkdir(exist_ok=True)
    STAMP.write_text(json.dumps(stamp, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    problems = _payload_problems()
    for relative in written:
        print(f"generated {relative}")
    for relative in preserved:
        print(f"preserved unexpected local edit: {relative} (reconcile, then rebuild)")
    for problem in problems:
        print(f"error: {problem}")
    if not written and not preserved and not problems:
        print(f"plugins/harness is current for version {version()}")
    return 1 if preserved or problems else 0


def check() -> int:
    differences = drift()
    problems = _payload_problems()
    for relative, reason in sorted(differences.items()):
        print(f"drift: {relative} ({reason}); run: make build")
    for problem in problems:
        print(f"error: {problem}")
    if not differences and not problems:
        print(f"plugins/harness matches its generated fields for version {version()}")
    return 1 if differences or problems else 0


def _moment() -> tuple[int, int, int, int, int, int]:
    seconds = int(os.environ.get("SOURCE_DATE_EPOCH", "1792368000"))
    return time.gmtime(max(seconds, 315532800))[:6]


def _zip(entries: dict[str, bytes], target: Path) -> Path:
    if DIST.is_symlink() or (DIST.exists() and not DIST.is_dir()):
        raise SystemExit("error: dist/ must be a regular directory")
    DIST.mkdir(exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    moment = _moment()
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=moment)
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            archive.writestr(info, entries[name])
    os.replace(temporary, target)
    digest = _sha(target.read_bytes())
    target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n")
    print(f"{target.relative_to(ROOT)}  sha256={digest}  entries={len(entries)}")
    return target


def _payload() -> dict[str, bytes]:
    if check():
        raise SystemExit("error: refusing to package a drifted plugin payload")
    import validate_skill

    return {relative: (PLUGIN / relative).read_bytes() for relative in validate_skill.PAYLOAD}


def antigravity_manifest(portable: dict) -> dict:
    interface = portable["extensions"]["com.openai"]["interface"]
    return {
        "$schema": ANTIGRAVITY_SCHEMA,
        **{field: portable[field] for field in IDENTITY_FIELDS if field in portable},
        "displayName": interface["displayName"],
        "logo": interface["logo"],
    }


def antigravity_payload(payload: dict[str, bytes]) -> dict[str, bytes]:
    manifest = antigravity_manifest(json.loads(payload["plugin.json"]))
    return {
        **{path: content for path, content in payload.items() if path != ".claude-plugin/plugin.json"},
        "plugin.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(),
    }


def dsh_workspace_payload(payload: dict[str, bytes]) -> dict[str, bytes]:
    return {
        "LICENSE": payload["LICENSE"],
        **{f".dsh/{path}": content for path, content in payload.items()
           if path.startswith(("skills/", "references/"))},
    }


def package(kind: str) -> int:
    name = version()
    if kind == "plugin":
        entries = {f"harness/{path}": content for path, content in _payload().items()}
        _zip(entries, DIST / f"harness-plugin-{name}.zip")
    elif kind == "skill":
        entries = {
            f"harness-skills/{path}": content
            for path, content in _payload().items()
            if path.startswith(("skills/", "references/")) or path == "LICENSE"
        }
        _zip(entries, DIST / f"harness-skills-{name}.zip")
    elif kind == "antigravity":
        entries = antigravity_payload(_payload())
        _zip({f"harness-antigravity/{path}": content for path, content in entries.items()},
             DIST / f"harness-antigravity-{name}.zip")
    elif kind == "dsh-workspace":
        entries = dsh_workspace_payload(_payload())
        _zip({f"harness-dsh-workspace/{path}": content for path, content in entries.items()},
             DIST / f"harness-dsh-workspace-{name}.zip")
    else:
        import build_release

        with tempfile.TemporaryDirectory(prefix="harness-source-") as temporary:
            source = Path(os.path.realpath(temporary)) / "harness"
            build_release.clean_source(source)
            entries = {
                f"harness-{name}/{path.relative_to(source).as_posix()}": path.read_bytes()
                for path in sorted(source.rglob("*"))
                if path.is_file()
            }
        _zip(entries, DIST / f"harness-source-{name}.zip")
    return 0


def stage_marketplace(destination: Path) -> int:
    """A self-contained marketplace copy, replaced atomically on each staging."""
    destination = Path(os.path.abspath(destination.expanduser()))
    if destination == ROOT or destination.is_relative_to(ROOT):
        raise SystemExit("error: stage the marketplace outside the source checkout")
    if any(path.is_symlink() for path in (destination, *destination.parents)):
        raise SystemExit("error: the marketplace destination must not traverse symlinks")
    if destination.exists() and not (destination / MARKER).is_file():
        raise SystemExit(
            f"error: {destination} exists and was not created by Harness; choose an empty path"
        )
    payload = _payload()
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".harness-marketplace-", dir=destination.parent))
    for relative in CATALOGS:
        (staging / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, staging / relative)
    for relative, content in payload.items():
        target = staging / "plugins" / "harness" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (staging / MARKER).write_text(
        json.dumps({"version": version(), "files": len(payload)}) + "\n", encoding="utf-8"
    )
    os.chmod(staging, 0o755)
    previous = None
    if destination.exists():
        previous = destination.with_name(destination.name + ".previous")
        shutil.rmtree(previous, ignore_errors=True)
        os.replace(destination, previous)
    os.replace(staging, destination)
    if previous is not None:
        shutil.rmtree(previous, ignore_errors=True)
    print(f"staged marketplace {destination} (harness {version()}, {len(payload)} payload files)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--package", choices=("plugin", "source", "skill", "antigravity", "dsh-workspace"))
    action.add_argument("--stage-marketplace", type=Path, metavar="DIR")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    if args.package:
        return package(args.package)
    if args.stage_marketplace:
        return stage_marketplace(args.stage_marketplace)
    return build()


if __name__ == "__main__":
    raise SystemExit(main())
