#!/usr/bin/env python3
"""Export a clean source tree and build local, unpublished Harness artifacts.

Run from the pinned development environment. The destination must be new and
outside this checkout. This command never installs, publishes, tags, or deploys.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The fixed build time of every artifact; the wheel builder clamps to it, and the sdist
# is rewritten to it (normalized_sdist), so identical sources give identical bytes.
SOURCE_DATE_EPOCH = 1792368000
SOURCE_FILES = (
    "pyproject.toml",
    "MANIFEST.in",
    "README.md",
    "README.DE.md",
    "README.TR.md",
    "LICENSE",
    "CHANGELOG.md",
    "requirements-dev.txt",
    "Makefile",
    "release-status.json",
    ".gitignore",
    ".gitattributes",
    ".dockerignore",
    ".vscode/settings.json",
)
SOURCE_DIRECTORIES = (
    "harness",
    "scripts",
    "tests",
    "docs",
    "examples",
    "plugins",
    ".claude-plugin",
    ".agents",
    ".windsurf",
    "evidence",
)
NOISE = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "__MACOSX",
        ".DS_Store",
        ".git",
        ".env",
        "build",
        "dist",
        "node_modules",
    }
)


def clean_source(destination: Path) -> int:
    destination.mkdir(mode=0o755)
    sources = [ROOT / name for name in SOURCE_FILES]
    for name in SOURCE_DIRECTORIES:
        directory = ROOT / name
        if directory.is_symlink():
            raise ValueError(f"Source export refuses symlinked directories: {name}")
        if directory.exists():
            sources.extend(sorted(directory.rglob("*")))
    copied = 0
    for source in sources:
        relative = source.relative_to(ROOT)
        if (
            any(
                part in NOISE
                or part.startswith(("._", ".venv", ".env."))
                or part.endswith(".egg-info")
                for part in relative.parts
            )
            or source.suffix in {".pyc", ".pyo", ".log"}
        ):
            continue
        if any(path.is_symlink() for path in (source, *source.parents)):
            raise ValueError(f"Source export refuses symlinks: {relative}")
        if source.is_dir():
            continue
        if not stat.S_ISREG(source.stat().st_mode) or source.stat().st_nlink != 1:
            raise ValueError(f"Source export requires a regular file: {relative}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1
    return copied


def normalized_sdist(path: Path, epoch: int = SOURCE_DATE_EPOCH) -> bytes:
    """The sdist at ``path`` in its reproducible form; its contents are unchanged.

    ``python -m build`` records each file's checkout mtime, the build time for every
    directory and PKG-INFO, the building account's uid, gid and names, filesystem order,
    and the archive's own name and time in the gzip header, so identical sources gave a
    different sdist on every build. Kept: every member's name, type, contents and
    executable bit. Fixed: sorted order, ``epoch`` as every time, owner 0 without names,
    modes 0644/0755, PAX extended headers only where a field needs one, and a gzip
    header without name or time.
    """
    entries: list[tuple[tarfile.TarInfo, bytes | None]] = []
    with tarfile.open(path, "r:gz") as source:
        for member in sorted(source.getmembers(), key=lambda item: item.name):
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"The sdist may hold only files and directories: {member.name}")
            data = None
            if member.isfile():
                handle = source.extractfile(member)
                assert handle is not None
                data = handle.read()
            info = tarfile.TarInfo(member.name)
            info.type = member.type
            info.mode = 0o755 if member.isdir() or member.mode & 0o111 else 0o644
            info.mtime = epoch
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.size = 0 if data is None else len(data)
            entries.append((info, data))
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0, compresslevel=9) as packed:
        with tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for info, data in entries:
                archive.addfile(info, None if data is None else io.BytesIO(data))
    return buffer.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New build directory outside the checkout"
    )
    args = parser.parse_args(argv)
    output = args.output.expanduser().absolute()
    if output.resolve() == ROOT or output.resolve().is_relative_to(ROOT):
        parser.error("--output must be outside the checkout")
    if output.exists() or any(path.is_symlink() for path in (output, *output.parents)):
        parser.error("--output must be new and may not traverse a symlink")
    output.mkdir(parents=True, mode=0o755)
    source = output / "harness"
    count = clean_source(source)
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    epoch = int(environment.setdefault("SOURCE_DATE_EPOCH", str(SOURCE_DATE_EPOCH)))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "build",
            "--no-isolation",
            "--sdist",
            "--wheel",
            "--outdir",
            str(source / "dist"),
        ],
        cwd=source,
        env=environment,
        check=True,
    )
    for sdist in (source / "dist").glob("*.tar.gz"):
        sdist.write_bytes(normalized_sdist(sdist, epoch))
    artifacts = sorted((source / "dist").iterdir())
    sums = "".join(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  dist/{path.name}\n"
        for path in artifacts
        if path.is_file()
    )
    (source / "SHA256SUMS").write_text(sums, encoding="utf-8")
    # Build caches are disposable, not source or release evidence.
    for path in (source / "build", source / "harness.egg-info"):
        if path.exists():
            shutil.rmtree(path)
    print(f"Exported {count} source files to {source}")
    print("Built local artifacts and SHA256SUMS. No production release is implied.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
