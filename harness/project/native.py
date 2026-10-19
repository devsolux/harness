"""Native Claude Code and Codex CLI execution for the existing Harness core.

This module owns execution mechanics only: host invocation profiles, one
sandboxed session at a time through ``runner.run_native``, normalization of each
host's structured event stream into the shared trajectory grammar, workspace
change capture, and the run budget (wall clock, sessions, concurrency,
cancellation). It does not plan, select, decide eligibility or adopt anything.

* Rollouts execute the approved task with a candidate instruction tree at the
  workspace root. Claude loads CLAUDE.md and ``.claude/skills``; Codex loads the
  root AGENTS.md and ``.agents/skills``. Both were verified with the real CLIs
  against a loopback provider.
* Proposals use a separate profile (no Skill tool for Claude) in a workspace
  whose harness lies under ``context/``, so neither host starts with the harness
  under edit as its instructions.
* The provider credential lives only in the gateway; sessions get revocable
  per-session tokens. Every limit is enforced outside the model.

A failed, interrupted or unverifiable session is recorded as incomplete and is
never converted into a success.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..core.proposer import Proposer, ProposerError, Reply
from ..core.spec import ChannelSpec
from . import runner
from .codex_events import final_message as codex_final_message
from .codex_events import render_events
from .errors import HarnessError
from .gateway import ProviderGateway
from .redaction import redact
from .run_config import RunConfig
from .state import open_directory

MAX_TRAJECTORY_CHARS = 400_000
MAX_DIFF_BYTES = 1024 * 1024
MAX_WORKSPACE_ENTRIES = 10_000
MAX_WORKSPACE_BYTES = 256 * 1024 * 1024
_SAFE_LABEL = re.compile(r"[^A-Za-z0-9_.-]+")
_FATAL = frozenset({"budget_exhausted", "cancelled"})


def channel(host: str, model: str) -> ChannelSpec:
    return ChannelSpec("native_" + host, model)


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def host_environment(
    host: str,
    token: str,
    port: int = runner.GATEWAY_PORT,
    model: str | None = None,
    auth_mode: str = "api_key",
) -> dict[str, str]:
    """Host variables for one session: a revocable gateway token, never the credential.

    Claude's background (small/fast) model is pointed at the configured model so
    every request matches the gateway's model pin. In ``subscription`` mode Claude
    receives the session token as ``CLAUDE_CODE_OAUTH_TOKEN``, so it sends the Bearer
    form a subscription login uses; Codex is identical in both modes, because only the
    gateway knows whether its upstream is the OpenAI API or the ChatGPT backend.
    """
    if auth_mode not in ("api_key", "subscription"):
        raise HarnessError("auth_mode must be api_key or subscription.")
    if host == "codex":
        return {"HARNESS_GATEWAY_TOKEN": token, "CODEX_DISABLE_UPDATE_CHECK": "1"}
    pinned = {"ANTHROPIC_SMALL_FAST_MODEL": model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": model}
    credential = {
        ("CLAUDE_CODE_OAUTH_TOKEN" if auth_mode == "subscription" else "ANTHROPIC_API_KEY"): token
    }
    return {
        **{key: value for key, value in pinned.items() if value},
        "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}",
        **credential,
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_TELEMETRY": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "DISABLE_BUG_COMMAND": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",
    }


# ----- event normalization -----------------------------------------------------------


@dataclass
class Normalized:
    """What one native session observably did; never inferred from model prose."""

    trajectory: str
    final_message: str
    complete: bool
    terminal: str
    usage: dict[str, Any]
    errors: list[str]
    events: int
    malformed_lines: int
    host_report: dict[str, Any] = field(default_factory=dict)


def _json_lines(stdout: str) -> tuple[list[dict], int]:
    events, malformed = [], 0
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if isinstance(value, dict):
            events.append(value)
        else:
            malformed += 1
    return events, malformed


def normalize_codex(stdout: str, events_path: Path) -> Normalized:
    """``codex exec --json``: thread/turn/item events; completion is ``turn.completed``."""
    events, malformed = _json_lines(stdout)
    completed = any(event.get("type") == "turn.completed" for event in events)
    terminal_failed = any(event.get("type") == "turn.failed" for event in events)
    errors = []
    for event in events:
        if event.get("type") not in ("turn.failed", "error"):
            continue
        error = event.get("error")
        message = error.get("message") if isinstance(error, dict) else event.get("message")
        errors.append(str(message or event.get("type"))[:500])
    usage: dict[str, Any] = {}
    for event in events:
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            for key, value in event["usage"].items():
                if type(value) is int:
                    usage[key] = usage.get(key, 0) + value
    trajectory = render_events(events_path, obs_trunc=20_000, max_chars=MAX_TRAJECTORY_CHARS)
    success = completed and not terminal_failed
    return Normalized(
        trajectory=trajectory,
        final_message=codex_final_message(events_path),
        complete=success,
        terminal="turn.completed" if success else ("turn.failed" if terminal_failed else "missing"),
        usage=usage,
        errors=errors,
        events=len(events),
        malformed_lines=malformed,
    )


def _clip(value: object, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + f"…(+{len(text) - limit} chars)"


def normalize_claude(stdout: str) -> Normalized:
    """``claude -p --output-format stream-json --verbose``: completion is a ``result``
    event with ``subtype == "success"`` and ``is_error is False`` (a provider error
    was observed to report ``subtype: success`` with ``is_error: true``)."""
    events, malformed = _json_lines(stdout)
    lines: list[str] = []
    report: dict[str, Any] = {}
    result: dict | None = None
    for event in events:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            report = {
                "tools": event.get("tools"),
                "mcp_servers": event.get("mcp_servers"),
                "skills": event.get("skills"),
                "permission_mode": event.get("permissionMode"),
                "model": event.get("model"),
                "claude_code_version": event.get("claude_code_version"),
                "api_key_source": event.get("apiKeySource"),
                "plugins": event.get("plugins"),
            }
            lines.append(f"[HARNESS] session init: tools={event.get('tools')}")
        elif kind in ("assistant", "user"):
            message = event.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and kind == "assistant":
                    lines.append(f"[ASSISTANT] {_clip(block.get('text', ''), 20_000)}")
                elif block.get("type") == "thinking":
                    lines.append(f"[REASONING] {_clip(block.get('thinking', ''), 20_000)}")
                elif block.get("type") == "tool_use":
                    lines.append(f"[ACTION] {block.get('name')}: {_clip(block.get('input'), 2000)}")
                elif block.get("type") == "tool_result":
                    body = block.get("content")
                    if isinstance(body, list):
                        body = "\n".join(
                            str(part.get("text", "")) for part in body if isinstance(part, dict)
                        )
                    tag = "OBSERVATION ERROR" if block.get("is_error") else "OBSERVATION"
                    lines.append(f"[{tag}] {_clip(body or '', 20_000)}")
                elif kind == "user" and block.get("type") == "text":
                    lines.append(f"[USER] {_clip(block.get('text', ''), 20_000)}")
        elif kind == "result":
            result = event
    usage: dict[str, Any] = {}
    errors: list[str] = []
    complete = False
    terminal = "missing"
    final = ""
    if result is not None:
        terminal = f"result:{result.get('subtype')}"
        complete = result.get("subtype") == "success" and result.get("is_error") is False
        final = str(result.get("result") or "")
        if not complete:
            errors.append(_clip(result.get("result") or result.get("subtype"), 500))
        raw = result.get("usage")
        if isinstance(raw, dict):
            usage = {key: value for key, value in raw.items() if type(value) is int}
        for key in ("num_turns", "duration_ms", "total_cost_usd"):
            if key in result:
                usage["reported_" + key] = result[key]
        lines.append(f"[HARNESS] result: {terminal} is_error={result.get('is_error')}")
    trajectory = "\n".join(lines)
    if len(trajectory) > MAX_TRAJECTORY_CHARS:
        trajectory = trajectory[:MAX_TRAJECTORY_CHARS] + "\n…(render truncation)"
    return Normalized(
        trajectory=trajectory or "(no parseable events in trajectory)",
        final_message=final,
        complete=complete,
        terminal=terminal,
        usage=usage,
        errors=errors,
        events=len(events),
        malformed_lines=malformed,
        host_report=report,
    )


# ----- workspace capture --------------------------------------------------------------


def _tree_exceeds(root: Path, limit: int) -> bool:
    """Cheap aggregate-size probe; stops early once ``limit`` is passed."""
    total = 0
    for directory, _dirs, files in os.walk(root, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                continue
            if total > limit:
                return True
    return False


def _walk_error(error: OSError) -> None:
    raise HarnessError(f"Workspace could not be read completely: {error.strerror}") from error


def _canonical(root: Path) -> Path:
    """A workspace root may not be, or be reached through, a symlink."""
    lexical = Path(os.path.abspath(root))
    if os.path.realpath(lexical) != str(lexical) or lexical.is_symlink() or not lexical.is_dir():
        raise HarnessError(f"Workspace path is not a canonical directory: {lexical.name}")
    return lexical


def _read_regular(path: Path, limit: int) -> tuple[bytes, os.stat_result]:
    """Read one regular file without following a link, re-checking it was stable."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise HarnessError(f"Workspace file is unreadable or a link: {path.name}") from exc
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
            raise HarnessError(f"Workspace entry is not a bounded regular file: {path.name}")
        chunks, total = [], 0
        while chunk := os.read(descriptor, 1024 * 1024):
            total += len(chunk)
            if total > limit:
                raise HarnessError(f"Workspace file grew past its bound: {path.name}")
            chunks.append(chunk)
        after = os.fstat(descriptor)
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            raise HarnessError(f"Workspace file changed while being read: {path.name}")
        return b"".join(chunks), before
    finally:
        os.close(descriptor)


def file_map(root: Path, *, contents: bool = False) -> dict[str, Any]:
    """rel -> (sha256, size, mode), or (bytes, mode) with ``contents``, for regular files.

    Links, hard links, special files, unreadable directories and oversize trees
    fail closed; nothing is followed, skipped or silently omitted.
    """
    root = _canonical(root)
    result: dict[str, Any] = {}
    total = 0
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=_walk_error):
        dirs.sort()
        for name in sorted(dirs + files):
            path = Path(directory) / name
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            relative = path.relative_to(root).as_posix()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HarnessError(f"Workspace contains a link or special file: {relative}")
            if len(result) >= MAX_WORKSPACE_ENTRIES:
                raise HarnessError("Workspace exceeds the bounded entry limit.")
            total += info.st_size
            if total > MAX_WORKSPACE_BYTES:
                raise HarnessError("Workspace exceeds the bounded byte limit.")
            content, observed = _read_regular(path, MAX_WORKSPACE_BYTES)
            if contents:
                result[relative] = (content, stat.S_IMODE(observed.st_mode))
            else:
                digest = hashlib.sha256(content).hexdigest()
                result[relative] = (digest, observed.st_size, stat.S_IMODE(observed.st_mode))
    return result


def workspace_changes(before: dict[str, bytes], root: Path) -> tuple[str, dict[str, Any]]:
    """Unified diff of the agent's edits to its private copy, bounded."""
    try:
        current = file_map(root, contents=True)
    except HarnessError as exc:
        return f"(workspace could not be captured: {exc})", {"captured": False, "error": str(exc)}
    added, removed, modified, chunks = [], [], [], []
    size = 0
    truncated = False
    for name in sorted(set(before) | set(current)):
        old = before.get(name)
        entry = current.get(name)
        new: bytes | None = entry[0] if entry is not None else None
        if new is None:
            removed.append(name)
        else:
            if old == new:
                continue
            (modified if old is not None else added).append(name)
        if truncated:
            continue
        try:
            chunk = "".join(
                difflib.unified_diff(
                    (old or b"").decode("utf-8").splitlines(keepends=True),
                    (new or b"").decode("utf-8").splitlines(keepends=True),
                    fromfile=f"a/{name}" if old is not None else "/dev/null",
                    tofile=f"b/{name}" if new is not None else "/dev/null",
                )
            )
        except UnicodeDecodeError:
            chunk = f"Binary file {name} changed\n"
        if size + len(chunk.encode("utf-8")) > MAX_DIFF_BYTES:
            truncated = True
            chunks.append("…(diff truncated at the evidence bound)\n")
            continue
        size += len(chunk.encode("utf-8"))
        chunks.append(chunk)
    summary = {
        "captured": True,
        "added": added[:500],
        "removed": removed[:500],
        "modified": modified[:500],
        "changed_files": len(added) + len(removed) + len(modified),
        "diff_truncated": truncated,
    }
    return "".join(chunks) or "(no file changes)", summary


def copy_regular_tree(source: Path, destination: Path) -> None:
    """Copy a workspace into a fresh private tree; a link or special file fails closed."""
    entries = file_map(source, contents=True)
    root_fd = open_directory(destination, create=True, private=True)
    os.close(root_fd)
    for relative, (content, mode) in entries.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        os.chmod(target, 0o755 if mode & 0o100 else 0o644)
    for directory, dirs, _files in os.walk(destination):
        for name in dirs:
            os.chmod(Path(directory) / name, 0o700)


# ----- run budget ------------------------------------------------------------------------


class RunBudget:
    """Wall clock, session count, concurrency and cancellation for one refine run."""

    def __init__(self, config: RunConfig, *, started: float | None = None):
        native = config.native
        if native is None:
            raise HarnessError("Native execution requires a native configuration section.")
        self.started = time.monotonic() if started is None else started
        self.deadline = self.started + config.budget.max_wall_seconds
        self.max_sessions = native.max_sessions
        self.cancel = threading.Event()
        self.stop_reason: str | None = None
        self.stop_code = "budget_exhausted"
        self._slots = threading.BoundedSemaphore(config.budget.max_concurrency)
        self._lock = threading.Lock()
        self.sessions = 0
        self.ledger: list[dict[str, Any]] = []

    def stop(self, reason: str, code: str = "budget_exhausted") -> None:
        with self._lock:
            if self.stop_reason is None:
                self.stop_reason = reason
                self.stop_code = code
        self.cancel.set()

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def _check(self) -> None:
        if self.stop_reason is not None:
            raise HarnessError(self.stop_reason, self.stop_code)
        if self.remaining() <= 1:
            self.stop("The run wall-clock budget is exhausted.")
            raise HarnessError("The run wall-clock budget is exhausted.", "budget_exhausted")

    def reserve(self) -> int:
        self._check()
        with self._lock:
            if self.sessions < self.max_sessions:
                self.sessions += 1
                return self.sessions
        reason = f"The native session limit ({self.max_sessions}) is exhausted."
        self.stop(reason)
        raise HarnessError(reason, "budget_exhausted")

    def acquire(self) -> None:
        while not self._slots.acquire(timeout=0.2):
            self._check()
        try:
            self._check()
        except BaseException:
            self._slots.release()
            raise

    def release(self) -> None:
        self._slots.release()

    def record(self, entry: dict[str, Any]) -> None:
        with self._lock:
            self.ledger.append(entry)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "sessions": self.sessions,
                "max_sessions": self.max_sessions,
                "wall_seconds": round(time.monotonic() - self.started, 3),
                "stop_reason": self.stop_reason,
                "ledger": [dict(entry) for entry in self.ledger],
            }


# ----- sessions ----------------------------------------------------------------------------


@dataclass
class SessionOutcome:
    label: str
    kind: str
    result: runner.CommandResult
    normalized: Normalized
    gateway: dict[str, Any]
    stdout: str
    stderr: str

    @property
    def complete(self) -> bool:
        return self.result.ok and self.normalized.complete


class NativeRuntime:
    """Execute sessions for one run through one gateway and one budget."""

    def __init__(
        self,
        config: RunConfig,
        host: dict[str, Any],
        gateway: ProviderGateway,
        budget: RunBudget,
        work_root: Path,
        *,
        secrets: tuple[str, ...] = (),
        launcher: Callable[..., runner.CommandResult] | None = None,
    ):
        if config.native is None:
            raise HarnessError("Native execution requires a native configuration section.")
        self.config = config
        self.native = config.native
        self.host_name = config.target_host
        self.host = dict(host)
        self.gateway = gateway
        self.budget = budget
        self.root = Path(work_root)
        self._secrets = tuple(secrets)
        self._tokens: set[str] = set()
        self._launch = launcher or runner.run_native
        self._lock = threading.Lock()
        self._labels: set[tuple[str, str]] = set()

    # Host profiles -------------------------------------------------------------------
    def argv(self, profile: str) -> list[str]:
        executable = self.host["executable"]
        if self.host_name == "codex":
            return runner.build_codex_argv(
                self.native.model,
                executable=executable,
                gateway_base_url=f"http://127.0.0.1:{runner.GATEWAY_PORT}/v1",
            )
        return runner.build_claude_argv(
            self.native.model,
            executable=executable,
            max_turns=self.native.max_turns,
            profile=profile,
        )

    def environment(self, token: str) -> dict[str, str]:
        return host_environment(
            self.host_name, token, model=self.native.model, auth_mode=self.native.auth_mode
        )

    def scrub(self, text: str, *, patterns: bool = True) -> str:
        with self._lock:
            known = (*self._secrets, *self._tokens)
        return redact(text, known, patterns=patterns)

    def unique_dir(self, area: str, label: str) -> Path:
        safe = _SAFE_LABEL.sub("_", label).strip("._")[:80] or "session"
        name = f"{safe}-{hashlib.sha256(label.encode()).hexdigest()[:8]}"
        with self._lock:
            if (area, name) in self._labels:
                raise HarnessError(
                    f"Native label already executed in this run: {label}", "conflict"
                )
            self._labels.add((area, name))
        parent = self.root / area
        descriptor = open_directory(parent, create=True, private=True)
        os.close(descriptor)
        directory = parent / name
        os.mkdir(directory, 0o700)
        return directory

    def session(
        self, kind: str, label: str, workspace: Path, prompt: str, profile: str
    ) -> SessionOutcome:
        number = self.budget.reserve()
        self.budget.acquire()
        token = ""
        started = time.monotonic()
        stop = threading.Event()
        oversized: list[str] = []

        def watch() -> None:
            # Per-file size is an rlimit; the aggregate workspace needs a watchdog.
            while not stop.wait(2):
                if self.budget.cancel.is_set():
                    session_cancel.set()
                    return
                if _tree_exceeds(workspace, MAX_WORKSPACE_BYTES):
                    oversized.append("workspace exceeded its byte bound")
                    session_cancel.set()
                    return

        session_cancel = threading.Event()
        watcher = threading.Thread(target=watch, name=f"harness-watch-{number}", daemon=True)
        try:
            token = self.gateway.issue(f"{kind}:{label}")
            with self._lock:
                self._tokens.add(token)
            timeout = min(float(self.native.session_timeout_seconds), self.budget.remaining() - 1)
            if timeout < 5:
                self.budget.stop("The run wall-clock budget is exhausted.")
                raise HarnessError("The run wall-clock budget is exhausted.", "budget_exhausted")
            watcher.start()
            result = self._launch(
                self.argv(profile),
                workspace,
                runner.native_session_policy(timeout),
                gateway_socket=self.gateway.socket_path,
                env=self.environment(token),
                max_output=self.native.max_transcript_bytes,
                stdin=prompt,
                cancel=session_cancel,
            )
        finally:
            stop.set()
            usage = self.gateway.revoke(token) if token else {}
            self.budget.release()
        if self.budget.cancel.is_set() and not result.cancelled and not result.ok:
            result = runner.CommandResult(
                result.returncode,
                result.stdout,
                result.stderr,
                result.wall_seconds,
                result.timed_out,
                result.output_limited,
                True,
            )
        stdout = self.scrub(result.stdout, patterns=False)
        stderr = self.scrub(result.stderr)
        events_path = workspace.parent / "events.jsonl"
        events_path.write_text(stdout, encoding="utf-8")
        if self.host_name == "codex":
            normalized = normalize_codex(stdout, events_path)
        else:
            normalized = normalize_claude(stdout)
            allowed = (
                runner.CLAUDE_ROLLOUT_TOOLS
                if profile == "rollout"
                else runner.CLAUDE_PROPOSER_TOOLS
            ).split(",")
            tools = normalized.host_report.get("tools")
            servers = normalized.host_report.get("mcp_servers")
            if not isinstance(tools, list) or not set(tools) <= set(allowed) or servers:
                normalized.complete = False
                normalized.errors.append(
                    "Claude Code did not honour the restricted tool profile "
                    f"(tools={tools}, mcp_servers={servers})"
                )
        normalized.errors.extend(oversized)
        if oversized:
            normalized.complete = False
        normalized.trajectory = self.scrub(normalized.trajectory)
        normalized.final_message = self.scrub(normalized.final_message)
        outcome = SessionOutcome(label, kind, result, normalized, usage, stdout, stderr)
        self.budget.record(
            {
                "session": number,
                "kind": kind,
                "label": label,
                "complete": outcome.complete,
                "returncode": result.returncode,
                "timed_out": result.timed_out,
                "output_limited": result.output_limited,
                "cancelled": result.cancelled,
                "terminal_event": normalized.terminal,
                "events": normalized.events,
                "malformed_lines": normalized.malformed_lines,
                "wall_seconds": round(time.monotonic() - started, 3),
                "gateway": usage,
            }
        )
        return outcome

    # Rollouts ------------------------------------------------------------------------
    def rollout(
        self,
        kind: str,
        label: str,
        tree: dict[str, str],
        prompt: str,
        materialize: Callable[[Path, dict[str, str]], None],
    ) -> Path:
        """Execute the approved task with ``tree`` in a fresh private copy."""
        run_dir = self.unique_dir("executions", label)
        workspace = run_dir / "workspace"
        materialize(workspace, tree)
        before = {
            relative: content
            for relative, (content, _) in file_map(workspace, contents=True).items()
        }
        harness_digest = hashlib.sha256(
            json.dumps(tree, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        started = _utc()
        base = {
            "run_id": run_dir.name,
            "core_run_id": label,
            "kind": kind,
            "host": self.host_name,
            "model": self.native.model,
            "host_version": self.host.get("version"),
            "harness_sha256": harness_digest,
            "started_at": started,
        }
        try:
            outcome = self.session(kind, label, workspace, prompt, "rollout")
        except OSError as exc:
            raise HarnessError(
                f"Native session failed: {type(exc).__name__}", "execution_failed"
            ) from exc
        except HarnessError as exc:
            message = self.scrub(str(exc))[:1000]
            self._write_result(
                run_dir,
                {**base, "complete": False, "error": {"code": exc.code, "message": message}},
            )
            raise
        diff, changes = workspace_changes(before, workspace)
        normalized = outcome.normalized
        (run_dir / "trajectory.md").write_text(normalized.trajectory, encoding="utf-8")
        (run_dir / "final_message.md").write_text(normalized.final_message, encoding="utf-8")
        (run_dir / "changes.diff").write_text(self.scrub(diff), encoding="utf-8")
        (run_dir / "stderr.txt").write_text(outcome.stderr[-64 * 1024 :], encoding="utf-8")
        self._write_result(
            run_dir,
            {
                **base,
                "complete": outcome.complete,
                "returncode": outcome.result.returncode,
                "timed_out": outcome.result.timed_out,
                "output_limited": outcome.result.output_limited,
                "cancelled": outcome.result.cancelled,
                "terminal_event": normalized.terminal,
                "errors": normalized.errors[:20],
                "events": normalized.events,
                "malformed_lines": normalized.malformed_lines,
                "host_report": normalized.host_report,
                "reported_usage": normalized.usage,
                "gateway_usage": outcome.gateway,
                "workspace_changes": changes,
                "wall_seconds": outcome.result.wall_seconds,
            },
        )
        return run_dir

    @staticmethod
    def _write_result(run_dir: Path, payload: dict[str, Any]) -> None:
        (run_dir / "result.json").write_text(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str), encoding="utf-8"
        )

    # Proposals -----------------------------------------------------------------------
    def proposal(
        self, label: str, context_dir: Path | None, mission: str
    ) -> tuple[SessionOutcome, Path]:
        run_dir = self.unique_dir("proposals", label)
        workspace = run_dir / "workspace"
        descriptor = open_directory(workspace, create=True, private=True)
        os.close(descriptor)
        if context_dir is not None and Path(context_dir).is_dir():
            copy_regular_tree(Path(context_dir), workspace / "context")
        outcome = self.session("proposal", label, workspace, mission, "proposer")
        (run_dir / "trajectory.md").write_text(outcome.normalized.trajectory, encoding="utf-8")
        return outcome, workspace


class NativeProposer(Proposer):
    """The core's improver/selector channel, executed by the same native host.

    It satisfies the ``Proposer.call`` contract the recursion and selection code
    already use. Budget exhaustion and cancellation are never retried.
    """

    def __init__(self, runtime: NativeRuntime, *, audit_dir: Path):
        super().__init__(
            channel(runtime.host_name, runtime.native.model), audit_dir=audit_dir, attempts=2
        )
        self.runtime = runtime

    def call(  # type: ignore[override]
        self,
        mission: str,
        context_dir: Path | str | None,
        label: str,
        *,
        system: str = "",
        timeout: int | None = None,
        max_attempts: int | None = None,
        harvest: str | None = None,
    ) -> Reply:
        del timeout
        tries = max(1, int(self.attempts if max_attempts is None else max_attempts))
        prompt = (f"# SYSTEM INSTRUCTIONS\n\n{system}\n\n# END\n\n" if system else "") + mission
        last = ""
        spent = 0.0
        started = time.monotonic()
        for attempt in range(1, tries + 1):
            try:
                outcome, workspace = self.runtime.proposal(
                    f"{label}.a{attempt}", Path(context_dir) if context_dir else None, prompt
                )
            except HarnessError as exc:
                if exc.code in _FATAL or self.runtime.budget.stop_reason is not None:
                    raise ProposerError(
                        f"[{label}] native {self.spec.kind}: {exc}",
                        attempts=attempt,
                        cost_usd=spent,
                    ) from exc
                last = str(exc)
                continue
            spent += float(outcome.gateway.get("estimated_cost_usd") or 0.0)
            text = outcome.normalized.final_message
            if not outcome.complete or not text.strip():
                last = "; ".join(outcome.normalized.errors) or (
                    f"session ended without a successful result ({outcome.normalized.terminal})"
                )
                if self.runtime.budget.stop_reason is not None:
                    break
                continue
            reply = Reply(
                label=label,
                text=text,
                ok=True,
                cost_usd=spent,
                wall_s=round(time.monotonic() - started, 1),
                attempts=attempt,
                channel=self.spec.kind,
            )
            if harvest:
                source = workspace / harvest
                if source.is_dir():
                    destination = Path(self.audit_dir or self.runtime.root) / (
                        _SAFE_LABEL.sub("_", label) + f".a{attempt}.workspace"
                    )
                    copy_regular_tree(source, destination)
                    reply.workspace = destination
            self._calls.append(reply)
            return reply
        failure = Reply(
            label=label,
            text="",
            ok=False,
            attempts=tries,
            channel=self.spec.kind,
            error=last[:500],
            cost_usd=spent,
        )
        self._calls.append(failure)
        raise ProposerError(
            f"[{label}] native {self.spec.kind}: {last or 'no usable reply'}",
            attempts=tries,
            cost_usd=spent,
        )


# ----- independent validation ------------------------------------------------------------


def _check_sample(result: runner.CommandResult, excerpt: Callable[[str, str], dict]) -> dict:
    return {
        "returncode": result.returncode,
        "timed_out": result.timed_out,
        **excerpt(result.stdout, result.stderr),
        "wall_seconds": result.wall_seconds,
        "error": "output_limit" if result.output_limited else "",
    }


def _failed_sample(reason: str) -> dict:
    return {"returncode": -1, "timed_out": False, "wall_seconds": 0.0, "error": reason[:200]}


def validate(
    runtime: NativeRuntime,
    *,
    baseline: dict[str, str],
    candidate: dict[str, str],
    prompt: str,
    materialize: Callable[[Path, dict[str, str]], None],
    excerpt: Callable[[str, str], dict],
    protected: dict[str, bytes] | None = None,
    check: Callable[..., runner.CommandResult] | None = None,
) -> dict[str, Any]:
    """Fresh, interleaved rollouts of both trees, then the approved checks on each result.

    Each validation repetition is one independent native rollout per tree; every
    approved check runs once, network-denied, against that rollout's workspace.
    Repetitions therefore expose model variability, which the existing evidence
    rules classify as indeterminate. A failed or unverifiable rollout yields an
    errored sample, never a pass. ``protected`` files (the approved acceptance
    tests) are restored to their snapshot bytes before every check, so a rollout
    cannot pass by editing the tests; each restoration is recorded.
    """
    protected = dict(protected or {})
    tampered: dict[str, list[str]] = {}
    originals: dict[str, frozenset[str]] = {}
    for name, tree in (("baseline", baseline), ("candidate", candidate)):
        probe = runtime.unique_dir("originals", name)
        materialize(probe / "files", tree)
        originals[name] = frozenset(file_map(probe / "files"))
        shutil.rmtree(probe, ignore_errors=True)
    config = runtime.config
    repetitions = config.validation_repetitions
    checker = check or runner.run_isolated
    order = [
        (name, index) for index in range(1, repetitions + 1) for name in ("baseline", "candidate")
    ]
    trees = {"baseline": baseline, "candidate": candidate}
    samples: dict[str, list[list[dict]]] = {
        name: [[] for _ in config.validation_commands] for name in trees
    }
    complete = {"baseline": True, "candidate": True}
    run_dirs: dict[str, Path | None] = {}

    def one(item: tuple[str, int]) -> tuple[str, int, Path | None, str]:
        name, index = item
        try:
            directory = runtime.rollout(
                "validation", f"validate-{name}{index}", trees[name], prompt, materialize
            )
            return name, index, directory, ""
        except HarnessError as exc:
            return name, index, None, exc.code
        except OSError:
            return name, index, None, "execution_failed"

    width = max(1, min(2, config.budget.max_concurrency))
    with ThreadPoolExecutor(max_workers=width) as pool:
        finished = list(pool.map(one, order))
    for name, index, directory, failure in finished:
        run_dirs[f"{name}{index}"] = directory
        result: dict[str, Any] = {}
        if directory is not None:
            try:
                result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                result = {}
        rollout_ok = directory is not None and result.get("complete") is True
        complete[name] = complete[name] and rollout_ok
        for position, argv in enumerate(config.validation_commands):
            if directory is None or not rollout_ok:
                samples[name][position].append(_failed_sample(failure or "rollout_incomplete"))
                continue
            remaining = runtime.budget.remaining()
            if runtime.budget.cancel.is_set():
                samples[name][position].append(
                    _failed_sample(runtime.budget.stop_code or "cancelled")
                )
                continue
            if remaining < 1:
                samples[name][position].append(_failed_sample("budget_exhausted"))
                continue
            target = directory / f"check-{position}"
            try:
                copy_regular_tree(directory / "workspace", target)
                restored = _restore(target, protected, originals[name])
                if restored:
                    tampered[f"{name}{index}"] = restored
                outcome = checker(
                    argv,
                    target,
                    runner.RunnerPolicy(
                        max_wall_seconds=min(remaining, 3600),
                        max_output_bytes=config.budget.max_output_bytes,
                    ),
                    cancel=runtime.budget.cancel,
                )
                samples[name][position].append(_check_sample(outcome, excerpt))
            except HarnessError as exc:
                samples[name][position].append(_failed_sample(exc.code))
            except OSError:
                samples[name][position].append(_failed_sample("execution_failed"))
            finally:
                shutil.rmtree(target, ignore_errors=True)
    rows = {}
    for name in trees:
        rows[name] = [
            {
                "argv": list(argv),
                "samples": collected,
                "returncode": next(
                    (sample["returncode"] for sample in collected if sample["returncode"]), 0
                ),
                "timed_out": any(sample["timed_out"] for sample in collected),
                "error": next((sample["error"] for sample in collected if sample["error"]), ""),
            }
            for argv, collected in zip(config.validation_commands, samples[name], strict=True)
        ]
    return {
        "baseline": rows["baseline"],
        "candidate": rows["candidate"],
        "baseline_run_complete": complete["baseline"],
        "candidate_run_complete": complete["candidate"],
        "protected_inputs_restored": tampered,
        "run_dirs": run_dirs,
    }


def _restore(
    root: Path, protected: dict[str, bytes], originals: frozenset[str] = frozenset()
) -> list[str]:
    """Overwrite protected files with their approved bytes; return those that differed.

    Files the rollout added inside a protected file's (non-root) directory, such as a
    new ``conftest.py`` next to the tests, are removed as well and reported.
    """
    restored = []
    directories = {
        str(Path(relative).parent) for relative in protected if Path(relative).parent != Path(".")
    }
    for directory in sorted(directories):
        base = root / directory
        if not base.is_dir() or base.is_symlink():
            continue
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(root).as_posix()
            if (path.is_file() or path.is_symlink()) and relative not in originals:
                path.unlink()
                restored.append("removed:" + relative)
    for relative, content in sorted(protected.items()):
        target = root / relative
        current = None
        if target.is_file() and not target.is_symlink():
            current = target.read_bytes()
        if current == content:
            continue
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise HarnessError(f"Protected input was replaced by a non-file: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists():
            target.unlink()
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        os.chmod(target, 0o644)
        restored.append(relative)
    return restored
