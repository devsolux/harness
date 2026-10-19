#!/usr/bin/env python3
"""Export a clean source tree and build local, unpublished Harness artifacts.

Run from the pinned development environment. The destination must be new and
outside this checkout. This command never installs, publishes, tags, or deploys.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_FILES = (
    "pyproject.toml",
    "setup.py",
    "MANIFEST.in",
    "README.md",
    "LICENSE",
    "NOTICE",
    "CHANGELOG.md",
    "requirements-dev.txt",
    "requirements-render.txt",
    "Makefile",
    "release-status.json",
    ".gitignore",
    ".gitattributes",
    ".dockerignore",
)
SOURCE_DIRECTORIES = (
    "harness",
    "scripts",
    "tests",
    "third_party",
    "dependencies",
    "docs",
    "examples",
    "plugins",
    ".claude-plugin",
    ".agents",
    ".github",
    "evidence",
    "docker",
)
REMOVED_PATHS = frozenset(
    {
        "scripts/check_setup.py",
        "scripts/setup_benchmark.py",
        "scripts/render_readme_typing.py",
        "harness/cli/demo.py",
    }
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
        "_assets",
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
            relative.as_posix() in REMOVED_PATHS
            or any(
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
        if relative.parts[0] == "dependencies" and len(relative.parts) != 2:
            raise ValueError("Research dependency checkouts must remain outside the source tree")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied += 1
    return copied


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
    environment.setdefault("SOURCE_DATE_EPOCH", "1792368000")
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
