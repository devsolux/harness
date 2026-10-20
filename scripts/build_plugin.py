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
  build_plugin.py --stage-marketplace DIR
                                       self-contained local marketplace outside the
                                       checkout, so a local install does not depend on
                                       the checkout staying in place
  build_plugin.py --public-repo DIR    the tree of the public plugin repository
                                       (devsolux/harness-plugin): both catalogs, the
                                       payload, a README and the LICENSE; updates a Git
                                       checkout of it in place
  build_plugin.py --release-assets DIR the verified dist/ wheel and a SHA256SUMS that
                                       names it, for that repository's release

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
PUBLIC_README = ROOT / "plugins" / "public-repository-README.md"
SUMS = ROOT / "SHA256SUMS"
DISTRIBUTION = ROOT / "evidence" / "distribution.json"
# Finder litter a Git checkout of the public repository may hold; its .gitignore
# keeps it out of commits, and the Claude directory blocks it in the plugin folder.
IGNORED = ".DS_Store"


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
    for check in (validate_skill.check_plugin_payload, validate_skill.check_skills):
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


def _outside_checkout(destination: Path, what: str) -> Path:
    destination = Path(os.path.abspath(destination.expanduser()))
    if destination == ROOT or destination.is_relative_to(ROOT):
        raise SystemExit(f"error: write the {what} outside the source checkout")
    if any(path.is_symlink() for path in (destination, *destination.parents)):
        raise SystemExit(f"error: the {what} destination must not traverse symlinks")
    if destination.exists() and not destination.is_dir():
        raise SystemExit(f"error: {destination} is not a directory")
    return destination


def _write_tree(destination: Path, files: dict[str, bytes], keep: frozenset[str]) -> list[str]:
    """Write exactly these files into destination, in place; return the changed names.

    Top-level entries named in ``keep`` (a Git checkout's ``.git``) and Finder litter
    stay untouched. Anything else that Harness would not write is refused before a
    single file changes, so a stale or foreign file never reaches a published tree.
    """
    folders = {
        parent.as_posix()
        for name in files
        for parent in Path(name).parents
        if parent != Path(".")
    }
    unexpected = []
    if destination.exists():
        for current, directories, names in os.walk(destination):
            base = Path(current).relative_to(destination)
            if base == Path("."):
                directories[:] = [name for name in directories if name not in keep]
            for name in directories:
                relative = (base / name).as_posix()
                if (Path(current) / name).is_symlink() or relative not in folders:
                    unexpected.append(relative + "/")
            directories[:] = [name for name in directories if (base / name).as_posix() in folders]
            for name in names:
                relative = (base / name).as_posix()
                if name == IGNORED:
                    continue
                if (Path(current) / name).is_symlink() or relative not in files:
                    unexpected.append(relative)
    if unexpected:
        raise SystemExit(
            f"error: {destination} holds entries Harness does not write: "
            f"{sorted(unexpected)[:10]}; remove them or choose an empty path"
        )
    changed = []
    for name, content in sorted(files.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.read_bytes() == content:
            continue
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_bytes(content)
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
        changed.append(name)
    return changed


def export_public_repository(destination: Path) -> int:
    """The public plugin repository's tree: both catalogs, the payload, README, LICENSE."""
    destination = _outside_checkout(destination, "public plugin repository")
    files = {f"plugins/harness/{relative}": content for relative, content in _payload().items()}
    for relative in CATALOGS:
        files[relative] = (ROOT / relative).read_bytes()
    files["README.md"] = PUBLIC_README.read_bytes()
    files["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    files[".gitignore"] = f"{IGNORED}\n".encode()
    changed = _write_tree(destination, files, keep=frozenset({".git"}))
    for name in changed:
        print(f"wrote {name}")
    print(
        f"public plugin repository {destination} (harness {version()}, {len(files)} files, "
        f"{len(changed)} changed)"
    )
    return 0


def release_assets(destination: Path) -> int:
    """The wheel that make dist and verify-dist recorded, with a SHA256SUMS naming it."""
    destination = _outside_checkout(destination, "release assets")
    wheel = f"harness-{version()}-py3-none-any.whl"
    source = DIST / wheel
    if not source.is_file():
        raise SystemExit(f"error: dist/{wheel} is missing; run make release first")
    content = source.read_bytes()
    digest = _sha(content)
    sums = {}
    for line in SUMS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            recorded, name = line.split()
            sums[name] = recorded
    verified = json.loads(DISTRIBUTION.read_text(encoding="utf-8"))["artifacts"]
    key = f"dist/{wheel}"
    if sums.get(key) != digest or verified.get(key) != digest:
        raise SystemExit(
            f"error: dist/{wheel} is not the wheel SHA256SUMS and evidence/distribution.json "
            "record; run make release"
        )
    files = {wheel: content, "SHA256SUMS": f"{digest}  {wheel}\n".encode()}
    _write_tree(destination, files, keep=frozenset())
    print(f"release assets {destination}: {wheel} sha256={digest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true")
    action.add_argument("--package", choices=("plugin", "source", "skill"))
    action.add_argument("--stage-marketplace", type=Path, metavar="DIR")
    action.add_argument("--public-repo", type=Path, metavar="DIR")
    action.add_argument("--release-assets", type=Path, metavar="DIR")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    if args.package:
        return package(args.package)
    if args.stage_marketplace:
        return stage_marketplace(args.stage_marketplace)
    if args.public_repo:
        return export_public_repository(args.public_repo)
    if args.release_assets:
        return release_assets(args.release_assets)
    return build()


if __name__ == "__main__":
    raise SystemExit(main())
