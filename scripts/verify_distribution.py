#!/usr/bin/env python3
"""Verify wheel resources and execute an installed wheel outside all source trees."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import stat
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path, PurePosixPath

import build_release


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
    checked(
        not any("__pycache__" in name or name.endswith(".pyc") for name in payload),
        "Cache files leaked into the wheel",
    )
    metadata = payload["harness-1.0.0.dist-info/METADATA"].decode()
    checked("Version: 1.0.0\n" in metadata, "Wrong wheel version")
    checked("Requires-Python: <3.13,>=3.12\n" in metadata, "Unexpected Python support metadata")
    checked(any(name.endswith("/licenses/LICENSE") for name in payload), "Root license missing")
    entries = payload["harness-1.0.0.dist-info/entry_points.txt"].decode()
    checked("harness = harness.project.cli:main" in entries, "Canonical CLI missing")
    for module in ("gateway", "native", "redaction", "runner", "promotion", "state"):
        checked(f"harness/project/{module}.py" in payload, f"Product module missing: {module}")
    checked("harness/project/Dockerfile" in payload, "Workspace image definition missing")
    checked(
        not any(name.startswith(("tests/", "harness/tests")) for name in payload),
        "Test support code leaked into the wheel",
    )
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
            for name in (
                "pyproject.toml",
                "LICENSE",
                "README.md",
                ".claude-plugin/marketplace.json",
                ".agents/plugins/marketplace.json",
                "plugins/harness/plugin.json",
                "tests/test_workflow.py",
                "docs/RELEASE.md",
            ):
                checked(prefix + name in names, f"Required sdist source missing: {name}")
            # The record of this verification names the sdist's own checksum, so it can
            # only live next to the sdist, never inside it.
            checked(
                prefix + "evidence/distribution.json" not in names,
                "The sdist must not contain its own verification record",
            )
            archive.extractall(work / "sdist", filter="data")
        report["sdist_membership"] = "passed"
        epoch = int(os.environ.get("SOURCE_DATE_EPOCH", build_release.SOURCE_DATE_EPOCH))
        checked(
            build_release.normalized_sdist(sdist, epoch) == sdist.read_bytes(),
            "The sdist is not in its reproducible form (build_release.normalized_sdist)",
        )
        report["sdist_reproducible_form"] = True
        if rebuild:
            environment = dict(os.environ)
            environment.pop("PYTHONPATH", None)
            environment.setdefault("SOURCE_DATE_EPOCH", str(build_release.SOURCE_DATE_EPOCH))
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
            "import json,os; before=dict(os.environ); "
            "from harness import config,__version__; "
            "assert dict(os.environ)==before; "
            "assert 'HARNESS_DOTENV_SENTINEL' not in os.environ; "
            "print(json.dumps({'import_environment_unchanged':True,'cwd_dotenv_ignored':True}))"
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
        # The installed-user image path without a checkout or an engine: the build plan
        # rebuilds the wheel from the RECORD-checked installation, and its label must be
        # the content digest of the wheel being verified.
        plan = subprocess.run(
            [str(installation / "bin/harness-docker"), "--show", "build"],
            cwd=outside,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
        )
        checked(plan.returncode == 0, "harness-docker --show build failed:\n" + plan.stderr)
        argv = shlex.split(plan.stdout)
        # The printed build requests BuildKit, which provides the TARGETARCH it needs.
        checked(argv[:1] == ["DOCKER_BUILDKIT=1"], "harness-docker build must request BuildKit")
        argv = argv[1:]
        expected = subprocess.run(
            [
                str(python),
                "-I",
                "-c",
                "import pathlib,sys; from harness.project import docker_image; "
                "print(docker_image.wheel_digest(pathlib.Path(sys.argv[1])))",
                str(wheel),
            ],
            cwd=outside,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        checked(expected.returncode == 0, "Wheel content digest failed:\n" + expected.stderr)
        digest = expected.stdout.strip()
        checked(
            argv[:4] == ["docker", "build", "--target", "runtime"]
            and f"harness.content-digest={digest}" in argv,
            "harness-docker build would not label the image with this wheel's content digest",
        )
        report["installed_image_build"] = {
            "command": "DOCKER_BUILDKIT=1 docker build --target runtime",
            "content_digest": digest,
            "matches_wheel": True,
        }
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
    parser.add_argument(
        "--evidence",
        type=Path,
        help="Also write the report with the SHA-256 of exactly these artifacts here",
    )
    args = parser.parse_args(argv)
    report = verify(args.wheel.resolve(), args.sdist.resolve(), rebuild=args.rebuild_sdist)
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.evidence is not None:
        # Keyed like SHA256SUMS, which `make check` compares with this record.
        artifacts = {
            f"dist/{path.name}": hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (args.wheel, args.sdist)
        }
        record = {"artifacts": artifacts, **dict(sorted(report.items()))}
        args.evidence.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
