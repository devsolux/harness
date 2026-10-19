"""Diff-bound adoption, durable compensation, and conservative rollback.

The caller must obtain ``approval`` by displaying :func:`preview` and reading
the exact digest from the human's controlling terminal.  Selection, JSON input,
model text, and a generic ``--yes`` are never approval sources.

Harness transactions use a project lock, no-follow directory descriptors,
content/mode preconditions, durable backups and a journal before each write.
POSIX rename is atomic per file, not across a set of files.  Unrelated programs
do not honor Harness's advisory lock; there is an unavoidable check/rename
window with an uncooperative same-user writer.  The project should remain idle
during adoption.  Detected concurrent edits are retained and never forcibly
rolled back.  The journal makes interrupted multi-file operations recoverable.

After a transaction is published, its authenticated receipt and before/after
files own restoration authority.  Experimental run evidence may be removed
without preventing rollback, provided the integrity key, transaction, journal,
backups, and staged files are retained.  No experiment is automatically shared
or imported into another run.
"""

from __future__ import annotations

import difflib
import os
import re
import stat
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from .errors import HarnessError
from .state import (
    RUNTIME_VERSION,
    SCHEMA_VERSION,
    StateStore,
    bytes_digest,
    canonical_project,
    digest,
    open_directory,
    open_parent,
    read_file_at,
    snapshot_project,
    utc_now,
    valid_relpath,
)

_STATES = {
    "prepared",
    "applying",
    "adopted",
    "rolling_back",
    "rolled_back",
    "failed_safe",
    "recovery_required",
}


def _missing() -> dict[str, Any]:
    return {"exists": False, "kind": "missing", "sha256": None, "mode": None}


def _file_state(content: bytes, mode: int) -> dict[str, Any]:
    return {"exists": True, "kind": "file", "sha256": bytes_digest(content), "mode": mode}


def _current(root_fd: int, path: str) -> dict[str, Any]:
    try:
        content, mode = read_file_at(root_fd, path)
    except FileNotFoundError:
        return _missing()
    except (NotADirectoryError, OSError) as exc:
        raise HarnessError(
            f"Destination is unavailable or unsafe: {path}.", code="conflict"
        ) from exc
    return _file_state(content, mode)


def _format_diff(path: str, before: str | None, after: str | None) -> str:
    lines = difflib.unified_diff(
        (before or "").splitlines(keepends=True),
        (after or "").splitlines(keepends=True),
        fromfile=f"a/{path}" if before is not None else "/dev/null",
        tofile=f"b/{path}" if after is not None else "/dev/null",
    )
    # Without this marker, a missing final newline can make adjacent +/- lines
    # visually ambiguous even though their byte hashes are distinct.
    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )


def _review(manifest: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    original, proposed = manifest["baseline"], candidate["tree"]
    changes = []
    differences = []
    for path in sorted(set(original) | set(proposed)):
        before, after = original.get(path), proposed.get(path)
        if before == after:
            continue
        old_state = manifest["snapshot"][path]
        new_state = (
            _missing()
            if after is None
            else _file_state(
                after.encode("utf-8"), old_state["mode"] if old_state["exists"] else 0o644
            )
        )
        changes.append({"path": path, "before": old_state, "after": new_state})
        differences.append(_format_diff(path, before, after))
    binding = {
        "schema_version": SCHEMA_VERSION,
        "run_id": manifest["run_id"],
        "candidate_id": candidate["candidate_id"],
        "identity_digest": manifest["identity_digest"],
        "snapshot": manifest["snapshot"],
        "tree_digest": candidate["tree_digest"],
        "evidence_digest": candidate["evidence_digest"],
        "changes": changes,
    }
    validation = candidate["validation"]
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": manifest["run_id"],
        "candidate_id": candidate["candidate_id"],
        "project_root": manifest["identity"]["project_root"],
        "digest": digest(binding),
        "diff": "".join(differences),
        "changes": changes,
        "eligible": bool(validation["eligible"] and changes),
        "reason": validation["reason"],
        "comparison": validation["comparison"],
        "validation": validation,
        "evidence": candidate["evidence"],
    }


def preview(store: StateStore, run_id: str, candidate_id: str) -> dict[str, Any]:
    """Return the exact proposed diff, its authorization digest, and current gates."""
    from .run_config import runtime_source_digest

    manifest = store.load_run(run_id)
    candidate = store.load_candidate(run_id, candidate_id)
    review = _review(manifest, candidate)
    identity = manifest["identity"]
    current = snapshot_project(
        Path(identity["project_root"]),
        [*identity["input_paths"], *identity["editable_paths"]],
        files_only=True,
    )
    review["fresh"] = current == manifest["snapshot"]
    if not review["fresh"]:
        review.update(eligible=False, reason="Approved project inputs changed since this run.")
    try:
        same_runtime = runtime_source_digest() == identity["runtime_source_sha256"]
    except OSError as exc:
        raise HarnessError("Runtime source cannot be verified.", code="integrity_error") from exc
    if not same_runtime:
        review.update(
            fresh=False,
            eligible=False,
            reason="Harness runtime code changed; a fresh evaluation is required before adoption.",
        )
    return review


def _assert_fresh(manifest: dict[str, Any], expected: dict[str, Any]) -> None:
    identity = manifest["identity"]
    observed = snapshot_project(
        Path(identity["project_root"]),
        [*identity["input_paths"], *identity["editable_paths"]],
        files_only=True,
    )
    if observed != expected:
        changed = sorted(
            path
            for path in set(observed) | set(expected)
            if observed.get(path) != expected.get(path)
        )
        raise HarnessError(
            "Approved project inputs changed; no further changes will be applied.",
            code="stale_state",
            details={"changed_paths": changed},
        )


def _receipt(transaction: dict[str, Any], journal: dict[str, Any]) -> dict[str, Any]:
    return {
        "adoption_id": transaction["adoption_id"],
        "run_id": transaction["run_id"],
        "candidate_id": transaction["candidate_id"],
        "state": journal["state"],
        "digest": transaction["review_digest"],
        "changed_paths": [change["path"] for change in transaction["changes"]],
        "recovery_conflicts": journal["recovery_conflicts"],
    }


def _save_journal(store: StateStore, transaction: dict[str, Any], journal: dict[str, Any]) -> None:
    journal["updated_at"] = utc_now()
    store._write_record(
        store.adoption_path(transaction["adoption_id"]) / "journal.json", journal, replace=True
    )


def _load_transaction(
    store: StateStore, adoption_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    directory = store.adoption_path(adoption_id)
    transaction = store._read_record(directory / "transaction.json")
    required = {
        "schema_version",
        "runtime_version",
        "adoption_id",
        "run_id",
        "candidate_id",
        "project_root",
        "project_id",
        "review_digest",
        "identity_digest",
        "created_at",
        "changes",
    }
    if (
        set(transaction) != required
        or type(transaction["schema_version"]) is not int
        or transaction["schema_version"] != SCHEMA_VERSION
        or transaction["runtime_version"] != RUNTIME_VERSION
        or transaction["adoption_id"] != adoption_id
    ):
        raise HarnessError("Unsupported adoption transaction.", code="integrity_error")
    if not isinstance(transaction["project_root"], str):
        raise HarnessError("Invalid transaction project root.", code="integrity_error")
    project = Path(transaction["project_root"])
    if (
        not project.is_absolute()
        or str(project) != transaction["project_root"]
        or any(part == ".." for part in project.parts)
        or project == Path(project.anchor)
        or store.root == project
        or store.root.is_relative_to(project)
        or transaction["project_id"] != store.project_id(project)
        or directory.parent.parent != store.project_path(transaction["project_id"])
        or store.run_path(transaction["run_id"]).parent.parent
        != store.project_path(transaction["project_id"])
    ):
        raise HarnessError(
            "Adoption transaction has an inconsistent project namespace.", code="integrity_error"
        )
    store.candidate_path(transaction["run_id"], transaction["candidate_id"])
    for field in ("identity_digest", "review_digest"):
        if not isinstance(transaction[field], str) or not re.fullmatch(
            r"[a-f0-9]{64}", transaction[field]
        ):
            raise HarnessError(
                "Adoption transaction has an invalid identity fingerprint.", code="integrity_error"
            )
    if (
        not isinstance(transaction["created_at"], str)
        or not transaction["created_at"]
        or not isinstance(transaction["changes"], list)
        or not 1 <= len(transaction["changes"]) <= 2000
    ):
        raise HarnessError(
            "Adoption transaction has an invalid change list.", code="integrity_error"
        )
    trees = {"before": {}, "after": {}}
    paths = set()
    for index, change in enumerate(transaction["changes"]):
        if not isinstance(change, dict) or set(change) != {"path", "before", "after"}:
            raise HarnessError("Malformed adopted change.", code="integrity_error")
        valid_relpath(change["path"])
        if change["path"] in paths:
            raise HarnessError("Duplicate adopted destination.", code="integrity_error")
        paths.add(change["path"])
        for label, state_name in (("backups", "before"), ("staged", "after")):
            state = change[state_name]
            if (
                not isinstance(state, dict)
                or set(state) != {"exists", "kind", "sha256", "mode"}
                or type(state["exists"]) is not bool
            ):
                raise HarnessError("Malformed adopted file identity.", code="integrity_error")
            if state["exists"]:
                if (
                    state["kind"] != "file"
                    or not isinstance(state["sha256"], str)
                    or not re.fullmatch(r"[a-f0-9]{64}", state["sha256"])
                    or type(state["mode"]) is not int
                    or not 0 <= state["mode"] <= 0o777
                    or state["mode"] & 0o111
                ):
                    raise HarnessError("Unsafe adopted file identity.", code="integrity_error")
                content = store._read_bytes(directory / label / f"{index}.bin")
                if bytes_digest(content) != state["sha256"]:
                    raise HarnessError(
                        "Adoption backup or staged file was modified.", code="integrity_error"
                    )
                try:
                    trees[state_name][change["path"]] = content.decode("utf-8")
                except UnicodeError as exc:
                    raise HarnessError(
                        "Adopted instructions are not UTF-8.", code="integrity_error"
                    ) from exc
            elif state != _missing():
                raise HarnessError("Malformed absent adopted file.", code="integrity_error")
        if change["before"] == change["after"]:
            raise HarnessError(
                "Transaction contains a change with no effect.", code="integrity_error"
            )
    journal = store._read_record(directory / "journal.json")
    journal_keys = {
        "schema_version",
        "adoption_id",
        "transaction_digest",
        "state",
        "operation",
        "applied",
        "restored",
        "pending",
        "created_directories",
        "recovery_conflicts",
        "updated_at",
    }
    if (
        set(journal) != journal_keys
        or type(journal["schema_version"]) is not int
        or journal["schema_version"] != SCHEMA_VERSION
        or journal["adoption_id"] != adoption_id
        or journal["transaction_digest"] != digest(transaction)
        or not isinstance(journal["state"], str)
        or journal["state"] not in _STATES
        or not isinstance(journal["operation"], str)
        or journal["operation"] not in {"adopt", "rollback"}
        or not isinstance(journal["created_directories"], list)
        or journal["pending"] is not None
        and (not isinstance(journal["pending"], str) or journal["pending"] not in paths)
    ):
        raise HarnessError("Unsupported or inconsistent adoption journal.", code="integrity_error")
    for field in ("applied", "restored", "recovery_conflicts"):
        if (
            not isinstance(journal[field], list)
            or any(not isinstance(path, str) for path in journal[field])
            or len(journal[field]) != len(set(journal[field]))
            or not set(journal[field]) <= paths
        ):
            raise HarnessError("Malformed adoption progress.", code="integrity_error")
    for entry in journal["created_directories"]:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"path", "device", "inode", "mode"}
            or type(entry["device"]) is not int
            or type(entry["inode"]) is not int
            or entry["mode"] != 0o700
        ):
            raise HarnessError("Malformed created-directory record.", code="integrity_error")
        valid_relpath(entry["path"])
        if not any(path.startswith(entry["path"] + "/") for path in paths):
            raise HarnessError(
                "Created directory is outside the adopted surface.", code="integrity_error"
            )
    return transaction, journal, trees


def _expected_snapshot(
    manifest: dict[str, Any], transaction: dict[str, Any], journal: dict[str, Any]
) -> dict[str, Any]:
    expected = deepcopy(manifest["snapshot"])
    roots = set(manifest["identity"]["input_paths"] + manifest["identity"]["editable_paths"])
    applied = set(journal["applied"]) - set(journal["restored"])
    for change in transaction["changes"]:
        if change["path"] in applied:
            if change["after"]["exists"] or change["path"] in roots:
                expected[change["path"]] = change["after"]
            else:
                expected.pop(change["path"], None)
    for entry in journal["created_directories"]:
        path = entry["path"]
        if any(path == root or path.startswith(root + "/") for root in roots):
            expected[path] = {
                "exists": True,
                "kind": "directory",
                "sha256": "",
                "mode": entry["mode"],
            }
    for path, entry in expected.items():
        if entry["kind"] == "directory":
            children = sorted(
                Path(child).name
                for child, value in expected.items()
                if value["exists"] and Path(child).parent == Path(path)
            )
            entry["sha256"] = digest(children)
    return expected


def _prepare_parent(
    store: StateStore, transaction: dict[str, Any], journal: dict[str, Any], root_fd: int, path: str
) -> tuple[int, str]:
    parts = valid_relpath(path).split("/")
    descriptor = os.dup(root_fd)
    traversed = []
    try:
        for part in parts[:-1]:
            traversed.append(part)
            try:
                child_fd = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
                )
            except FileNotFoundError:
                os.mkdir(part, 0o700, dir_fd=descriptor)
                os.fsync(descriptor)
                child_fd = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
                )
                info = os.fstat(child_fd)
                journal["created_directories"].append(
                    {
                        "path": "/".join(traversed),
                        "device": info.st_dev,
                        "inode": info.st_ino,
                        "mode": 0o700,
                    }
                )
                try:
                    _save_journal(store, transaction, journal)
                except BaseException:
                    os.close(child_fd)
                    raise
            os.close(descriptor)
            descriptor = child_fd
        return descriptor, parts[-1]
    except BaseException:
        os.close(descriptor)
        raise


def _write_expected(
    store: StateStore,
    transaction: dict[str, Any],
    journal: dict[str, Any],
    root_fd: int,
    index: int,
    *,
    restoring: bool = False,
) -> None:
    """One conditionally applied file, with external backup and destination-local staging."""
    change = transaction["changes"][index]
    path = change["path"]
    expected = change["after"] if restoring else change["before"]
    desired = change["before"] if restoring else change["after"]
    if _current(root_fd, path) != expected:
        raise HarnessError(
            f"Concurrent edit retained: {path}.", code="conflict", details={"path": path}
        )
    if desired["exists"]:
        source = "backups" if restoring else "staged"
        content = store._read_bytes(
            store.adoption_path(transaction["adoption_id"]) / source / f"{index}.bin"
        )
        if bytes_digest(content) != desired["sha256"]:
            raise HarnessError(
                "Transaction content failed integrity verification.", code="integrity_error"
            )
        parent_fd, name = _prepare_parent(store, transaction, journal, root_fd, path)
    else:
        content = None
        parent_fd, name = open_parent(root_fd, path)
    temporary = f".harness-{transaction['adoption_id']}-{index}.tmp"
    descriptor = None
    created = False
    try:
        if content is not None:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent_fd,
            )
            created = True
            remaining = memoryview(content)
            while remaining:
                written = os.write(descriptor, remaining)
                if written <= 0:
                    raise OSError("Incomplete project write")
                remaining = remaining[written:]
            os.fchmod(descriptor, desired["mode"])
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = None
        # Repeat the precondition immediately before the atomic filesystem step.
        if _current(root_fd, path) != expected:
            raise HarnessError(
                f"Concurrent edit retained: {path}.", code="conflict", details={"path": path}
            )
        if content is None:
            os.unlink(name, dir_fd=parent_fd)
        elif expected["exists"]:
            os.replace(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            created = False
        else:
            # link is a no-replace commit for a new file; an editor creating the
            # destination between the check and this operation wins safely.
            os.link(
                temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd, follow_symlinks=False
            )
            os.unlink(temporary, dir_fd=parent_fd)
            created = False
        os.fsync(parent_fd)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if created:
            try:
                os.unlink(temporary, dir_fd=parent_fd)
                os.fsync(parent_fd)
            except FileNotFoundError:
                pass
        os.close(parent_fd)


def _remove_created_directories(root_fd: int, journal: dict[str, Any]) -> None:
    # Only remove directories created by this transaction, still represented by
    # the same inode, and still empty.  Unrelated files or replaced directories stay.
    for entry in reversed(journal["created_directories"]):
        parent_fd = None
        try:
            parent_fd, name = open_parent(root_fd, entry["path"])
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            if (
                stat.S_ISDIR(info.st_mode)
                and info.st_dev == entry["device"]
                and info.st_ino == entry["inode"]
            ):
                os.rmdir(name, dir_fd=parent_fd)
                os.fsync(parent_fd)
        except OSError:
            # Nonempty, removed, replaced, and inaccessible directories are kept.
            pass
        finally:
            if parent_fd is not None:
                os.close(parent_fd)


def _cleanup_staging(root_fd: int, transaction: dict[str, Any]) -> list[str]:
    """Remove only transaction-named temporaries whose contents are still known.

    In particular, recover a crash between linking a newly created destination
    and unlinking its temporary second link.  Arbitrary hardlinks remain unsafe.
    Partial or subsequently edited temporary files are retained as conflicts.
    """
    conflicts = []
    for index, change in enumerate(transaction["changes"]):
        parent_fd = None
        descriptor = None
        try:
            parent_fd, name = open_parent(root_fd, change["path"])
            temporary = f".harness-{transaction['adoption_id']}-{index}.tmp"
            descriptor = os.open(
                temporary, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
            )
            before = os.fstat(descriptor)
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_nlink not in {1, 2}
                or before.st_size > 1024 * 1024
            ):
                conflicts.append(change["path"])
                continue
            if before.st_nlink == 2:
                target = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                if (target.st_dev, target.st_ino) != (before.st_dev, before.st_ino):
                    conflicts.append(change["path"])
                    continue
            chunks = []
            while chunk := os.read(descriptor, 1024 * 1024):
                chunks.append(chunk)
                if sum(len(part) for part in chunks) > 1024 * 1024:
                    break
            after = os.fstat(descriptor)
            current = os.stat(temporary, dir_fd=parent_fd, follow_symlinks=False)
            fingerprint = bytes_digest(b"".join(chunks))
            if (
                fingerprint not in {change["before"]["sha256"], change["after"]["sha256"]}
                or (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)
            ):
                conflicts.append(change["path"])
                continue
            os.unlink(temporary, dir_fd=parent_fd)
            os.fsync(parent_fd)
        except FileNotFoundError:
            pass
        except OSError:
            conflicts.append(change["path"])
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if parent_fd is not None:
                os.close(parent_fd)
    return conflicts


def _compensate(
    store: StateStore,
    transaction: dict[str, Any],
    journal: dict[str, Any],
    root_fd: int,
    *,
    final_state: str,
) -> list[str]:
    conflicts = _cleanup_staging(root_fd, transaction)
    for index in reversed(range(len(transaction["changes"]))):
        change = transaction["changes"][index]
        path = change["path"]
        if path in conflicts:
            continue
        try:
            observed = _current(root_fd, path)
            if observed == change["before"]:
                if path not in journal["restored"]:
                    journal["restored"].append(path)
                continue
            if observed != change["after"]:
                conflicts.append(path)
                continue
            journal["pending"] = path
            _save_journal(store, transaction, journal)
            _write_expected(store, transaction, journal, root_fd, index, restoring=True)
            if path not in journal["restored"]:
                journal["restored"].append(path)
            journal["pending"] = None
            _save_journal(store, transaction, journal)
        except (HarnessError, OSError):
            conflicts.append(path)
    if not conflicts:
        _remove_created_directories(root_fd, journal)
    journal.update(
        state="recovery_required" if conflicts else final_state,
        recovery_conflicts=sorted(set(conflicts)),
        pending=None,
    )
    _save_journal(store, transaction, journal)
    return conflicts


def _check_pending_transactions(store: StateStore, project_id: str) -> None:
    directory = store.project_path(project_id) / "adoptions"
    try:
        descriptor = open_directory(directory, private=True)
    except FileNotFoundError:
        return
    try:
        names = sorted(os.listdir(descriptor))
    finally:
        os.close(descriptor)
    for name in names:
        # Preparation directories are never published or allowed to write any
        # project file.  A crash before publication leaves only external state.
        if name.startswith(".preparing-a-"):
            continue
        transaction, journal, _ = _load_transaction(store, name)
        if journal["state"] in {"prepared", "applying", "rolling_back", "recovery_required"}:
            raise HarnessError(
                "An earlier transaction must be recovered before another adoption.",
                code="conflict",
                details={"adoption_id": transaction["adoption_id"]},
            )


def adopt(store: StateStore, run_id: str, candidate_id: str, approval: str) -> dict[str, Any]:
    """Apply an eligible exact diff after caller-controlled, explicit human approval."""
    manifest = store.load_run(run_id)
    project = canonical_project(manifest["identity"]["project_root"])
    project_id = store.project_id(project)
    with store.lock_project(project_id):
        _check_pending_transactions(store, project_id)
        review = preview(store, run_id, candidate_id)
        if not review["fresh"]:
            raise HarnessError(review["reason"], code="stale_state")
        if not review["eligible"]:
            raise HarnessError(review["reason"], code="candidate_rejected")
        if not isinstance(approval, str) or approval != review["digest"]:
            raise HarnessError(
                "The exact reviewed diff was not explicitly approved.", code="user_declined"
            )
        candidate = store.load_candidate(run_id, candidate_id)
        adoption_id = f"a-{project_id}-{uuid.uuid4().hex}"
        transaction = {
            "schema_version": SCHEMA_VERSION,
            "runtime_version": RUNTIME_VERSION,
            "adoption_id": adoption_id,
            "run_id": run_id,
            "candidate_id": candidate_id,
            "project_root": str(project),
            "project_id": project_id,
            "review_digest": review["digest"],
            "identity_digest": manifest["identity_digest"],
            "created_at": utc_now(),
            "changes": review["changes"],
        }
        directory = store.adoption_path(adoption_id)
        preparing = directory.with_name(".preparing-" + adoption_id)
        root_fd = open_directory(project)
        journal = {
            "schema_version": SCHEMA_VERSION,
            "adoption_id": adoption_id,
            "transaction_digest": digest(transaction),
            "state": "prepared",
            "operation": "adopt",
            "applied": [],
            "restored": [],
            "pending": None,
            "created_directories": [],
            "recovery_conflicts": [],
            "updated_at": utc_now(),
        }
        transaction_ready = False
        try:
            _assert_fresh(manifest, manifest["snapshot"])
            for index, change in enumerate(transaction["changes"]):
                if change["before"]["exists"]:
                    content, mode = read_file_at(root_fd, change["path"])
                    if _file_state(content, mode) != change["before"]:
                        raise HarnessError(
                            "Original instructions changed before backup.", code="stale_state"
                        )
                    store._write_bytes(preparing / "backups" / f"{index}.bin", content)
                if change["after"]["exists"]:
                    content = candidate["tree"][change["path"]].encode("utf-8")
                    store._write_bytes(preparing / "staged" / f"{index}.bin", content)
            store._write_record(preparing / "transaction.json", transaction)
            store._write_record(preparing / "journal.json", journal)
            parent_fd = open_directory(directory.parent, private=True)
            try:
                os.rename(
                    preparing.name, directory.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd
                )
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
            transaction_ready = True
            journal["state"] = "applying"
            _save_journal(store, transaction, journal)
            for index, change in enumerate(transaction["changes"]):
                _assert_fresh(manifest, _expected_snapshot(manifest, transaction, journal))
                journal["pending"] = change["path"]
                _save_journal(store, transaction, journal)
                _write_expected(store, transaction, journal, root_fd, index)
                journal["applied"].append(change["path"])
                journal["pending"] = None
                _save_journal(store, transaction, journal)
            _assert_fresh(manifest, _expected_snapshot(manifest, transaction, journal))
            journal["state"] = "adopted"
            _save_journal(store, transaction, journal)
            return _receipt(transaction, journal)
        except (HarnessError, OSError, KeyboardInterrupt) as exc:
            recovery_error = False
            if transaction_ready:
                try:
                    _compensate(store, transaction, journal, root_fd, final_state="failed_safe")
                except (HarnessError, OSError):
                    recovery_error = True
            details = {
                "adoption_id": adoption_id,
                "state": "recovery_required"
                if recovery_error
                else (journal["state"] if transaction_ready else "failed_safe"),
                "recovery_conflicts": journal["recovery_conflicts"],
            }
            if isinstance(exc, HarnessError):
                details.update(exc.details)
                raise HarnessError(str(exc), code=exc.code, details=details) from exc
            raise HarnessError(
                "Adoption did not complete; inspect its transaction before retrying.",
                code="execution_failed",
                details=details,
            ) from exc
        finally:
            os.close(root_fd)


def preview_rollback(store: StateStore, adoption_id: str) -> dict[str, Any]:
    """Review the restore diff and bind consent to journal and observed destinations."""
    transaction, journal, trees = _load_transaction(store, adoption_id)
    root_fd = open_directory(canonical_project(transaction["project_root"]))
    observed = {}
    try:
        for change in transaction["changes"]:
            try:
                observed[change["path"]] = _current(root_fd, change["path"])
            except HarnessError as exc:
                observed[change["path"]] = {"kind": "unavailable", "error": exc.code}
    finally:
        os.close(root_fd)
    conflicts = [
        change["path"]
        for change in transaction["changes"]
        if observed[change["path"]] not in (change["before"], change["after"])
    ]
    if journal["state"] == "adopted":
        conflicts = [
            change["path"]
            for change in transaction["changes"]
            if observed[change["path"]] != change["after"]
        ]
    differences = [
        _format_diff(
            change["path"], trees["after"].get(change["path"]), trees["before"].get(change["path"])
        )
        for change in transaction["changes"]
    ]
    binding = {
        "schema_version": SCHEMA_VERSION,
        "transaction": digest(transaction),
        "journal": digest(journal),
        "observed": observed,
    }
    return {
        "adoption_id": adoption_id,
        "run_id": transaction["run_id"],
        "candidate_id": transaction["candidate_id"],
        "project_root": transaction["project_root"],
        "state": journal["state"],
        "digest": digest(binding),
        "diff": "".join(differences),
        "changes": [
            {"path": change["path"], "before": change["after"], "after": change["before"]}
            for change in transaction["changes"]
        ],
        "conflicts": conflicts,
    }


def _check_restore_digest(store: StateStore, adoption_id: str, expected_digest: str | None) -> None:
    if (
        expected_digest is not None
        and expected_digest != preview_rollback(store, adoption_id)["digest"]
    ):
        raise HarnessError(
            "Restore review changed; fresh explicit approval is required.", code="user_declined"
        )


def rollback(
    store: StateStore, adoption_id: str, *, expected_digest: str | None = None
) -> dict[str, Any]:
    """Restore originals only if every affected file still matches its adopted state."""
    transaction, journal, _ = _load_transaction(store, adoption_id)
    with store.lock_project(transaction["project_id"]):
        transaction, journal, _ = _load_transaction(store, adoption_id)
        _check_restore_digest(store, adoption_id, expected_digest)
        if journal["state"] == "rolled_back":
            return _receipt(transaction, journal)
        if journal["state"] != "adopted":
            raise HarnessError(
                "Only an adopted transaction can be rolled back; recover interrupted work first.",
                code="conflict",
                details={"state": journal["state"]},
            )
        root_fd = open_directory(canonical_project(transaction["project_root"]))
        try:
            conflicts = [
                change["path"]
                for change in transaction["changes"]
                if _current(root_fd, change["path"]) != change["after"]
            ]
            if conflicts:
                raise HarnessError(
                    "Rollback refused because adopted files were subsequently edited.",
                    code="conflict",
                    details={"changed_paths": conflicts},
                )
            journal.update(state="rolling_back", operation="rollback")
            _save_journal(store, transaction, journal)
            conflicts = _compensate(store, transaction, journal, root_fd, final_state="rolled_back")
            if conflicts:
                raise HarnessError(
                    "Rollback retained concurrent edits; recovery is required.",
                    code="conflict",
                    details={"adoption_id": adoption_id, "changed_paths": conflicts},
                )
            return _receipt(transaction, journal)
        except OSError as exc:
            raise HarnessError(
                "Rollback was interrupted; recover its durable journal.",
                code="execution_failed",
                details={"adoption_id": adoption_id},
            ) from exc
        finally:
            os.close(root_fd)


def recover(
    store: StateStore, adoption_id: str, *, expected_digest: str | None = None
) -> dict[str, Any]:
    """Compensate interrupted writes, preserving every conflicting subsequent edit."""
    transaction, journal, _ = _load_transaction(store, adoption_id)
    with store.lock_project(transaction["project_id"]):
        transaction, journal, _ = _load_transaction(store, adoption_id)
        _check_restore_digest(store, adoption_id, expected_digest)
        if journal["state"] in {"adopted", "rolled_back", "failed_safe"}:
            return _receipt(transaction, journal)
        final_state = "rolled_back" if journal["operation"] == "rollback" else "failed_safe"
        root_fd = open_directory(canonical_project(transaction["project_root"]))
        try:
            conflicts = _compensate(store, transaction, journal, root_fd, final_state=final_state)
            if conflicts:
                raise HarnessError(
                    "Recovery retained subsequent edits; resolve the reported paths manually.",
                    code="conflict",
                    details={"adoption_id": adoption_id, "changed_paths": conflicts},
                )
            return _receipt(transaction, journal)
        except OSError as exc:
            raise HarnessError(
                "Recovery could not finish; backups and journal remain available.",
                code="execution_failed",
                details={"adoption_id": adoption_id},
            ) from exc
        finally:
            os.close(root_fd)
