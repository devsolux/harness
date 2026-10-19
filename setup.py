"""Bundle read-only, hash-verified research assets in wheels without source duplication."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath

from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithAssets(build_py):
    def run(self):
        super().run()
        root = Path(__file__).resolve().parent
        manifest = root / "dependencies/ASSETS.json"
        assets = json.loads(manifest.read_text(encoding="utf-8"))
        for relative, digest in sorted(assets.items()):
            parts = PurePosixPath(relative).parts
            if (
                not parts
                or parts[0] != "third_party"
                or ".." in parts
                or "\\" in relative
                or PurePosixPath(relative).as_posix() != relative
            ):
                raise ValueError(f"Invalid bundled asset path: {relative}")
            source = root / relative
            if any(path.is_symlink() for path in (source, *source.parents)):
                raise ValueError(f"Invalid bundled asset path: {relative}")
            if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Bundled asset differs from provenance record: {relative}")
            destination = Path(self.build_lib) / "harness/_assets" / relative
            self.mkpath(str(destination.parent))
            self.copy_file(str(source), str(destination))
        for name in ("ASSETS.json", "PINNED.md", "README.md"):
            destination = Path(self.build_lib) / "harness/_assets/dependencies" / name
            self.mkpath(str(destination.parent))
            self.copy_file(str(root / "dependencies" / name), str(destination))
        notice = Path(self.build_lib) / "harness/_assets/third_party/README.md"
        self.mkpath(str(notice.parent))
        self.copy_file(str(root / "third_party/README.md"), str(notice))


setup(cmdclass={"build_py": BuildWithAssets})
