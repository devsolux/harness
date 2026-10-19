#!/usr/bin/env python3
"""Verify wheel resources and execute an installed wheel outside all source trees."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path, PurePosixPath

REMOVED = {
    "scripts/check_setup.py",
    "scripts/setup_benchmark.py",
    "scripts/render_readme_typing.py",
    "harness/cli/demo.py",
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        checked(key not in result, "Duplicate asset manifest key")
        result[key] = value
    return result


def checked(result: bool, message: str) -> None:
    if not result:
        raise ValueError(message)


def wheel_payload(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        checked(
            sum(item.file_size for item in archive.infolist()) <= 64 * 1024 * 1024,
            "Wheel exceeds this release's 64 MiB expanded size bound",
        )
        for item in archive.infolist():
            relative = PurePosixPath(item.filename)
            mode = item.external_attr >> 16
            checked(
                not relative.is_absolute()
                and ".." not in relative.parts
                and "\\" not in item.filename
                and relative.as_posix() == item.filename.rstrip("/")
                and relative.parts[0] in {"harness", "harness-1.0.0.dist-info"}
                and stat.S_IFMT(mode) in {0, stat.S_IFREG, stat.S_IFDIR}
                and not mode & 0o7000,
                "Unsafe or unexpected wheel member",
            )
        checked(archive.testzip() is None, "Wheel ZIP integrity failed")
        checked(len(archive.namelist()) == len(set(archive.namelist())), "Duplicate wheel members")
        payload = {name: archive.read(name) for name in archive.namelist()}
    checked("harness/cli/demo.py" not in payload, "Removed CLI leaked into the wheel")
    checked(
        not any("__pycache__" in name or name.endswith(".pyc") for name in payload),
        "Cache files leaked into the wheel",
    )
    expected_path = Path(__file__).resolve().parents[1] / "dependencies/ASSETS.json"
    expected = json.loads(expected_path.read_bytes(), object_pairs_hook=unique_object)
    checked(
        isinstance(expected, dict) and len(expected) == 47,
        "Reviewed Harness inventory must contain exactly 47 assets",
    )
    manifest = json.loads(
        payload["harness/_assets/dependencies/ASSETS.json"], object_pairs_hook=unique_object
    )
    checked(manifest == expected, "Wheel asset inventory differs from reviewed source")
    for relative, digest in manifest.items():
        relative_path = PurePosixPath(relative)
        checked(
            relative_path.parts[0] == "third_party"
            and ".." not in relative_path.parts
            and "\\" not in relative
            and relative_path.as_posix() == relative
            and isinstance(digest, str)
            and len(digest) == 64
            and set(digest) <= set("0123456789abcdef"),
            "Invalid asset manifest entry",
        )
        checked(
            hashlib.sha256(payload["harness/_assets/" + relative]).hexdigest() == digest,
            f"Incorrect wheel asset: {relative}",
        )
    checked("harness/_assets/third_party/README.md" in payload, "Research notice missing")
    metadata = payload["harness-1.0.0.dist-info/METADATA"].decode()
    checked("Version: 1.0.0\n" in metadata, "Wrong wheel version")
    checked("Requires-Python: <3.13,>=3.12\n" in metadata, "Unexpected Python support metadata")
    checked(any(name.endswith("/licenses/LICENSE") for name in payload), "Root license missing")
    entries = payload["harness-1.0.0.dist-info/entry_points.txt"].decode()
    checked("harness = harness.project.cli:main" in entries, "Canonical CLI missing")
    for module in ("gateway", "native", "redaction", "runner", "promotion", "state"):
        checked(f"harness/project/{module}.py" in payload, f"Product module missing: {module}")
    checked(
        not any(name.startswith(("tests/", "harness/tests")) for name in payload),
        "Test support code leaked into the wheel",
    )
    checked("harness-demo" not in entries, "Removed public alias remains")
    return payload


def verify(wheel: Path, sdist: Path, *, rebuild: bool) -> dict:
    payload = wheel_payload(wheel)
    report: dict = {
        "version": "1.0.0",
        "wheel_resource_integrity": "passed",
        "release_ready": False,
        "native_model_execution": "not_exercised_by_distribution_verification",
    }
    with tempfile.TemporaryDirectory(prefix="harness-install-check-") as temporary:
        work = Path(temporary)
        with tarfile.open(sdist) as archive:
            members = archive.getmembers()
            names = {member.name for member in members}
            checked(len(names) == len(members), "Duplicate sdist members")
            checked(
                sum(member.size for member in members) <= 64 * 1024 * 1024,
                "Sdist exceeds this release's 64 MiB expanded size bound",
            )
            for member in members:
                path = PurePosixPath(member.name)
                checked(
                    not path.is_absolute()
                    and ".." not in path.parts
                    and "\\" not in member.name
                    and path.as_posix() == member.name.rstrip("/")
                    and path.parts[0] == "harness-1.0.0"
                    and not member.mode & 0o7000
                    and (member.isdir() or member.isfile()),
                    "Unsafe sdist entry",
                )
            prefix = "harness-1.0.0/"
            for name in REMOVED:
                checked(prefix + name not in names, f"Removed wrapper in sdist: {name}")
            for name in (
                "pyproject.toml",
                "setup.py",
                "LICENSE",
                "NOTICE",
                "README.md",
                ".claude-plugin/marketplace.json",
                ".agents/plugins/marketplace.json",
                "plugins/harness/plugin.json",
                "tests/test_workflow.py",
                "dependencies/ASSETS.json",
                "docs/RELEASE.md",
            ):
                checked(prefix + name in names, f"Required sdist source missing: {name}")
            archive.extractall(work / "sdist", filter="data")
        report["sdist_membership"] = "passed"
        if rebuild:
            environment = dict(os.environ)
            environment.pop("PYTHONPATH", None)
            environment.setdefault("SOURCE_DATE_EPOCH", "1792368000")
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "build",
                    "--no-isolation",
                    "--wheel",
                    "--outdir",
                    str(work / "rebuilt"),
                ],
                cwd=work / "sdist/harness-1.0.0",
                env=environment,
                text=True,
                capture_output=True,
                timeout=120,
            )
            checked(
                result.returncode == 0,
                "Rebuild from sdist failed:\n" + result.stdout + result.stderr,
            )
            rebuilt = work / "rebuilt/harness-1.0.0-py3-none-any.whl"
            checked(payload == wheel_payload(rebuilt), "Rebuilt wheel payload differs")
            report["sdist_rebuild_payload"] = "identical"
            report["sdist_rebuild_wheel_sha256_identical"] = (
                wheel.read_bytes() == rebuilt.read_bytes()
            )
        installation = work / "installed"
        venv.EnvBuilder(with_pip=True).create(installation)
        python = installation / "bin/python"
        command = installation / "bin/harness"
        outside = work / "unrelated-project"
        outside.mkdir()
        marker = outside / ".env"
        marker.write_text(
            "HARNESS_DOTENV_SENTINEL=must-not-load\nHARNESS_RUNS_DIR=relative-secret-path\n"
        )
        environment = {
            "PATH": str(installation / "bin") + ":/usr/bin:/bin",
            "HOME": str(work / "clean-home"),
            "XDG_DATA_HOME": str(work / "xdg-data"),
            "XDG_STATE_HOME": str(work / "xdg-state"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        }
        environment_home = Path(environment["HOME"])
        environment_home.mkdir()

        def execute(argv: list[str], *, status: int = 0) -> dict:
            result = subprocess.run(
                argv, cwd=outside, env=environment, capture_output=True, text=True, timeout=120
            )
            checked(
                result.returncode == status,
                f"Installed command failed ({result.returncode}): {argv[1:]}\n{result.stdout}{result.stderr}",
            )
            return json.loads(result.stdout)

        installed = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
            cwd=outside,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        checked(
            installed.returncode == 0,
            "Wheel install failed:\n" + installed.stdout + installed.stderr,
        )
        report["installed_version"] = execute([str(command), "--version", "--json"])
        inspect_code = (
            "import hashlib,json,os; before=dict(os.environ); "
            "from harness import config,__version__; "
            "assert dict(os.environ)==before; "
            "assert 'HARNESS_DOTENV_SENTINEL' not in os.environ; "
            "manifest=json.loads((config.ASSETS/'dependencies/ASSETS.json').read_text()); "
            "assert len(manifest)==47 and all(hashlib.sha256((config.ASSETS/p).read_bytes()).hexdigest()==h for p,h in manifest.items()); "
            "assert '_assets' in str(config.ASSETS); "
            "print(json.dumps({'assets_verified':len(manifest),'import_environment_unchanged':True,'cwd_dotenv_ignored':True}))"
        )
        report["installed_resources"] = execute([str(python), "-I", "-c", inspect_code])
        doctor = subprocess.run(
            [str(command), "doctor", "--json"],
            cwd=outside,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        checked(doctor.returncode in (3, 5), "This build must report native release blockers")
        diagnosis = json.loads(doctor.stdout)
        checked(
            diagnosis["release_ready"] is False
            and diagnosis["native_execution_implemented"] is True
            and diagnosis["native_execution_enabled"] is False,
            "Doctor must report the implemented native path as not enabled without a host CLI",
        )
        report["doctor"] = {"exit_code": doctor.returncode, "result": diagnosis}
        for mode in ("parallel", "sequential"):
            result = execute([str(command), "demo", "--mode", mode, "--k", "1", "--json"])
            checked(
                result["tasks_completed"] == 2
                and result["tasks_failed"] == 0
                and result["model_calls"] == 0
                and result["project_writes"] == 0,
                "Installed deterministic demo contract failed",
            )
            report["demo_" + mode] = result
        checked(
            list(outside.iterdir()) == [marker], "Installed CLI wrote into the invoking project"
        )
        checked(
            not Path(environment["XDG_STATE_HOME"]).exists(), "Read-only commands created state"
        )
        report["outside_checkout_install"] = "passed"
        report["invoking_project_unchanged"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--sdist", required=True, type=Path)
    parser.add_argument("--rebuild-sdist", action="store_true")
    args = parser.parse_args(argv)
    report = verify(args.wheel.resolve(), args.sdist.resolve(), rebuild=args.rebuild_sdist)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
