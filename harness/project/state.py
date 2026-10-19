"""Private, project-scoped records for the product workflow.

The research scheduler owns experimental selection.  This module only records
observations and their identity; a selected or eligible record never authorizes
a project write.  There is deliberately no execution-resume API: cached calls
cannot safely receive a fresh nominal budget.

Records are authenticated against a private local key and bind all candidate
content and evidence.  This detects corruption and edits made outside the state
API.  It is not a security boundary against an attacker already running as the
same operating-system user and able to read that key.  Execution sandboxes must
never receive the state directory.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import HarnessError

SCHEMA_VERSION = 1
RUNTIME_VERSION = "1.0.0"
MAX_RECORD_BYTES = 32 * 1024 * 1024
MAX_SAMPLE_OUTPUT_BYTES = 16 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_ENTRIES = 20_000
_RUN_ID = re.compile(r"r-([a-f0-9]{16})-([a-f0-9]{32})\Z")
_ADOPTION_ID = re.compile(r"a-([a-f0-9]{16})-([a-f0-9]{32})\Z")
_CANDIDATE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")
_SHA256 = re.compile(r"[a-f0-9]{64}\Z")
_EXCERPT_FIELDS = frozenset({"output_excerpt_limit_bytes", "stdout_truncated", "stderr_truncated"})


def canonical_json(value: Any) -> bytes:
    """One unambiguous representation, also rejecting non-finite numbers."""
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise HarnessError(
            "State must contain finite, valid JSON.", code="integrity_error"
        ) from exc


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def bytes_digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def valid_relpath(value: str) -> str:
    """Reject ambiguous paths; never repair an untrusted path into an allowed one."""
    if not isinstance(value, str) or not value:
        raise HarnessError("A nonempty relative path is required.", code="invalid_request")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as exc:
        raise HarnessError("Relative paths must be valid UTF-8.", code="invalid_request") from exc
    if len(encoded) > 4096:
        raise HarnessError("Relative path exceeds the supported length.", code="invalid_request")
    if (
        value != value.strip()
        or "\\" in value
        or ":" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or value.startswith("/")
        or any(part in {"", ".", "..", ".git"} for part in value.split("/"))
        or any(len(part.encode("utf-8")) > 255 for part in value.split("/"))
        or str(PurePosixPath(value)) != value
    ):
        raise HarnessError(f"Unsafe relative path: {value!r}.", code="invalid_request")
    return value


def canonical_project(project: Path | str) -> Path:
    path = Path(project)
    if not path.is_absolute():
        raise HarnessError("Project root must be absolute.", code="invalid_request")
    try:
        resolved = path.resolve(strict=True)
        if resolved != path or not path.is_dir() or path == Path(path.anchor):
            raise HarnessError("Project root must be a canonical directory.")
        descriptor = open_directory(path)
        os.close(descriptor)
    except OSError as exc:
        raise HarnessError(
            "Project root is unavailable or unsafe.", code="invalid_request"
        ) from exc
    return path


def open_directory(path: Path, *, create: bool = False, private: bool = False) -> int:
    """Open each component without following symlinks (Linux baseline)."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise HarnessError(
            "Secure local state requires POSIX no-follow support.", code="unsupported_environment"
        )
    path = Path(path)
    if not path.is_absolute() or any(part == ".." for part in path.parts):
        raise HarnessError("An absolute, normalized directory is required.")
    descriptor = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            try:
                next_descriptor = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
                )
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                    os.fsync(descriptor)
                except FileExistsError:
                    pass
                next_descriptor = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
                )
            os.close(descriptor)
            descriptor = next_descriptor
        info = os.fstat(descriptor)
        if private and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
            raise HarnessError(
                "Harness state directories must be owner-only (0700).", code="integrity_error"
            )
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def open_parent(root_fd: int, relative: str) -> tuple[int, str]:
    """Return a caller-owned parent descriptor anchored to an already opened root."""
    parts = valid_relpath(relative).split("/")
    descriptor = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_descriptor = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor, parts[-1]
    except BaseException:
        os.close(descriptor)
        raise


def _stable_stat(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_mode,
        info.st_nlink,
    )


def read_file_at(
    root_fd: int, relative: str, *, private: bool = False, limit: int = MAX_FILE_BYTES
) -> tuple[bytes, int]:
    if type(limit) is not int or not 0 <= limit <= MAX_FILE_BYTES:
        raise HarnessError("File read limit is outside the supported bound.")
    parent_fd, name = open_parent(root_fd, relative)
    descriptor = None
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise HarnessError(
                f"Regular, unlinked file required: {relative}.", code="integrity_error"
            )
        if before.st_mode & 0o7000 or before.st_size > limit:
            raise HarnessError(
                f"Unsupported file mode or size: {relative}.", code="integrity_error"
            )
        if private and (before.st_uid != os.geteuid() or stat.S_IMODE(before.st_mode) & 0o077):
            raise HarnessError("Harness state files must be owner-only.", code="integrity_error")
        chunks = []
        total = 0
        while chunk := os.read(descriptor, min(1024 * 1024, limit - total + 1)):
            total += len(chunk)
            if total > limit:
                raise HarnessError(
                    f"File exceeds supported size: {relative}.", code="integrity_error"
                )
            chunks.append(chunk)
        after = os.fstat(descriptor)
        current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if _stable_stat(before) != _stable_stat(after) or _stable_stat(after) != _stable_stat(
            current
        ):
            raise HarnessError(f"File changed while being read: {relative}.", code="stale_state")
        return b"".join(chunks), stat.S_IMODE(before.st_mode)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(parent_fd)


def snapshot_project(
    project: Path, paths: Sequence[str], *, files_only: bool = False
) -> dict[str, dict[str, Any]]:
    """Snapshot every approved input, including recursive directory membership.

    Missing paths are recorded explicitly.  Symlinks, hardlinked files, special
    files, traversal, and a tree changing during observation fail closed.
    """
    project = canonical_project(project)
    if isinstance(paths, (str, bytes)):
        raise HarnessError("Snapshot paths must be a sequence of relative paths.")
    roots = sorted({valid_relpath(path) for path in paths})
    result: dict[str, dict[str, Any]] = {}
    file_limit = MAX_FILE_BYTES
    total_limit = None
    if files_only:
        from .run_config import MAX_FILE_BYTES as product_file_limit
        from .run_config import MAX_SOURCE_BYTES

        file_limit = product_file_limit
        total_limit = MAX_SOURCE_BYTES
    captured_bytes = 0
    root_fd = open_directory(project)

    def visit(relative: str) -> None:
        nonlocal captured_bytes
        if relative in result:
            return
        if len(result) >= MAX_SNAPSHOT_ENTRIES:
            raise HarnessError("Approved input tree exceeds the snapshot entry limit.")
        parent_fd = None
        try:
            parent_fd, name = open_parent(root_fd, relative)
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            result[relative] = {"exists": False, "kind": "missing", "sha256": None, "mode": None}
            return
        finally:
            if parent_fd is not None:
                os.close(parent_fd)
        if stat.S_ISREG(info.st_mode):
            remaining = file_limit if total_limit is None else total_limit - captured_bytes
            content, mode = read_file_at(root_fd, relative, limit=min(file_limit, remaining))
            captured_bytes += len(content)
            result[relative] = {
                "exists": True,
                "kind": "file",
                "sha256": bytes_digest(content),
                "mode": mode,
            }
            return
        if files_only and stat.S_ISDIR(info.st_mode):
            raise HarnessError(
                f"An approved file became a directory: {relative}.", code="integrity_error"
            )
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o7000:
            raise HarnessError(
                f"Symlink or special file is outside the approved surface: {relative}.",
                code="integrity_error",
            )
        parent_fd, name = open_parent(root_fd, relative)
        directory_fd = None
        try:
            directory_fd = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd
            )
            before = os.fstat(directory_fd)
            children = sorted(os.listdir(directory_fd))
            result[relative] = {
                "exists": True,
                "kind": "directory",
                "sha256": digest(children),
                "mode": stat.S_IMODE(before.st_mode),
            }
            for child in children:
                visit(valid_relpath(f"{relative}/{child}"))
            after = os.fstat(directory_fd)
            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (
                children != sorted(os.listdir(directory_fd))
                or _stable_stat(before) != _stable_stat(after)
                or _stable_stat(after) != _stable_stat(current)
            ):
                raise HarnessError(
                    f"Directory changed while being read: {relative}.", code="stale_state"
                )
        finally:
            if directory_fd is not None:
                os.close(directory_fd)
            os.close(parent_fd)

    try:
        for relative in roots:
            visit(relative)
    except OSError as exc:
        raise HarnessError(
            "An approved input is unavailable or unsafe.", code="integrity_error"
        ) from exc
    finally:
        os.close(root_fd)
    return dict(sorted(result.items()))


def _parse_json(content: bytes) -> Any:
    if len(content) > MAX_RECORD_BYTES:
        raise HarnessError("State record exceeds its size limit.", code="integrity_error")

    def object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def nonfinite(value: str) -> None:
        raise ValueError("Non-finite JSON number")

    try:
        return json.loads(content, object_pairs_hook=object_pairs, parse_constant=nonfinite)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HarnessError(
            "State contains invalid or ambiguous JSON.", code="integrity_error"
        ) from exc


def _validate_identity(identity: dict[str, Any]) -> None:
    # RunConfig uses the descriptor-safe filesystem helpers in this module.
    # Import lazily so fresh state and the public configuration share one schema.
    from .run_config import (
        MAX_TASK_BYTES,
        NATIVE_EXECUTION,
        NATIVE_SANDBOX,
        OFFLINE_EXECUTION,
        OFFLINE_SANDBOX,
        RunConfig,
    )

    config_fields = set(RunConfig.__dataclass_fields__)
    metadata_fields = {
        "runtime_version",
        "plugin_version",
        "runtime_source_sha256",
        "project_root",
        "project_revision",
        "task_id",
        "task",
        "engine_version",
        "input_scope",
        "sandbox_policy",
        "experience_snapshot",
        "model_execution",
        "native_host",
    }
    if not isinstance(identity, dict) or set(identity) != config_fields | metadata_fields:
        raise HarnessError(
            "Run identity has missing or unsupported fields.", code="integrity_error"
        )
    if type(identity["schema_version"]) is not int or identity["schema_version"] != SCHEMA_VERSION:
        raise HarnessError("Unsupported run identity schema.", code="integrity_error")
    if (
        identity["runtime_version"] != RUNTIME_VERSION
        or identity["plugin_version"] != RUNTIME_VERSION
    ):
        raise HarnessError("Run belongs to a different Harness runtime.", code="integrity_error")
    policies = {
        OFFLINE_EXECUTION: OFFLINE_SANDBOX,
        NATIVE_EXECUTION: NATIVE_SANDBOX,
    }
    if (
        identity["engine_version"] != "method-2"
        or identity["input_scope"] != "exact_files"
        or identity["model_execution"] not in policies
        or identity["sandbox_policy"] != policies.get(identity["model_execution"])
        or identity["experience_snapshot"] is not None
    ):
        raise HarnessError("Unsupported run execution policy.", code="integrity_error")
    native_host = identity["native_host"]
    if identity["model_execution"] == NATIVE_EXECUTION:
        if (
            identity.get("native") is None
            or not isinstance(native_host, dict)
            or set(native_host) != {"executable", "version", "sha256"}
            or not isinstance(native_host["executable"], str)
            or not native_host["executable"].startswith("/")
            or not isinstance(native_host["version"], str)
            or not native_host["version"]
            or len(native_host["version"]) > 256
            or not isinstance(native_host["sha256"], str)
            or not _SHA256.fullmatch(native_host["sha256"])
        ):
            raise HarnessError("Native run identity is incomplete.", code="integrity_error")
    elif native_host is not None:
        raise HarnessError("Offline runs cannot claim a native host.", code="integrity_error")
    RunConfig.parse({name: identity[name] for name in config_fields})
    for key in ("runtime_source_sha256", "project_revision"):
        if not isinstance(identity[key], str) or not _SHA256.fullmatch(identity[key]):
            raise HarnessError(f"Identity {key} must be a SHA-256 digest.", code="integrity_error")
    for key in ("project_root", "task"):
        value = identity[key]
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise HarnessError(f"Identity {key} must be nonempty text.", code="integrity_error")
        try:
            encoded = value.encode("utf-8")
        except UnicodeError as exc:
            raise HarnessError(f"Identity {key} is not UTF-8.", code="integrity_error") from exc
        if len(encoded) > (MAX_TASK_BYTES if key == "task" else 4096):
            raise HarnessError(f"Identity {key} exceeds its size bound.", code="integrity_error")
    project = Path(identity["project_root"])
    if (
        not project.is_absolute()
        or str(project) != identity["project_root"]
        or any(part == ".." for part in project.parts)
        or project == Path(project.anchor)
        or project == Path.home()
    ):
        raise HarnessError("Run project must be a canonical project path.", code="integrity_error")
    if identity["task_id"] != "task-" + bytes_digest(identity["task"].encode("utf-8"))[:16]:
        raise HarnessError("Task identifier does not match task content.", code="integrity_error")
    commands = identity["validation_commands"]
    if len({digest(command) for command in commands}) != len(commands):
        raise HarnessError("Duplicate validation commands do not provide independent evidence.")
    canonical_json(identity)


def _validate_text_tree(
    identity: dict[str, Any],
    tree: dict[str, str],
    *,
    maximum_file_bytes: int,
    maximum_total_bytes: int,
    allow_empty: bool,
) -> None:
    if not isinstance(tree, dict) or len(tree) > 2000 or (not tree and not allow_empty):
        raise HarnessError(
            "Instructions must be a bounded path-to-text mapping.", code="candidate_rejected"
        )
    total = 0
    for path, content in tree.items():
        valid_relpath(path)
        if (
            path not in identity["editable_paths"]
            or not isinstance(content, str)
            or "\0" in content
        ):
            raise HarnessError(
                "Instructions contain an unapproved path or non-text content.",
                code="candidate_rejected",
            )
        try:
            size = len(content.encode("utf-8"))
        except UnicodeError as exc:
            raise HarnessError(
                "Instructions are not valid UTF-8.", code="candidate_rejected"
            ) from exc
        total += size
        if size > maximum_file_bytes or total > maximum_total_bytes:
            raise HarnessError("Instructions exceed their byte limits.", code="candidate_rejected")


def validate_baseline(identity: dict[str, Any], tree: dict[str, str]) -> None:
    """Preserve approved original prose without imposing candidate host structure."""
    from .run_config import MAX_BASELINE_HARNESS_BYTES, MAX_FILE_BYTES

    _validate_text_tree(
        identity,
        tree,
        maximum_file_bytes=MAX_FILE_BYTES,
        maximum_total_bytes=MAX_BASELINE_HARNESS_BYTES,
        allow_empty=True,
    )


def validate_tree(identity: dict[str, Any], tree: dict[str, str]) -> None:
    """Apply the same bounded host-surface contract as the project adapter."""
    from ..core import tree as harness_tree
    from .project_adapter import ProjectSubstrate
    from .run_config import MAX_HARNESS_BYTES

    _validate_text_tree(
        identity,
        tree,
        maximum_file_bytes=MAX_HARNESS_BYTES,
        maximum_total_bytes=MAX_HARNESS_BYTES,
        allow_empty=False,
    )
    try:
        harness_tree.validate(
            ProjectSubstrate(identity["target_host"]).surface(),
            tree,
            allow_subagents=False,
            reserved_scripts=frozenset(),
        )
    except ValueError as exc:
        raise HarnessError(str(exc), code="candidate_rejected") from exc


def evaluate_evidence(identity: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """Calculate eligibility from observed, comparable checks, never a model's score."""
    _validate_identity(identity)
    if (
        not isinstance(evidence, dict)
        or not {"baseline", "candidate", "baseline_run_complete", "candidate_run_complete"}
        <= evidence.keys()
    ):
        raise HarnessError(
            "Candidate lacks complete validation evidence.", code="candidate_rejected"
        )
    allowed = {
        "baseline",
        "candidate",
        "candidate_run_complete",
        "baseline_run_complete",
        "comparison",
        "eligible",
        "reason",
        "artifacts",
        "provenance",
    }
    if set(evidence) - allowed:
        raise HarnessError("Unsupported evidence fields.", code="integrity_error")
    commands = identity["validation_commands"]
    outcomes = {}
    variable = False
    sample_interrupted = False
    repetitions = identity["validation_repetitions"]
    for label in ("baseline", "candidate"):
        rows = evidence[label]
        if not isinstance(rows, list) or len(rows) != len(commands):
            raise HarnessError(
                "Baseline and candidate must observe the same approved checks.",
                code="candidate_rejected",
            )
        passed = []
        for command, row in zip(commands, rows, strict=True):
            if (
                not isinstance(row, dict)
                or row.get("argv") != command
                or type(row.get("returncode")) is not int
                or type(row.get("timed_out")) is not bool
                or set(row)
                - {
                    "argv",
                    "returncode",
                    "timed_out",
                    "stdout",
                    "stderr",
                    "wall_seconds",
                    "error",
                    "samples",
                }
            ):
                raise HarnessError(
                    "Malformed or mismatched check evidence.", code="candidate_rejected"
                )
            if not isinstance(row.get("error", ""), str):
                raise HarnessError("Check errors must be text.", code="candidate_rejected")
            samples = row.get("samples")
            if not isinstance(samples, list) or len(samples) != repetitions:
                raise HarnessError(
                    "Required repeated validation samples are missing.",
                    code="candidate_rejected",
                )
            for sample in samples:
                if (
                    not isinstance(sample, dict)
                    or type(sample.get("returncode")) is not int
                    or type(sample.get("timed_out")) is not bool
                    or not isinstance(sample.get("error", ""), str)
                    or set(sample)
                    - {"returncode", "timed_out", "error", "stdout", "stderr", "wall_seconds"}
                    - _EXCERPT_FIELDS
                ):
                    raise HarnessError("Malformed validation sample.", code="candidate_rejected")
                excerpt_fields = _EXCERPT_FIELDS.intersection(sample)
                if excerpt_fields:
                    if (
                        excerpt_fields != _EXCERPT_FIELDS
                        or type(sample["output_excerpt_limit_bytes"]) is not int
                        or sample["output_excerpt_limit_bytes"] != MAX_SAMPLE_OUTPUT_BYTES
                    ):
                        raise HarnessError(
                            "Malformed output excerpt metadata.", code="candidate_rejected"
                        )
                    for stream in ("stdout", "stderr"):
                        if (
                            not isinstance(sample.get(stream), str)
                            or type(sample[stream + "_truncated"]) is not bool
                        ):
                            raise HarnessError(
                                "Malformed output excerpt content.", code="candidate_rejected"
                            )
                        try:
                            excerpt_size = len(sample[stream].encode("utf-8"))
                        except UnicodeError as exc:
                            raise HarnessError(
                                "Output excerpts must be valid UTF-8.",
                                code="candidate_rejected",
                            ) from exc
                        if excerpt_size > MAX_SAMPLE_OUTPUT_BYTES // 2:
                            raise HarnessError(
                                "Retained output excerpt exceeds its byte bound.",
                                code="candidate_rejected",
                            )
            sample_returncode = next(
                (sample["returncode"] for sample in samples if sample["returncode"]), 0
            )
            sample_error = next((sample["error"] for sample in samples if sample.get("error")), "")
            if (
                row["returncode"] != sample_returncode
                or row["timed_out"] != any(sample["timed_out"] for sample in samples)
                or row.get("error", "") != sample_error
            ):
                raise HarnessError(
                    "Aggregated validation evidence disagrees with its samples.",
                    code="candidate_rejected",
                )
            sample_passes = {
                sample["returncode"] == 0 and not sample["timed_out"] and not sample.get("error")
                for sample in samples
            }
            variable = variable or len(sample_passes) > 1
            sample_interrupted = sample_interrupted or any(
                sample["returncode"] < 0 or sample["timed_out"] or sample.get("error")
                for sample in samples
            )
            passed.append(row["returncode"] == 0 and not row["timed_out"] and not row.get("error"))
        outcomes[label] = passed
    if type(evidence["candidate_run_complete"]) is not bool:
        raise HarnessError(
            "Completion evidence must be an observed boolean.", code="candidate_rejected"
        )
    if type(evidence["baseline_run_complete"]) is not bool:
        raise HarnessError(
            "Baseline completion evidence must be a boolean.", code="candidate_rejected"
        )
    base, candidate = outcomes["baseline"], outcomes["candidate"]
    complete = evidence["candidate_run_complete"] and evidence["baseline_run_complete"]
    interrupted = sample_interrupted or any(
        row["timed_out"] or row["returncode"] < 0 or row.get("error")
        for label in ("baseline", "candidate")
        for row in evidence[label]
    )
    lost_pass = any(old and not new for old, new in zip(base, candidate, strict=True))
    if variable:
        comparison, reason = (
            "indeterminate",
            "Repeated validation samples have inconsistent pass/fail outcomes.",
        )
    elif not complete or interrupted:
        comparison, reason = "indeterminate", "Execution or validation evidence is incomplete."
    elif lost_pass:
        comparison, reason = "regressed", "A previously passing required check regressed."
    elif all(candidate) and sum(candidate) > sum(base):
        comparison, reason = (
            "improved",
            "All approved checks pass and at least one baseline failure is fixed.",
        )
    elif base == candidate:
        comparison, reason = "unchanged", "No demonstrated improvement over the unchanged baseline."
    else:
        comparison, reason = (
            "indeterminate",
            "Required checks do not establish an eligible improvement.",
        )
    return {
        "comparison": comparison,
        "eligible": comparison == "improved",
        "reason": reason,
        "baseline_passed": sum(base),
        "candidate_passed": sum(candidate),
        "required_checks": len(commands),
    }


class StateStore:
    """Durable external state, with IDs resolving to exactly one project namespace."""

    def __init__(self, root: Path | None = None):
        default = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
        self.root = Path(root or os.environ.get("HARNESS_STATE_DIR", default / "harness"))
        if not self.root.is_absolute() or any(part == ".." for part in self.root.parts):
            raise HarnessError("Harness state root must be an absolute normalized path.")

    def _ensure_dir(self, path: Path, *, create: bool = False) -> None:
        try:
            path.relative_to(self.root)
            descriptor = open_directory(path, create=create, private=True)
            os.close(descriptor)
        except OSError as exc:
            raise HarnessError(
                "Harness state directory is missing or unsafe.", code="integrity_error"
            ) from exc

    def _read_bytes(self, path: Path) -> bytes:
        self._ensure_dir(self.root)
        relative = str(path.relative_to(self.root))
        root_fd = open_directory(self.root, private=True)
        try:
            content, _ = read_file_at(root_fd, relative, private=True)
            if len(content) > MAX_RECORD_BYTES:
                raise HarnessError("State record exceeds its size limit.", code="integrity_error")
            return content
        except OSError as exc:
            raise HarnessError(
                "Required state file is missing or unsafe.", code="integrity_error"
            ) from exc
        finally:
            os.close(root_fd)

    def _write_bytes(
        self, path: Path, content: bytes, *, replace: bool = False, mode: int = 0o400
    ) -> None:
        if len(content) > MAX_RECORD_BYTES:
            raise HarnessError("State record exceeds its size limit.", code="integrity_error")
        self._ensure_dir(path.parent, create=True)
        descriptor = open_directory(path.parent, private=True)
        temporary = f".pending-{uuid.uuid4().hex}"
        file_fd = None
        try:
            file_fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=descriptor,
            )
            remaining = memoryview(content)
            while remaining:
                written = os.write(file_fd, remaining)
                if written <= 0:
                    raise OSError("Incomplete state write")
                remaining = remaining[written:]
            os.fchmod(file_fd, mode)
            os.fsync(file_fd)
            os.close(file_fd)
            file_fd = None
            if replace:
                os.replace(temporary, path.name, src_dir_fd=descriptor, dst_dir_fd=descriptor)
            else:
                os.link(
                    temporary,
                    path.name,
                    src_dir_fd=descriptor,
                    dst_dir_fd=descriptor,
                    follow_symlinks=False,
                )
                os.unlink(temporary, dir_fd=descriptor)
            os.fsync(descriptor)
        finally:
            if file_fd is not None:
                os.close(file_fd)
            try:
                os.unlink(temporary, dir_fd=descriptor)
            except FileNotFoundError:
                pass
            os.close(descriptor)

    def _key(self, *, create: bool = False) -> bytes:
        path = self.root / ".integrity-key"
        if create:
            self._ensure_dir(self.root, create=True)
            try:
                self._write_bytes(path, os.urandom(32), mode=0o600)
            except FileExistsError:
                pass
        key = self._read_bytes(path)
        if len(key) != 32:
            raise HarnessError("Invalid state integrity key.", code="integrity_error")
        return key

    def _write_record(self, path: Path, payload: dict[str, Any], *, replace: bool = False) -> None:
        content = canonical_json(payload)
        envelope = {
            "schema_version": SCHEMA_VERSION,
            "payload": payload,
            "sha256": bytes_digest(content),
            "signature": hmac.new(self._key(create=True), content, hashlib.sha256).hexdigest(),
        }
        self._write_bytes(path, canonical_json(envelope) + b"\n", replace=replace)

    def _read_record(self, path: Path) -> dict[str, Any]:
        record = _parse_json(self._read_bytes(path))
        if (
            not isinstance(record, dict)
            or set(record) != {"schema_version", "payload", "sha256", "signature"}
            or type(record["schema_version"]) is not int
            or record["schema_version"] != SCHEMA_VERSION
            or not isinstance(record["payload"], dict)
        ):
            raise HarnessError("Unsupported or malformed state schema.", code="integrity_error")
        content = canonical_json(record["payload"])
        want = hmac.new(self._key(), content, hashlib.sha256).hexdigest()
        if (
            not isinstance(record["signature"], str)
            or not hmac.compare_digest(want, record["signature"])
            or record["sha256"] != bytes_digest(content)
        ):
            raise HarnessError("State integrity verification failed.", code="integrity_error")
        return record["payload"]

    @staticmethod
    def project_id(project: Path | str) -> str:
        return bytes_digest(str(project).encode("utf-8"))[:16]

    def project_path(self, project_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{16}", project_id):
            raise HarnessError("Invalid project identifier.")
        return self.root / "projects" / project_id

    def run_path(self, run_id: str) -> Path:
        match = _RUN_ID.fullmatch(run_id) if isinstance(run_id, str) else None
        if match is None:
            raise HarnessError("Invalid run identifier.")
        return self.project_path(match[1]) / "runs" / run_id

    def adoption_path(self, adoption_id: str) -> Path:
        match = _ADOPTION_ID.fullmatch(adoption_id) if isinstance(adoption_id, str) else None
        if match is None:
            raise HarnessError("Invalid adoption identifier.")
        return self.project_path(match[1]) / "adoptions" / adoption_id

    def candidate_path(self, run_id: str, candidate_id: str) -> Path:
        if not isinstance(candidate_id, str) or not _CANDIDATE_ID.fullmatch(candidate_id):
            raise HarnessError("Invalid candidate identifier.")
        return self.run_path(run_id) / "candidates" / candidate_id

    def create_run(
        self,
        identity: dict[str, Any],
        baseline: dict[str, str],
        snapshot: dict[str, Any] | None = None,
    ) -> str:
        _validate_identity(identity)
        project = canonical_project(identity["project_root"])
        if self.root == project or self.root.is_relative_to(project):
            raise HarnessError("Harness state must be outside the approved project.")
        validate_baseline(identity, baseline)
        observed = snapshot_project(
            project,
            [*identity["input_paths"], *identity["editable_paths"]],
            files_only=True,
        )
        if snapshot is not None and snapshot != observed:
            raise HarnessError("Project changed before run creation.", code="stale_state")
        for path in identity["editable_paths"]:
            entry = observed[path]
            if entry["exists"]:
                if (
                    entry["kind"] != "file"
                    or path not in baseline
                    or entry["mode"] & 0o111
                    or entry["sha256"] != bytes_digest(baseline[path].encode("utf-8"))
                ):
                    raise HarnessError(
                        "Baseline does not match the approved project instructions.",
                        code="stale_state",
                    )
            elif path in baseline:
                raise HarnessError(
                    "Baseline records a file absent from the project.", code="stale_state"
                )
        project_id = self.project_id(project)
        run_id = f"r-{project_id}-{uuid.uuid4().hex}"
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "created_at": utc_now(),
            "identity": identity,
            "identity_digest": digest(identity),
            "baseline": baseline,
            "snapshot": observed,
        }
        self._validate_snapshot(manifest)
        try:
            self._write_record(self.run_path(run_id) / "manifest.json", manifest)
        except OSError as exc:
            raise HarnessError(
                "Could not persist the immutable run manifest.", code="execution_failed"
            ) from exc
        return run_id

    def load_run(self, run_id: str) -> dict[str, Any]:
        path = self.run_path(run_id)
        self._ensure_dir(path)
        manifest = self._read_record(path / "manifest.json")
        if (
            set(manifest)
            != {
                "schema_version",
                "run_id",
                "created_at",
                "identity",
                "identity_digest",
                "baseline",
                "snapshot",
            }
            or type(manifest["schema_version"]) is not int
            or manifest["schema_version"] != SCHEMA_VERSION
            or manifest["run_id"] != run_id
        ):
            raise HarnessError("Unsupported run manifest.", code="integrity_error")
        _validate_identity(manifest["identity"])
        identity = manifest["identity"]
        project = Path(identity["project_root"])
        project_id = path.parent.parent.name
        if (
            not project.is_absolute()
            or str(project) != identity["project_root"]
            or any(part == ".." for part in project.parts)
            or self.project_id(project) != project_id
            or manifest["identity_digest"] != digest(identity)
            or self.root == project
            or self.root.is_relative_to(project)
        ):
            raise HarnessError(
                "Run identity or project namespace was modified.", code="integrity_error"
            )
        validate_baseline(identity, manifest["baseline"])
        self._validate_snapshot(manifest)
        return manifest

    @staticmethod
    def _validate_snapshot(manifest: dict[str, Any]) -> None:
        snapshot = manifest["snapshot"]
        identity = manifest["identity"]
        roots = set(identity["input_paths"] + identity["editable_paths"])
        if not isinstance(snapshot, dict) or roots != snapshot.keys():
            raise HarnessError(
                "Run snapshot does not match its exact file scope.", code="integrity_error"
            )
        for path, entry in snapshot.items():
            valid_relpath(path)
            if (
                not isinstance(entry, dict)
                or set(entry) != {"exists", "kind", "sha256", "mode"}
                or type(entry["exists"]) is not bool
            ):
                raise HarnessError("Invalid snapshot entry.", code="integrity_error")
            if entry["exists"]:
                if (
                    entry["kind"] != "file"
                    or not isinstance(entry["sha256"], str)
                    or not _SHA256.fullmatch(entry["sha256"])
                    or type(entry["mode"]) is not int
                    or not 0 <= entry["mode"] <= 0o777
                ):
                    raise HarnessError("Invalid existing snapshot entry.", code="integrity_error")
            elif entry != {"exists": False, "kind": "missing", "sha256": None, "mode": None}:
                raise HarnessError("Invalid missing snapshot entry.", code="integrity_error")
        if any(not snapshot[path]["exists"] for path in identity["input_paths"]):
            raise HarnessError(
                "An approved input file is absent from the snapshot.", code="integrity_error"
            )
        # This encoding matches RunConfig.identity, including escaped Unicode paths.
        revision = bytes_digest(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        )
        if identity["project_revision"] != revision:
            raise HarnessError(
                "Project revision does not match its snapshot.", code="integrity_error"
            )
        for path in identity["editable_paths"]:
            entry = snapshot[path]
            content = manifest["baseline"].get(path)
            if entry["exists"] and (
                entry["kind"] != "file"
                or content is None
                or entry["mode"] & 0o111
                or entry["sha256"] != bytes_digest(content.encode("utf-8"))
            ):
                raise HarnessError("Baseline and snapshot disagree.", code="integrity_error")
            if not entry["exists"] and content is not None:
                raise HarnessError("Baseline and snapshot disagree.", code="integrity_error")

    def record_candidate(
        self, run_id: str, candidate_id: str, tree: dict[str, str], evidence: dict[str, Any]
    ) -> dict[str, Any]:
        manifest = self.load_run(run_id)
        validate_tree(manifest["identity"], tree)
        validation = evaluate_evidence(manifest["identity"], evidence)
        if tree == manifest["baseline"]:
            validation.update(eligible=False, reason="Candidate has no instruction changes.")
        self._validate_artifacts(run_id, evidence)
        directory = self.candidate_path(run_id, candidate_id)
        metadata = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "candidate_id": candidate_id,
            "identity_digest": manifest["identity_digest"],
            "tree_digest": digest(tree),
            "evidence_digest": digest(evidence),
            "validation": validation,
        }
        try:
            self._write_bytes(directory / "tree.json", canonical_json(tree) + b"\n")
            self._write_bytes(directory / "evidence.json", canonical_json(evidence) + b"\n")
            self._write_record(directory / "candidate.json", metadata)
        except FileExistsError as exc:
            raise HarnessError(
                "Candidate already exists; immutable evidence cannot be replaced.", code="conflict"
            ) from exc
        except OSError as exc:
            raise HarnessError(
                "Could not persist candidate evidence.", code="execution_failed"
            ) from exc
        return {**metadata, "tree": tree, "evidence": evidence}

    def write_artifact(self, run_id: str, relative: str, content: bytes) -> str:
        """Persist a bounded immutable observed artifact; return its SHA-256."""
        self.load_run(run_id)
        valid_relpath(relative)
        if relative.split("/", 1)[0] in {"manifest.json", "candidates"}:
            raise HarnessError("Artifact path is reserved for authoritative state.")
        if not isinstance(content, bytes):
            raise HarnessError("Observed artifact content must be bytes.")
        try:
            self._write_bytes(self.run_path(run_id) / relative, content)
        except FileExistsError as exc:
            raise HarnessError(
                "Observed artifacts are immutable; use a distinct run or path.", code="conflict"
            ) from exc
        except OSError as exc:
            raise HarnessError(
                "Could not persist observed artifact.", code="execution_failed"
            ) from exc
        return bytes_digest(content)

    def candidate_ids(self, run_id: str) -> list[str]:
        """List only valid, complete candidates without following directory links."""
        self.load_run(run_id)
        directory = self.run_path(run_id) / "candidates"
        try:
            descriptor = open_directory(directory, private=True)
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise HarnessError("Candidate directory is unsafe.", code="integrity_error") from exc
        try:
            names = sorted(os.listdir(descriptor))
        finally:
            os.close(descriptor)
        for name in names:
            self.load_candidate(run_id, name)
        return names

    def _validate_artifacts(self, run_id: str, evidence: dict[str, Any]) -> None:
        artifacts = evidence.get("artifacts", {})
        if not isinstance(artifacts, dict) or len(artifacts) > 256:
            raise HarnessError(
                "Evidence artifacts must be a bounded hash mapping.", code="integrity_error"
            )
        for path, expected in artifacts.items():
            valid_relpath(path)
            if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
                raise HarnessError("Artifact lacks a SHA-256 fingerprint.", code="integrity_error")
            if bytes_digest(self._read_bytes(self.run_path(run_id) / path)) != expected:
                raise HarnessError(
                    "Recorded evidence artifact was modified.", code="integrity_error"
                )

    def load_candidate(self, run_id: str, candidate_id: str) -> dict[str, Any]:
        manifest = self.load_run(run_id)
        directory = self.candidate_path(run_id, candidate_id)
        metadata = self._read_record(directory / "candidate.json")
        if (
            set(metadata)
            != {
                "schema_version",
                "run_id",
                "candidate_id",
                "identity_digest",
                "tree_digest",
                "evidence_digest",
                "validation",
            }
            or type(metadata["schema_version"]) is not int
            or metadata["schema_version"] != SCHEMA_VERSION
            or metadata["run_id"] != run_id
            or metadata["candidate_id"] != candidate_id
            or metadata["identity_digest"] != manifest["identity_digest"]
        ):
            raise HarnessError(
                "Unsupported or mismatched candidate record.", code="integrity_error"
            )
        tree = _parse_json(self._read_bytes(directory / "tree.json"))
        evidence = _parse_json(self._read_bytes(directory / "evidence.json"))
        if (
            digest(tree) != metadata["tree_digest"]
            or digest(evidence) != metadata["evidence_digest"]
        ):
            raise HarnessError(
                "Candidate content or evidence was modified.", code="integrity_error"
            )
        validate_tree(manifest["identity"], tree)
        validation = evaluate_evidence(manifest["identity"], evidence)
        if tree == manifest["baseline"]:
            validation.update(eligible=False, reason="Candidate has no instruction changes.")
        if validation != metadata["validation"]:
            raise HarnessError(
                "Candidate eligibility record is inconsistent.", code="integrity_error"
            )
        self._validate_artifacts(run_id, evidence)
        return {**metadata, "tree": tree, "evidence": evidence}

    @contextmanager
    def lock_project(self, project_id: str) -> Iterator[None]:
        """Serialize Harness transactions; unrelated editors do not honor this lock."""
        if os.name != "posix":
            raise HarnessError(
                "Project transactions require the Linux baseline.", code="unsupported_environment"
            )
        import fcntl

        directory = self.project_path(project_id)
        self._ensure_dir(directory, create=True)
        directory_fd = open_directory(directory, private=True)
        descriptor = None
        try:
            descriptor = os.open(
                "transaction.lock",
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
                dir_fd=directory_fd,
            )
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077
            ):
                raise HarnessError("Unsafe transaction lock file.", code="integrity_error")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise HarnessError(
                    "Another Harness project transaction is active.", code="conflict"
                ) from exc
            yield
        except OSError as exc:
            raise HarnessError("Project transaction lock is unavailable.", code="conflict") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            os.close(directory_fd)
