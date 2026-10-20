"""The workspace image's Harness: content digest, RECORD-checked rebuild and image check.

An installation is simulated the way installers lay one out (package files, the wheel's
dist-info, installer-added metadata, console scripts outside site-packages and an
unhashed bytecode entry), read through ``importlib.metadata`` as the wrapper reads the
real one. No container engine runs here.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.metadata
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import __version__
from harness.project import docker_image
from harness.project.errors import HarnessError

ROOT = Path(__file__).resolve().parents[1]
DIST_INFO = docker_image.DIST_INFO
METADATA = {
    f"{DIST_INFO}/METADATA": f"Metadata-Version: 2.4\nName: harness\nVersion: {__version__}\n",
    f"{DIST_INFO}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    f"{DIST_INFO}/entry_points.txt": "[console_scripts]\nharness = harness.project.cli:main\n",
    f"{DIST_INFO}/top_level.txt": "harness\n",
    f"{DIST_INFO}/licenses/LICENSE": "Apache License\n",
}


def _record_hash(data: bytes) -> str:
    return docker_image._record_hash(data)


def package_files() -> dict[str, bytes]:
    """This checkout's package as the wheel ships it, plus the wheel's dist-info."""
    files = {
        "harness/" + path.relative_to(ROOT / "harness").as_posix(): path.read_bytes()
        for path in sorted((ROOT / "harness").rglob("*"))
        if path.is_file()
        and docker_image.is_package_file("harness/" + path.relative_to(ROOT / "harness").as_posix())
    }
    files.update({name: text.encode() for name, text in METADATA.items()})
    return files


class InstalledHarness:
    """A site-packages directory holding ``files`` with an installer-written RECORD."""

    def __init__(self, root: Path, files: dict[str, bytes]):
        self.site = root / "lib" / "python3.12" / "site-packages"
        rows = []
        for name, data in files.items():
            path = self.site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            rows.append(f"{name},sha256={_record_hash(data)},{len(data)}")
        extras = {
            f"{DIST_INFO}/INSTALLER": b"uv\n",
            f"{DIST_INFO}/REQUESTED": b"",
            f"{DIST_INFO}/direct_url.json": b'{"url": "file:///tmp/harness.whl"}\n',
            f"{DIST_INFO}/uv_cache.json": b"{}\n",
        }
        for name, data in extras.items():
            (self.site / name).write_bytes(data)
            rows.append(f"{name},sha256={_record_hash(data)},{len(data)}")
        rows.append("../../../bin/harness,sha256=Uf7FxfESib8axbDQ1O6mmnOT0U90PBcoPlFfzgdFczA,341")
        rows.append("harness/__pycache__/__init__.cpython-312.pyc,,")
        rows.append(f"{DIST_INFO}/RECORD,,")
        (self.site / DIST_INFO / "RECORD").write_text("\n".join(rows) + "\n")

    @property
    def distribution(self) -> importlib.metadata.Distribution:
        return importlib.metadata.PathDistribution(self.site / DIST_INFO)


class DockerImageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.files = package_files()
        self.installed = InstalledHarness(self.root / "install", self.files)

    def original_wheel(self) -> Path:
        """The wheel as a build backend would write it: other order, its own RECORD."""
        directory = self.root / "original"
        directory.mkdir()
        wheel = directory / docker_image.WHEEL
        record = f"{DIST_INFO}/RECORD"
        rows = [f"{name},sha256={_record_hash(data)},{len(data)}" for name, data in self.files.items()]
        with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_STORED) as archive:
            for name in reversed(list(self.files)):
                archive.writestr(name, self.files[name])
            archive.writestr(record, "\n".join([*rows, f"{record},,"]) + "\n")
        return wheel

    def test_rebuilt_wheel_carries_exactly_the_installed_wheel_and_its_digest(self):
        files = docker_image.installed_files(self.installed.distribution)
        # Installer metadata, console scripts, bytecode and RECORD never enter the rebuild.
        self.assertEqual(files, self.files)
        first = self.root / "first"
        second = self.root / "second"
        first.mkdir()
        second.mkdir()
        rebuilt = docker_image.write_wheel(files, first)
        self.assertEqual(rebuilt.read_bytes(), docker_image.write_wheel(files, second).read_bytes())
        with zipfile.ZipFile(rebuilt) as archive:
            names = archive.namelist()
            record = archive.read(f"{DIST_INFO}/RECORD").decode()
            payload = {name: archive.read(name) for name in names if not name.endswith("/RECORD")}
        self.assertEqual(payload, self.files)
        self.assertEqual(names[-1], f"{DIST_INFO}/RECORD")
        for name, data in self.files.items():
            self.assertIn(f"{name},sha256={_record_hash(data)},{len(data)}\n", record)
        for added in ("INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json"):
            self.assertNotIn(added, record)
        digest = docker_image.wheel_digest(rebuilt)
        self.assertRegex(digest, r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(digest, docker_image.wheel_digest(self.original_wheel()))
        self.assertEqual(digest, docker_image.running_digest(self.installed.site / "harness"))
        self.assertEqual(digest, docker_image.running_digest())

    def test_rebuilt_wheel_installs_with_pip(self):
        directory = self.root / "rebuilt"
        directory.mkdir()
        wheel = docker_image.write_wheel(self.files, directory)
        target = self.root / "target"
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--no-index", "--no-deps", "--quiet",
             "--target", str(target), str(wheel)],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
        )
        if result.returncode != 0 and "No module named pip" in result.stderr:
            self.skipTest("pip is not available in this interpreter")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (target / "harness/project/Dockerfile").read_bytes(),
            (ROOT / "harness/project/Dockerfile").read_bytes(),
        )
        self.assertEqual(
            docker_image.running_digest(target / "harness"), docker_image.wheel_digest(wheel)
        )

    def test_stage_context_puts_the_wheel_where_the_dockerfile_copies_it(self):
        context = self.root / "context"
        context.mkdir()
        digest = docker_image.stage_context(context, self.installed.distribution)
        self.assertEqual(sorted(p.relative_to(context).as_posix() for p in context.rglob("*")),
                         ["Dockerfile", "dist", f"dist/{docker_image.WHEEL}"])
        dockerfile = (context / "Dockerfile").read_text(encoding="utf-8")
        self.assertEqual(dockerfile, (ROOT / "harness/project/Dockerfile").read_text("utf-8"))
        self.assertIn("COPY dist/harness-${HARNESS_VERSION}-py3-none-any.whl /tmp/", dockerfile)
        self.assertEqual(digest, docker_image.wheel_digest(context / "dist" / docker_image.WHEEL))
        command = docker_image.build_command("docker", "harness:test", context, digest, uid=501, gid=20)
        self.assertEqual(command[:4], ["docker", "build", "--target", "runtime"])
        self.assertIn(f"HARNESS_VERSION={__version__}", command)
        self.assertIn("HARNESS_UID=501", command)
        self.assertIn("HARNESS_GID=20", command)
        self.assertIn(f"{docker_image.DIGEST_LABEL}={digest}", command)
        self.assertIn(f"{docker_image.VERSION_LABEL}={__version__}", command)
        self.assertEqual(command[-5:], ["-t", "harness:test", "-f", str(context / "Dockerfile"), str(context)])
        self.assertFalse(any("privileged" in token or token.startswith("--pull") for token in command))

    def test_a_changed_missing_unhashed_or_linked_installed_file_is_refused(self):
        module = self.installed.site / "harness/project/runner.py"
        original = module.read_bytes()
        module.write_bytes(original + b"\n# edited after installation\n")
        with self.assertRaisesRegex(HarnessError, "differs from its RECORD") as context:
            docker_image.installed_files(self.installed.distribution)
        self.assertEqual(context.exception.code, "integrity_error")
        module.write_bytes(original)
        module.rename(module.with_suffix(".moved"))
        with self.assertRaisesRegex(HarnessError, "missing or not a regular file"):
            docker_image.installed_files(self.installed.distribution)
        module.with_suffix(".moved").rename(module)
        module.unlink()
        module.symlink_to(ROOT / "harness/project/runner.py")
        with self.assertRaisesRegex(HarnessError, "missing or not a regular file"):
            docker_image.installed_files(self.installed.distribution)
        module.unlink()
        module.write_bytes(original)
        record = self.installed.site / DIST_INFO / "RECORD"
        rows = record.read_text().splitlines()
        record.write_text(
            "\n".join("harness/project/runner.py,," if row.startswith("harness/project/runner.py,")
                      else row for row in rows) + "\n"
        )
        with self.assertRaisesRegex(HarnessError, "no SHA-256 for harness/project/runner.py"):
            docker_image.installed_files(self.installed.distribution)

    def test_editable_foreign_or_missing_installations_are_refused(self):
        editable = self.root / "editable" / "site"
        info = editable / DIST_INFO
        info.mkdir(parents=True)
        for name, text in METADATA.items():
            (editable / name).parent.mkdir(parents=True, exist_ok=True)
            (editable / name).write_text(text)
        (editable / "__editable__.harness-1.0.0.pth").write_text(str(ROOT) + "\n")
        rows = [f"{name},sha256={_record_hash(text.encode())},{len(text)}" for name, text in METADATA.items()]
        rows += ["__editable__.harness-1.0.0.pth,,", f"{DIST_INFO}/RECORD,,"]
        (info / "RECORD").write_text("\n".join(rows) + "\n")
        with self.assertRaises(HarnessError) as context:
            docker_image.installed_files(importlib.metadata.PathDistribution(info))
        self.assertEqual(context.exception.code, "unsupported_environment")
        self.assertIn("editable install", str(context.exception))
        self.assertIn("make docker-build", str(context.exception))
        (info / "METADATA").write_text("Metadata-Version: 2.4\nName: harness\nVersion: 0.9.0\n")
        with self.assertRaisesRegex(HarnessError, "version 0.9.0") as context:
            docker_image.installed_files(importlib.metadata.PathDistribution(info))
        self.assertEqual(context.exception.code, "integrity_error")
        missing = importlib.metadata.PackageNotFoundError("harness")
        with patch.object(docker_image.importlib.metadata, "distribution", side_effect=missing):
            with self.assertRaisesRegex(HarnessError, "not installed as a package"):
                docker_image.installed_files()

    def test_the_digest_covers_the_modules_and_the_dockerfile_only(self):
        digest = docker_image.content_digest(self.files)
        noise = {
            **self.files,
            "harness/__pycache__/cli.cpython-312.pyc": b"bytecode",
            "harness/project/._cli.py": b"AppleDouble",
            "harness/NOTES.txt": b"not shipped",
            f"{DIST_INFO}/INSTALLER": b"pip\n",
        }
        self.assertEqual(docker_image.content_digest(noise), digest)
        for name in ("harness/project/runner.py", docker_image.DOCKERFILE):
            changed = {**self.files, name: self.files[name] + b"\n"}
            self.assertNotEqual(docker_image.content_digest(changed), digest, name)
        removed = {name: data for name, data in self.files.items() if name != "harness/demo.py"}
        self.assertNotEqual(docker_image.content_digest(removed), digest)

    def test_check_image_refuses_absent_unlabelled_and_other_harness_images(self):
        expected = "sha256:" + "a" * 64
        cases = (
            (None, "is not available locally and is never pulled"),
            ({}, "does not record which Harness it contains"),
            ({docker_image.DIGEST_LABEL: "sha256:" + "b" * 64}, "contains a different Harness"),
        )
        for labels, message in cases:
            with self.assertRaises(HarnessError) as context:
                docker_image.check_image("harness:1.0.0", labels, expected)
            self.assertEqual(context.exception.code, "unsupported_environment")
            self.assertIn(message, str(context.exception))
            self.assertIn("harness-docker build", str(context.exception))
        docker_image.check_image("harness:1.0.0", {docker_image.DIGEST_LABEL: expected}, expected)

    def test_image_labels_reads_the_engine_inspection(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, '{"harness.content-digest":"sha256:x"}\n', "")

        with patch.object(docker_image.subprocess, "run", side_effect=run):
            self.assertEqual(docker_image.image_labels("docker", "harness:1.0.0"),
                             {"harness.content-digest": "sha256:x"})
        self.assertEqual(
            calls[0], ["docker", "image", "inspect", "--format", "{{json .Config.Labels}}", "harness:1.0.0"]
        )
        for result, expected in (
            (subprocess.CompletedProcess([], 1, "", "No such image"), None),
            (subprocess.CompletedProcess([], 0, "null\n", ""), {}),
            (subprocess.CompletedProcess([], 0, "not json", ""), {}),
        ):
            with patch.object(docker_image.subprocess, "run", return_value=result):
                self.assertEqual(docker_image.image_labels("docker", "harness:1.0.0"), expected)
        with patch.object(docker_image.subprocess, "run", side_effect=OSError("no engine")):
            self.assertIsNone(docker_image.image_labels("docker", "harness:1.0.0"))

    def test_module_main_prints_the_makefile_label_arguments(self):
        wheel = self.original_wheel()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(docker_image.main([str(wheel)]), 0)
        digest = docker_image.wheel_digest(wheel)
        self.assertEqual(
            output.getvalue(),
            f"--label {docker_image.VERSION_LABEL}={__version__} "
            f"--label {docker_image.DIGEST_LABEL}={digest}\n",
        )
        renamed = self.root / "other.whl"
        shutil.copy(wheel, renamed)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(docker_image.main([str(renamed)]), 1)
            self.assertEqual(docker_image.main([]), 2)
        self.assertIn(f"Expected the Harness {__version__} wheel", errors.getvalue())

    def test_the_package_ships_the_image_definition(self):
        self.assertTrue(docker_image.is_package_file(docker_image.DOCKERFILE))
        self.assertTrue((ROOT / docker_image.DOCKERFILE).is_file())
        self.assertEqual(
            hashlib.sha256(self.files[docker_image.DOCKERFILE]).digest(),
            hashlib.sha256((ROOT / "harness/project/Dockerfile").read_bytes()).digest(),
        )


if __name__ == "__main__":
    unittest.main()
