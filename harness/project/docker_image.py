"""The Linux workspace image: its definition, the Harness it contains and its build.

The image installs exactly one Harness wheel. ``make docker-build`` uses the wheel that
``make dist`` built from the clean export; ``harness-docker build`` rebuilds that wheel
from the installed distribution after checking every file against the installer's
RECORD, so a user without a checkout builds the image from the Harness they installed.
Both label the image with the content digest of the wheel's ``harness`` package, and
``harness-docker`` refuses an image whose label differs from the Harness that runs it,
so an upgrade never keeps running the previous version in the container.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import importlib.metadata
import json
import shlex
import subprocess
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from .. import __version__
from .errors import HarnessError

DOCKERFILE = "harness/project/Dockerfile"
DIST_INFO = f"harness-{__version__}.dist-info"
WHEEL = f"harness-{__version__}-py3-none-any.whl"
DIGEST_LABEL = "harness.content-digest"
VERSION_LABEL = "org.opencontainers.image.version"
# The dist-info files the wheel itself carries. Installers add their own (INSTALLER,
# REQUESTED, direct_url.json, uv_cache.json, a rewritten RECORD) and console scripts
# outside site-packages; none of them enters the rebuilt wheel.
WHEEL_METADATA = ("METADATA", "WHEEL", "entry_points.txt", "top_level.txt")
REQUIRED = frozenset(
    {
        "harness/__init__.py",
        DOCKERFILE,
        f"{DIST_INFO}/METADATA",
        f"{DIST_INFO}/WHEEL",
        f"{DIST_INFO}/entry_points.txt",
    }
)
# A fixed member date makes the rebuilt wheel byte-identical for identical files, so
# Docker's layer cache holds across rebuilds of an unchanged installation.
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_REBUILD = "Build it with `harness-docker build` (or `make docker-build` in a Harness checkout)."


def is_package_file(name: str) -> bool:
    """A file of the ``harness`` package that the wheel ships: every module and this image's
    definition. Caches and hidden files (``__pycache__``, macOS ``._*``) never count."""
    path = PurePosixPath(name)
    if path.parts[:1] != ("harness",) or any(
        part == "__pycache__" or part.startswith(".") for part in path.parts
    ):
        return False
    return path.suffix == ".py" or name == DOCKERFILE


def content_digest(files: Mapping[str, bytes]) -> str:
    """``sha256:`` over the version and each package file's path and SHA-256."""
    lines = [f"version\t{__version__}\n"]
    for name in sorted(files):
        if is_package_file(name):
            lines.append(f"{name}\t{hashlib.sha256(files[name]).hexdigest()}\n")
    return "sha256:" + hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def wheel_digest(wheel: Path) -> str:
    """The content digest of a built wheel; ``make docker-build`` labels the image with it."""
    if wheel.name != WHEEL:
        raise HarnessError(f"Expected the Harness {__version__} wheel {WHEEL}, not {wheel.name}.")
    with zipfile.ZipFile(wheel) as archive:
        files = {info.filename: archive.read(info) for info in archive.infolist() if not info.is_dir()}
    return content_digest(files)


def running_digest(package: Path | None = None) -> str:
    """The content digest of the ``harness`` package this process runs, installed or a
    checkout, read from the files themselves."""
    root = package or Path(__file__).resolve().parents[1]
    files = {}
    for path in root.rglob("*"):
        name = "harness/" + path.relative_to(root).as_posix()
        if is_package_file(name) and path.is_file():
            files[name] = path.read_bytes()
    return content_digest(files)


def _record_hash(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


def _wheel_member(name: str) -> bool:
    return (
        is_package_file(name)
        or name in {f"{DIST_INFO}/{item}" for item in WHEEL_METADATA}
        or name.startswith(f"{DIST_INFO}/licenses/")
    )


def installed_files(
    distribution: importlib.metadata.Distribution | None = None,
) -> dict[str, bytes]:
    """The installed wheel's own files, each checked against the installer's RECORD.

    An editable install or a checkout has no installed package files to rebuild a wheel
    from; it is refused with a pointer to ``make docker-build``.
    """
    try:
        found = distribution or importlib.metadata.distribution("harness")
    except importlib.metadata.PackageNotFoundError as exc:
        raise HarnessError(
            "Harness is not installed as a package here; build the image from the "
            "checkout with `make docker-build`.",
            "unsupported_environment",
        ) from exc
    if found.version != __version__:
        raise HarnessError(
            f"The installed Harness metadata is version {found.version}, but the running "
            f"code is {__version__}; reinstall Harness.",
            "integrity_error",
        )
    # RECORD is read directly: Distribution.files silently drops entries whose file is
    # gone, and a missing module must be refused rather than left out of the image.
    record = found.read_text("RECORD")
    if record is None:
        raise HarnessError(
            "The installed Harness has no RECORD; reinstall it from the wheel.", "integrity_error"
        )
    files: dict[str, bytes] = {}
    for row in csv.reader(record.splitlines()):
        name, recorded = (row + ["", ""])[:2]
        if not _wheel_member(name):
            continue
        mode, _, expected = recorded.partition("=")
        if mode != "sha256" or not expected:
            raise HarnessError(
                f"The installer's RECORD has no SHA-256 for {name}; reinstall Harness.",
                "integrity_error",
            )
        path = Path(str(found.locate_file(name)))
        if path.is_symlink() or not path.is_file():
            raise HarnessError(
                f"The installed file {name} is missing or not a regular file; reinstall Harness.",
                "integrity_error",
            )
        data = path.read_bytes()
        if _record_hash(data) != expected:
            raise HarnessError(
                f"The installed file {name} differs from its RECORD entry; reinstall Harness.",
                "integrity_error",
            )
        files[name] = data
    missing = sorted(REQUIRED - files.keys())
    if missing:
        raise HarnessError(
            "The installed Harness is incomplete or an editable install (missing "
            + ", ".join(missing)
            + "); install the wheel, or build the image from the checkout with "
            "`make docker-build`.",
            "unsupported_environment",
        )
    return files


def write_wheel(files: Mapping[str, bytes], directory: Path) -> Path:
    """A deterministic wheel of ``files`` with a fresh RECORD, dist-info last."""
    record = f"{DIST_INFO}/RECORD"
    names = sorted(files, key=lambda name: (name.startswith(DIST_INFO), name))
    rows = [f"{name},sha256={_record_hash(files[name])},{len(files[name])}" for name in names]
    contents = {**files, record: ("\n".join([*rows, f"{record},,"]) + "\n").encode("utf-8")}
    wheel = directory / WHEEL
    with zipfile.ZipFile(wheel, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in [*names, record]:
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, contents[name])
    return wheel


def stage_context(
    context: Path, distribution: importlib.metadata.Distribution | None = None
) -> str:
    """Write the build context (the verified Dockerfile and the rebuilt wheel at the path
    the Dockerfile copies) into the empty directory ``context``; return its digest."""
    files = installed_files(distribution)
    (context / "dist").mkdir()
    wheel = write_wheel(files, context / "dist")
    (context / "Dockerfile").write_bytes(files[DOCKERFILE])
    return wheel_digest(wheel)


def label_arguments(digest: str) -> list[str]:
    return ["--label", f"{VERSION_LABEL}={__version__}", "--label", f"{DIGEST_LABEL}={digest}"]


def build_command(
    engine: str, image: str, context: Path, digest: str, *, uid: int, gid: int
) -> list[str]:
    """The engine command that builds the runtime image from a staged context."""
    return [
        engine,
        "build",
        "--target",
        "runtime",
        "--build-arg",
        f"HARNESS_VERSION={__version__}",
        "--build-arg",
        f"HARNESS_UID={uid}",
        "--build-arg",
        f"HARNESS_GID={gid}",
        *label_arguments(digest),
        "-t",
        image,
        "-f",
        str(context / "Dockerfile"),
        str(context),
    ]


def image_labels(engine: str, image: str) -> dict[str, str] | None:
    """The image's labels, or None when it is not available locally."""
    try:
        result = subprocess.run(
            [engine, "image", "inspect", "--format", "{{json .Config.Labels}}", image],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        labels = json.loads(result.stdout.strip() or "null")
    except json.JSONDecodeError:
        return {}
    return labels if isinstance(labels, dict) else {}


def check_image(image: str, labels: Mapping[str, str] | None, expected: str) -> None:
    """Refuse an absent image and one that does not contain the running Harness."""
    if labels is None:
        raise HarnessError(
            f"The image {image} is not available locally and is never pulled. {_REBUILD}",
            "unsupported_environment",
        )
    found = labels.get(DIGEST_LABEL)
    if found is None:
        raise HarnessError(
            f"The image {image} does not record which Harness it contains (it was built "
            f"by hand or before this check). {_REBUILD}",
            "unsupported_environment",
        )
    if found != expected:
        raise HarnessError(
            f"The image {image} contains a different Harness ({found}) than this "
            f"harness-docker ({expected}), for example after an upgrade. {_REBUILD}",
            "unsupported_environment",
        )


def main(argv: list[str] | None = None) -> int:
    """``python -m harness.project.docker_image WHEEL``: the label arguments that
    ``make docker-build`` passes to both of its builds."""
    arguments = sys.argv[1:] if argv is None else argv
    if len(arguments) != 1:
        print("usage: python -m harness.project.docker_image WHEEL", file=sys.stderr)
        return 2
    try:
        print(shlex.join(label_arguments(wheel_digest(Path(arguments[0])))))
    except (HarnessError, OSError, zipfile.BadZipFile) as exc:
        print(f"harness.project.docker_image: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
