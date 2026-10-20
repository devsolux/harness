"""Fail-closed Linux execution for approved, already staged project snapshots.

This module owns OS confinement and subprocess supervision. The project adapter owns
which source files enter the snapshot and which acceptance commands were approved.
Offline checks run without any network. Native host sessions (``run_native``) run
in the same Bubblewrap boundary with no network namespace access; their only route
out is a loopback forwarder to a host-side provider gateway socket. The gateway, not
this module, holds credentials and enforces provider request and spending limits.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Mapping, Sequence

from .errors import HarnessError

_MAX_OUTPUT = 2 * 1024 * 1024
_MAX_NATIVE_OUTPUT = 32 * 1024 * 1024
_MAX_SNAPSHOT = 256 * 1024 * 1024
_SYSTEM_PATH = "/usr/bin:/bin"
_NATIVE_PATH = "/usr/local/bin:/usr/bin:/bin"
GATEWAY_SOCKET = "/run/harness/gateway.sock"
GATEWAY_PORT = 47110
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
_FORBIDDEN_ENV = frozenset(
    {
        "PATH",
        "HOME",
        "TMPDIR",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "NODE_OPTIONS",
        "NODE_PATH",
        "BASH_ENV",
        "ENV",
        "GIT_CONFIG_GLOBAL",
        "GIT_CONFIG_NOSYSTEM",
    }
)
_RUNTIME_PATHS = ("/usr/bin", "/bin", "/usr/lib", "/lib", "/usr/lib64", "/lib64")
_SAFE_ENV = {
    "PATH": _SYSTEM_PATH,
    "HOME": "/home/harness",
    "XDG_CONFIG_HOME": "/home/harness/.config",
    "XDG_DATA_HOME": "/home/harness/.local/share",
    "XDG_CACHE_HOME": "/home/harness/.cache",
    "CODEX_HOME": "/home/harness/.codex",
    "CLAUDE_CONFIG_DIR": "/home/harness/.claude",
    "TMPDIR": "/tmp",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "TZ": "UTC",
    "NO_COLOR": "1",
    "TERM": "dumb",
    "PYTHONNOUSERSITE": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "core.hooksPath",
    "GIT_CONFIG_VALUE_0": "/dev/null",
}


def _bounded_integer(name: str, value: int, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise HarnessError(f"{name} must be an integer between {minimum} and {maximum}.")


@dataclass(frozen=True)
class RunnerPolicy:
    """Resource policy; memory is per process, file size is per regular file.

    ``max_processes`` uses Linux's per-real-user RLIMIT_NPROC. It counts threads
    and existing processes for that user, so an already busy account can fail
    sooner than the configured limit. This runner refuses root execution.
    Each private tmpfs is separately bounded by ``tmpfs_bytes`` (default:
    ``max_file_bytes``). This is not an aggregate cgroup memory quota. Explicit
    toolchain mounts are trusted code and their contents will be readable by the
    sandbox. ``cpu_seconds`` defaults to the wall budget plus one second; native
    multi-threaded host CLIs need a larger CPU-time allowance than wall time.
    """

    max_wall_seconds: float = 120
    max_output_bytes: int = 256 * 1024
    max_processes: int = 128
    max_memory_mb: int = 512
    max_file_bytes: int = 16 * 1024 * 1024
    read_only_paths: tuple[str, ...] = ()
    max_open_files: int = 128
    tmpfs_bytes: int | None = None
    cpu_seconds: int | None = None

    def __post_init__(self) -> None:
        wall = self.max_wall_seconds
        if (
            isinstance(wall, bool)
            or not isinstance(wall, (int, float))
            or not math.isfinite(wall)
            or not 0.05 <= wall <= 3600
        ):
            raise HarnessError("max_wall_seconds must be finite and between 0.05 and 3600.")
        _bounded_integer("max_output_bytes", self.max_output_bytes, 1024, _MAX_OUTPUT)
        _bounded_integer("max_processes", self.max_processes, 8, 4096)
        _bounded_integer("max_memory_mb", self.max_memory_mb, 64, 16_384)
        _bounded_integer("max_file_bytes", self.max_file_bytes, 1024, 64 * 1024 * 1024)
        _bounded_integer("max_open_files", self.max_open_files, 16, 65_536)
        if self.tmpfs_bytes is not None:
            _bounded_integer("tmpfs_bytes", self.tmpfs_bytes, 1024, 4 * 1024 * 1024 * 1024)
        if self.cpu_seconds is not None:
            _bounded_integer("cpu_seconds", self.cpu_seconds, 1, 86_400)
        if not isinstance(self.read_only_paths, tuple) or len(self.read_only_paths) > 16:
            raise HarnessError("read_only_paths must be a tuple of at most 16 toolchain paths.")
        object.__setattr__(
            self,
            "read_only_paths",
            tuple(str(_toolchain_path(raw)) for raw in self.read_only_paths),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    wall_seconds: float
    timed_out: bool = False
    output_limited: bool = False
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and not self.timed_out
            and not self.output_limited
            and not self.cancelled
        )

    def to_dict(self) -> dict:
        return {**asdict(self), "ok": self.ok}


@dataclass(frozen=True)
class SandboxStatus:
    available: bool
    reason: str
    binary: str | None = None
    mechanism: str = "bubblewrap"

    def to_dict(self) -> dict:
        return asdict(self)


def _validate_argv(
    argv: Sequence[str], *, max_items: int = 256, max_bytes: int = 128 * 1024
) -> list[str]:
    if (
        not isinstance(argv, Sequence)
        or isinstance(argv, (str, bytes))
        or not argv
        or len(argv) > max_items
    ):
        raise HarnessError(
            f"An explicit, nonempty argv sequence with at most {max_items} items is required."
        )
    if any(not isinstance(arg, str) or "\x00" in arg for arg in argv) or not argv[0]:
        raise HarnessError("Command arguments must be strings without NUL bytes.")
    try:
        size = sum(len(arg.encode("utf-8")) + 1 for arg in argv)
    except UnicodeEncodeError as exc:
        raise HarnessError("Command arguments must be valid UTF-8 text.") from exc
    if size > max_bytes:
        raise HarnessError(
            f"Command arguments exceed the {max_bytes} byte limit; pass text on stdin."
        )
    return list(argv)


def _kill_process_group(process: subprocess.Popen[bytes]) -> None:
    """Reap the supervisor; a bwrap PID namespace also kills escaped child groups."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=0.2)
    except subprocess.TimeoutExpired:
        pass
    # A leader may have exited while its descendants still retain the pipes.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=2)


def _decode_bounded(raw: bytes | bytearray, maximum: int) -> str:
    # Replacement characters can expand invalid UTF-8; bound the resulting text too.
    return (
        raw.decode("utf-8", errors="replace")
        .encode("utf-8")[:maximum]
        .decode("utf-8", errors="ignore")
    )


def _run_bounded(
    argv: Sequence[str],
    *,
    timeout: float,
    max_output: int,
    stdin: str = "",
    cancel: threading.Event | None = None,
) -> CommandResult:
    """Supervise a trusted launcher; this private helper is NOT a sandbox itself.

    ``cancel`` lets another thread (a signal handler, a tripped provider gateway or
    an exhausted run budget) terminate the supervised process group promptly.
    """
    # The already validated payload is wrapped in namespace/environment/mount
    # arguments. Do not accidentally apply its 256-item cap to that expansion.
    command = _validate_argv(argv, max_items=2048, max_bytes=2 * 1024 * 1024)
    if not isinstance(stdin, str) or len(stdin.encode("utf-8")) > _MAX_OUTPUT:
        raise HarnessError("stdin must be text no larger than 2 MiB.")
    if cancel is not None and cancel.is_set():
        return CommandResult(-signal.SIGTERM, "", "", 0.0, cancelled=True)
    incoming = memoryview(stdin.encode("utf-8"))
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE if incoming else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd="/",
            env=dict(_SAFE_ENV),
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        raise HarnessError(
            f"Cannot start the isolated command: {exc}", code="execution_failed"
        ) from exc
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    total = 0
    timed_out = False
    output_limited = False
    cancelled = False
    input_stream = process.stdin
    output_stream = process.stdout
    error_stream = process.stderr
    try:
        if output_stream is None or error_stream is None:
            raise HarnessError(
                "The isolated launcher did not expose its output pipes.", "execution_failed"
            )
        with selectors.DefaultSelector() as selector:
            for name, stream in (("stdout", output_stream), ("stderr", error_stream)):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            if incoming:
                if input_stream is None:
                    raise HarnessError(
                        "The isolated launcher did not expose its input pipe.", "execution_failed"
                    )
                os.set_blocking(input_stream.fileno(), False)
                selector.register(input_stream, selectors.EVENT_WRITE, "stdin")
            while selector.get_map():
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    timed_out = True
                    break
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
                ready = selector.select(min(remaining, 0.1))
                for key, _ in ready:
                    if key.data == "stdin":
                        if input_stream is None:
                            raise HarnessError(
                                "An unavailable input pipe was selected.", "execution_failed"
                            )
                        try:
                            written = os.write(key.fd, incoming[:65_536])
                            incoming = incoming[written:]
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            incoming = memoryview(b"")
                        if not incoming:
                            selector.unregister(input_stream)
                            input_stream.close()
                        continue
                    try:
                        chunk = os.read(key.fd, 65_536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    retained = min(len(chunk), max_output - total)
                    buffers[key.data].extend(chunk[:retained])
                    total += retained
                    if retained < len(chunk):
                        output_limited = True
                        break
                if output_limited:
                    break
            if timed_out or output_limited or cancelled:
                _kill_process_group(process)
            else:
                # Pipes closed; the leader may still run. Keep honoring cancellation.
                while True:
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        timed_out = True
                        _kill_process_group(process)
                        break
                    try:
                        process.wait(timeout=max(0.001, min(remaining, 0.1)))
                        break
                    except subprocess.TimeoutExpired:
                        if cancel is not None and cancel.is_set():
                            cancelled = True
                            _kill_process_group(process)
                            break
    except BaseException:
        _kill_process_group(process)
        raise
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()
    if (
        sum(len(raw.decode("utf-8", errors="replace").encode("utf-8")) for raw in buffers.values())
        > max_output
    ):
        output_limited = True
    stdout = _decode_bounded(buffers["stdout"], max_output)
    stderr = _decode_bounded(buffers["stderr"], max_output - len(stdout.encode("utf-8")))
    return CommandResult(
        returncode=process.returncode,
        stdout=stdout,
        stderr=stderr,
        wall_seconds=round(time.monotonic() - started, 6),
        timed_out=timed_out,
        output_limited=output_limited,
        cancelled=cancelled,
    )


def _system_executable(name: str) -> str | None:
    """Only system-managed launchers may establish the security boundary."""
    raw = shutil.which(name, path=_SYSTEM_PATH)
    if raw is None:
        return None
    path = Path(raw).resolve()
    try:
        info = path.stat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        return None
    if any(parent.stat().st_uid != 0 or parent.stat().st_mode & 0o022 for parent in path.parents):
        return None
    return str(path)


def _toolchain_path(raw: str) -> Path:
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise HarnessError("Toolchain mounts must be absolute path strings.")
    lexical = Path(raw)
    if not lexical.is_absolute() or ".." in lexical.parts:
        raise HarnessError("Toolchain mounts must be absolute paths without traversal.")
    try:
        path = lexical.resolve(strict=True)
    except OSError as exc:
        raise HarnessError(f"Toolchain mount does not exist: {raw}") from exc
    # Never turn an arbitrary host filesystem or home into a runtime mount.
    roots = (Path("/usr"), Path("/lib"), Path("/lib64"), Path("/opt"))
    if not any(path.is_relative_to(root) and path != root for root in roots):
        raise HarnessError("Explicit toolchain mounts must be below /usr, /lib, /lib64 or /opt.")
    _trusted_runtime_directory(path)
    return path


def _trusted_runtime_directory(path: Path) -> None:
    """A trusted leaf cannot be safely mounted through replaceable ancestors."""
    try:
        for component in (path, *path.parents):
            info = component.stat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise HarnessError(
                    "Toolchain mounts and their ancestors must be root-owned directories "
                    "without public writes."
                )
    except OSError as exc:
        raise HarnessError("Cannot verify the trusted runtime directory.") from exc


def sandbox_visible(path: Path) -> bool:
    """Whether a resolved host path lies where native sessions can see it.

    Sessions mount the runtime directories and, for an executable below ``/opt``,
    its own directory. Anything else on the host (``/usr/local`` included) is absent
    inside the sandbox, so a CLI there passes the ownership check and then fails to
    start.
    """
    roots = [Path(raw).resolve() for raw in _RUNTIME_PATHS] + [Path("/opt")]
    return any(path.is_relative_to(root) for root in roots)


def _validated_workspace(workspace: Path, policy: RunnerPolicy) -> Path:
    lexical = Path(workspace).absolute()
    try:
        root = lexical.resolve(strict=True)
        info = lexical.lstat()
    except OSError as exc:
        raise HarnessError("The staged workspace does not exist.") from exc
    if lexical != root or not stat.S_ISDIR(info.st_mode):
        raise HarnessError("The staged workspace must be a canonical directory without symlinks.")
    if root == Path("/") or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise HarnessError("The staged workspace must be private and owned by the current user.")
    count = 0
    total = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            entry = Path(directory) / name
            info = entry.lstat()
            count += 1
            if count > 10_000:
                raise HarnessError("The staged workspace exceeds 10,000 filesystem entries.")
            if stat.S_ISDIR(info.st_mode):
                if info.st_uid != os.getuid() or info.st_mode & 0o022:
                    raise HarnessError(
                        "Staged directories must be owned and not publicly writable."
                    )
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HarnessError("Staged files cannot be symlinks, hard links or special files.")
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise HarnessError("Staged files must be owned and not publicly writable.")
            total += info.st_size
            if info.st_size > policy.max_file_bytes or total > _MAX_SNAPSHOT:
                raise HarnessError("The staged workspace exceeds the file or 256 MiB snapshot cap.")
    return root


def _writable_files(root: Path, names: tuple[str, ...]) -> list[tuple[Path, str]]:
    if not isinstance(names, tuple) or len(names) > 256:
        raise HarnessError("writable_paths must be a tuple of at most 256 relative filenames.")
    result = []
    for name in names:
        if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
            raise HarnessError("Writable paths must be exact POSIX-relative file names.")
        relative = PurePosixPath(name)
        if relative.is_absolute() or any(part in ("", ".", "..") for part in name.split("/")):
            raise HarnessError("Writable paths cannot be absolute or contain traversal.")
        path = root / name
        if path.is_symlink() or not path.is_file() or path.resolve() != path:
            raise HarnessError("Every writable path must be an existing staged regular file.")
        if path.stat().st_nlink != 1:
            raise HarnessError("Writable paths cannot be hard links.")
        result.append((path, "/workspace/" + name))
    if len({name for _, name in result}) != len(result):
        raise HarnessError("Writable paths must be unique.")
    return result


def _mounted_command(argv: Sequence[str], root: Path, policy: RunnerPolicy) -> list[str]:
    command = _validate_argv(argv)
    executable = Path(command[0])
    toolchains = tuple(_toolchain_path(path) for path in policy.read_only_paths)
    if executable.is_absolute():
        if executable.is_relative_to("/workspace"):
            resolved = root / executable.relative_to("/workspace")
        else:
            resolved = executable.resolve()
    elif "/" in command[0]:
        if ".." in executable.parts:
            raise HarnessError("Executable paths cannot traverse outside the workspace.")
        resolved = (root / executable).resolve()
    else:
        search = _SYSTEM_PATH + ":" + ":".join(str(path) for path in toolchains)
        found = shutil.which(command[0], path=search)
        if found is None:
            raise HarnessError(f"Command is not in the approved toolchain: {command[0]}")
        resolved = Path(found).resolve()
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        raise HarnessError("The command executable is missing or not executable.")
    if resolved.is_relative_to(root):
        command[0] = "/workspace/" + resolved.relative_to(root).as_posix()
    elif any(
        resolved.is_relative_to(Path(path).resolve()) for path in (*_RUNTIME_PATHS, *toolchains)
    ):
        command[0] = str(resolved)
    else:
        raise HarnessError("The executable is outside the staged workspace and approved toolchain.")
    return command


def check_limits(policy: RunnerPolicy) -> dict:
    """The contract an approved check runs under, for previews; nothing is executed."""
    return {
        "network": "none",
        "workspace": "/workspace, a read-only staged copy of the approved inputs; write "
        "under /tmp or $HOME",
        "path": _SYSTEM_PATH,
        "mounted_system_directories": list(_RUNTIME_PATHS),
        "address_space_bytes_per_process": policy.max_memory_mb * 1024 * 1024,
        "processes_per_real_user": policy.max_processes,
        "max_file_bytes": policy.max_file_bytes,
        "tmpfs_bytes_each": policy.tmpfs_bytes or policy.max_file_bytes,
        "open_files_per_process": policy.max_open_files,
        "cpu_seconds": "wall seconds plus one",
        "wall_seconds": "the remaining run budget, at most 3600 per check",
        "max_output_bytes": policy.max_output_bytes,
        "environment": {"TZ": "UTC", "LANG": "C.UTF-8", "HOME": "/home/harness"},
        "failure_semantics": "a timeout, a signal or an output flood is a failed sample, "
        "never a pass",
    }


def check_command_preflight(
    argv: Sequence[str], staged: Mapping[str, int] | None
) -> str | None:
    """Why an approved check could not start in the sandbox, or ``None``.

    A static mirror of :func:`_mounted_command` for previews. A bare name must
    resolve under the sandbox PATH on this host, because the sandbox mounts this
    host's system directories; a workspace-relative path must be an executable
    approved input (``staged`` maps approved relative paths to their modes, and
    ``None`` leaves that check to a run that has a snapshot); an absolute path must
    exist in a mounted system directory. Nothing is executed.
    """
    try:
        command = _validate_argv(argv)
    except HarnessError as exc:
        return str(exc)
    name = command[0]
    if name.startswith("/") and not name.startswith("/workspace/"):
        path = Path(name)
        if ".." in path.parts:
            return "the executable path traverses with '..'"
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return (
                f"{name} does not exist on this host, and the sandbox mounts this host's "
                "system directories"
            )
        mounted = [Path(raw).resolve() for raw in _RUNTIME_PATHS]
        if not any(resolved.is_relative_to(root) for root in mounted):
            return (
                f"{name} resolves to {resolved}, outside the directories the sandbox "
                f"mounts ({', '.join(_RUNTIME_PATHS)})"
            )
        if not resolved.is_file() or not os.access(resolved, os.X_OK):
            return f"{name} is not an executable regular file"
        return None
    if "/" in name:
        relative = name[len("/workspace/") :] if name.startswith("/workspace/") else name
        if relative.startswith("./"):
            relative = relative[2:]
        if not relative or ".." in PurePosixPath(relative).parts:
            return "the executable path traverses outside the workspace"
        if staged is None:
            return None
        mode = staged.get(relative)
        if mode is None:
            return f"{relative} is not an approved input, so it is not staged in the workspace"
        if not mode & 0o111:
            return f"{relative} is staged without an executable bit"
        return None
    if shutil.which(name, path=_SYSTEM_PATH) is None:
        return (
            f"{name} is not found under {_SYSTEM_PATH} on this host, and the sandbox "
            "mounts only this host's system directories"
        )
    return None


def _sandbox_argv(
    command: Sequence[str],
    root: Path,
    policy: RunnerPolicy,
    *,
    bwrap: str,
    prlimit: str,
    writable: list[tuple[Path, str]],
    writable_root: bool = False,
    extra_env: Mapping[str, str] | None = None,
    extra_binds: Sequence[tuple[str, str]] = (),
    extra_ro_files: Sequence[tuple[str, str]] = (),
    path_env: str = _SYSTEM_PATH,
) -> list[str]:
    """Wrap ``command`` in prlimit + Bubblewrap.

    The defaults are the offline acceptance profile: a read-only staged source tree.
    ``writable_root`` is used only for native host sessions on a private staged copy,
    never the live project. ``extra_binds`` carry exact files (the gateway socket);
    ``extra_ro_files`` carry synthetic private files such as a minimal passwd.
    """
    cpu = str(policy.cpu_seconds or math.ceil(policy.max_wall_seconds) + 1)
    tmpfs = policy.tmpfs_bytes or policy.max_file_bytes
    args = [
        prlimit,
        f"--as={policy.max_memory_mb * 1024 * 1024}",
        f"--nproc={policy.max_processes}",
        f"--fsize={policy.max_file_bytes}",
        f"--nofile={policy.max_open_files}",
        "--core=0",
        f"--cpu={cpu}",
        "--",
        bwrap,
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--hostname",
        "harness",
    ]
    for raw in (*_RUNTIME_PATHS, *policy.read_only_paths):
        if Path(raw).exists():
            source = Path(raw).resolve(strict=True)
            _trusted_runtime_directory(source)
            args.extend(("--ro-bind", str(source), raw))
    args.extend(("--dir", "/etc"))
    if Path("/etc/ld.so.cache").is_file():
        args.extend(("--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"))
    for source, target in extra_ro_files:
        args.extend(("--ro-bind", source, target))
    args.extend(("--proc", "/proc", "--dev", "/dev", "--dir", "/home"))
    for target in ("/home/harness", "/tmp"):
        args.extend(("--size", str(tmpfs), "--tmpfs", target))
    for target in (".config", ".local/share", ".cache", ".codex", ".claude"):
        args.extend(("--dir", "/home/harness/" + target))
    args.extend(("--bind" if writable_root else "--ro-bind", str(root), "/workspace"))
    for source, target in writable:
        args.extend(("--bind", str(source), target))
    for source, target in extra_binds:
        args.extend(("--dir", str(PurePosixPath(target).parent), "--bind", source, target))
    environment = {**_SAFE_ENV, "PATH": path_env, **(extra_env or {})}
    for key, value in environment.items():
        args.extend(("--setenv", key, value))
    args.extend(("--chdir", "/workspace", "--remount-ro", "/dev", "--remount-ro", "/"))
    return [*args, "--", *command]


def probe_sandbox(*, timeout: float = 5) -> SandboxStatus:
    """Actually exercise namespaces and isolation; presence of bwrap is insufficient."""
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or not 0 < timeout <= 5
    ):
        raise HarnessError("The sandbox probe timeout must be finite and between 0 and 5 seconds.")
    if sys.platform != "linux":
        return SandboxStatus(False, "Only Linux has an implemented project runner.")
    bwrap = _system_executable("bwrap")
    prlimit = _system_executable("prlimit")
    if bwrap is None or prlimit is None:
        return SandboxStatus(False, "System-managed bubblewrap and prlimit are required.", bwrap)
    if os.getuid() == 0 or os.geteuid() == 0:
        return SandboxStatus(
            False,
            "Root execution is disabled: RLIMIT_NPROC cannot provide the required process bound. "
            "Run Harness as an unprivileged Linux user with working user namespaces.",
            bwrap,
        )
    try:
        namespaces = [os.readlink(f"/proc/self/ns/{name}") for name in ("net", "pid", "mnt")]
        with tempfile.TemporaryDirectory(
            prefix="harness-probe-", dir=os.path.realpath(tempfile.gettempdir())
        ) as temporary:
            parent = Path(temporary)
            workspace = parent / "workspace"
            workspace.mkdir(mode=0o700)
            sentinel = parent / "host-only.txt"
            sentinel.write_text("not mounted", encoding="utf-8")
            script = (
                'set -eu; test "$HOME" = /home/harness; test ! -e "$1"; '
                'test "$(readlink /proc/self/ns/net)" != "$2"; '
                'test "$(readlink /proc/self/ns/pid)" != "$3"; '
                'test "$(readlink /proc/self/ns/mnt)" != "$4"; '
                "test ! -w /workspace; test ! -e /etc/passwd; printf harness-sandbox-ok"
            )
            command = ["/bin/sh", "-c", script, "harness-probe", str(sentinel), *namespaces]
            policy = RunnerPolicy(max_wall_seconds=max(0.05, timeout))
            argv = _sandbox_argv(
                command, workspace, policy, bwrap=bwrap, prlimit=prlimit, writable=[]
            )
            result = _run_bounded(argv, timeout=timeout, max_output=4096)
    except (OSError, HarnessError) as exc:
        return SandboxStatus(False, f"Sandbox probe failed: {exc}", bwrap)
    if not result.ok or result.stdout != "harness-sandbox-ok":
        detail = (
            "the probe exceeded its wall-time budget"
            if result.timed_out
            else result.stderr.strip()[:1000] or "namespace/isolation assertions failed"
        )
        return SandboxStatus(False, f"Sandbox probe failed: {detail}", bwrap)
    return SandboxStatus(True, "Network, PID and mount isolation probe passed.", bwrap)


_CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")
_CGROUP_TOKENS = ("docker", "containerd", "podman", "libpod", "kubepods")
# Known Bubblewrap failures and the exact, narrow remedy for each. Advice only: no
# message here changes what the probe accepts.
_SANDBOX_ADVICE = (
    (
        "Can't mount proc",
        "The container masks /proc paths, so Bubblewrap cannot mount its private /proc. "
        "Start the container with --security-opt systempaths=unconfined (harness-docker "
        "and the make docker-* targets do).",
    ),
    (
        "No permissions to create new namespace",
        "A seccomp profile blocks the namespace syscalls an unprivileged Bubblewrap needs. "
        "Inside Docker, start the container with --security-opt seccomp=unconfined; the "
        "kernel must still allow unprivileged user namespaces.",
    ),
    (
        "pivot_root",
        "A seccomp profile blocks pivot_root; adding CAP_SYS_ADMIN does not help and is "
        "not needed. Inside Docker, start the container with --security-opt "
        "seccomp=unconfined.",
    ),
    (
        "RTM_NEWADDR",
        "AppArmor restricts unprivileged user namespaces on this host (Ubuntu 23.10 and "
        "later). Load an AppArmor profile that allows userns for /usr/bin/bwrap, or, "
        "through harness-docker, load one for the container and pass "
        "HARNESS_DOCKER_RUN_ARGS='--security-opt apparmor=PROFILE'.",
    ),
)
# The way out on hosts without a usable Linux sandbox; no checkout is needed for it.
_WORKSPACE_IMAGE = (
    "Run the same command through the Linux workspace image instead: build it once with "
    "`harness-docker build` (and again after every Harness upgrade), then run "
    "`harness-docker COMMAND ...`."
)


def container_context() -> dict:
    """Whether this process appears to run inside a container, and the evidence (read-only)."""
    evidence = [marker for marker in _CONTAINER_MARKERS if Path(marker).exists()]
    try:
        cgroup = Path("/proc/1/cgroup").read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        cgroup = ""
    if any(token in cgroup for token in _CGROUP_TOKENS):
        evidence.append("/proc/1/cgroup")
    return {"detected": bool(evidence), "evidence": evidence}


def sandbox_advice(status: SandboxStatus) -> list[str]:
    """Why a failed probe failed and what would make it pass; never a fallback."""
    if status.available:
        return []
    advice = [text for needle, text in _SANDBOX_ADVICE if needle in status.reason]
    if sys.platform != "linux":
        advice.append("This host has no Linux sandbox. " + _WORKSPACE_IMAGE)
    elif status.reason.startswith("System-managed bubblewrap and prlimit"):
        advice.append(
            "Install the distribution's bubblewrap and util-linux packages (root-owned "
            "system binaries), or " + _WORKSPACE_IMAGE[0].lower() + _WORKSPACE_IMAGE[1:]
        )
    return advice


def run_isolated(
    argv: Sequence[str],
    workspace: Path,
    policy: RunnerPolicy,
    *,
    writable_paths: tuple[str, ...] = (),
    stdin: str = "",
    cancel: threading.Event | None = None,
) -> CommandResult:
    """Run an approved command against a snapshot, with no network or host secrets.

    ``workspace`` must be a private snapshot, never the live project. It is mounted
    read-only; writable paths are existing exact regular files. Those file binds
    support in-place writes, not atomic replacement via rename. Temporary output
    belongs in the isolated HOME or /tmp. No fallback executes outside bwrap.
    """
    if not isinstance(policy, RunnerPolicy):
        raise HarnessError("A validated RunnerPolicy is required.")
    started = time.monotonic()
    deadline = started + policy.max_wall_seconds
    root = _validated_workspace(workspace, policy)
    writable = _writable_files(root, writable_paths)
    command = _mounted_command(argv, root, policy)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HarnessError(
            "The command wall-time budget was exhausted during staging.", "budget_exhausted"
        )
    status = probe_sandbox(timeout=min(5, remaining))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HarnessError(
            "The command wall-time budget was exhausted during preflight.", "budget_exhausted"
        )
    if not status.available:
        raise HarnessError(status.reason, code="sandbox_unavailable", details=status.to_dict())
    # Recheck security launchers rather than trusting a cached preflight result.
    bwrap = _system_executable("bwrap")
    prlimit = _system_executable("prlimit")
    if bwrap is None or prlimit is None:
        raise HarnessError("Sandbox launchers changed after preflight.", code="sandbox_unavailable")
    launch = _sandbox_argv(command, root, policy, bwrap=bwrap, prlimit=prlimit, writable=writable)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HarnessError(
            "The command wall-time budget was exhausted before launch.", "budget_exhausted"
        )
    result = _run_bounded(
        launch,
        timeout=remaining,
        max_output=policy.max_output_bytes,
        stdin=stdin,
        cancel=cancel,
    )
    return replace(result, wall_seconds=round(time.monotonic() - started, 6))


def trusted_native_executable(raw: str) -> Path:
    """Admit only a root-owned, non-writable host CLI below /usr or /opt.

    The native CLI runs with the same rights as the sandbox, so its own bytes must
    not be replaceable by the account that runs Harness. User-local installs (for
    example ``~/.local/bin``) are refused instead of being mounted into the sandbox.
    """
    if not isinstance(raw, str) or not raw or "\x00" in raw or not raw.startswith("/"):
        raise HarnessError("native.executable must be an absolute path.")
    lexical = Path(raw)
    if ".." in lexical.parts:
        raise HarnessError("native.executable must not contain traversal.")
    try:
        path = lexical.resolve(strict=True)
        info = path.stat()
    except OSError as exc:
        raise HarnessError(
            f"The native executable does not exist: {raw}", "unsupported_environment"
        ) from exc
    if not any(path.is_relative_to(root) for root in (Path("/usr"), Path("/opt"))):
        raise HarnessError(
            "The native executable must be a system-managed install below /usr or /opt "
            "(user-writable installs cannot be trusted inside the sandbox).",
            "unsupported_environment",
        )
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != 0
        or info.st_mode & 0o022
        or not info.st_mode & 0o111
    ):
        raise HarnessError(
            "The native executable must be a root-owned regular executable without "
            "group/world write permission.",
            "unsupported_environment",
        )
    _trusted_runtime_directory(path.parent)
    if not sandbox_visible(path):
        raise HarnessError(
            f"The native executable resolves to {path}, which the sandbox does not mount. "
            "Install it below /usr/bin, /usr/lib or /usr/lib64 (or /bin, /lib, /lib64), or "
            "below /opt, where its own directory is mounted.",
            "unsupported_environment",
        )
    return path


# Runs as the sandbox's first process: a loopback TCP listener that forwards every
# connection to the bound gateway Unix socket, then the native CLI as its child.
# It holds no credential; the gateway authenticates per-session tokens.
FORWARDER_SOURCE = r"""
import os, signal, socket, subprocess, sys, threading
port, path, argv = int(sys.argv[1]), sys.argv[2], sys.argv[4:]
server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", port))
server.listen(64)
def pump(src, dst, done):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    try:
        dst.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    if done.acquire(blocking=False) is False:
        for item in (src, dst):
            try:
                item.close()
            except OSError:
                pass
def serve():
    while True:
        try:
            client, _ = server.accept()
        except OSError:
            return
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(path)
        except OSError:
            client.close()
            upstream.close()
            continue
        done = threading.Semaphore(1)
        for pair in ((client, upstream), (upstream, client)):
            threading.Thread(target=pump, args=(*pair, done), daemon=True).start()
threading.Thread(target=serve, daemon=True).start()
child = subprocess.Popen(argv)
def forward(number, frame):
    try:
        child.send_signal(number)
    except OSError:
        pass
for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(number, forward)
code = child.wait()
sys.exit(128 - code if code < 0 else code)
"""


def forwarder_argv(command: Sequence[str], *, python: str) -> list[str]:
    """The sandboxed launch: forwarder first, then the exact native argv."""
    return [
        python,
        "-I",
        "-S",
        "-c",
        FORWARDER_SOURCE,
        str(GATEWAY_PORT),
        GATEWAY_SOCKET,
        "--",
        *_validate_argv(command),
    ]


def _native_environment(extra_env: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(extra_env, Mapping) or len(extra_env) > 64:
        raise HarnessError("Native environment must be a bounded mapping.")
    checked = {}
    for key, value in extra_env.items():
        if (
            not isinstance(key, str)
            or not _ENV_NAME.fullmatch(key)
            or key in _FORBIDDEN_ENV
            or not isinstance(value, str)
            or "\x00" in value
            or len(value.encode("utf-8")) > 8192
        ):
            raise HarnessError(f"Unsupported native environment entry: {key!r}")
        checked[key] = value
    return checked


def _passwd_files(directory: Path) -> list[tuple[str, str]]:
    """Synthetic account files so getpwuid() works; nothing from the host /etc."""
    uid, gid = os.getuid(), os.getgid()
    files = {
        "passwd": f"harness:x:{uid}:{gid}:harness:/home/harness:/bin/sh\n",
        "group": f"harness:x:{gid}:\n",
        "hosts": "127.0.0.1 localhost\n",
    }
    result = []
    for name, content in files.items():
        target = directory / name
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(target, 0o444)
        result.append((str(target), f"/etc/{name}"))
    return result


def run_native(
    argv: Sequence[str],
    workspace: Path,
    policy: RunnerPolicy,
    *,
    gateway_socket: Path,
    env: Mapping[str, str],
    max_output: int,
    stdin: str = "",
    cancel: threading.Event | None = None,
) -> CommandResult:
    """Run one native host CLI session against a private writable staged copy.

    The workspace is a private copy (never the live project) mounted read-write so
    the agent can do its task. The network namespace is empty apart from loopback;
    the in-sandbox forwarder connects loopback to ``gateway_socket``. No host home,
    credential store, user configuration, project root or state directory is
    mounted. There is no fallback: failed confinement means no execution.
    """
    if not isinstance(policy, RunnerPolicy):
        raise HarnessError("A validated RunnerPolicy is required.")
    _bounded_integer("max_output", max_output, 4096, _MAX_NATIVE_OUTPUT)
    started = time.monotonic()
    deadline = started + policy.max_wall_seconds
    root = _validated_workspace(workspace, policy)
    socket_path = Path(gateway_socket)
    try:
        info = socket_path.lstat()
    except OSError as exc:
        raise HarnessError(
            "The provider gateway socket is unavailable.", "execution_failed"
        ) from exc
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise HarnessError("The provider gateway path is not a private socket.", "integrity_error")
    if socket_path.is_relative_to(root):
        raise HarnessError("The gateway socket must not live inside the workspace.")
    environment = _native_environment(env)
    command = _validate_argv(argv)
    executable = trusted_native_executable(command[0])
    command[0] = str(executable)
    toolchains = list(policy.read_only_paths)
    if executable.is_relative_to("/opt"):
        toolchains.append(str(executable.parent))
    native_policy = replace(policy, read_only_paths=tuple(dict.fromkeys(toolchains)))
    status = probe_sandbox(timeout=min(5, max(0.05, deadline - time.monotonic())))
    if not status.available:
        raise HarnessError(status.reason, code="sandbox_unavailable", details=status.to_dict())
    bwrap = _system_executable("bwrap")
    prlimit = _system_executable("prlimit")
    python = _system_executable("python3")
    if bwrap is None or prlimit is None:
        raise HarnessError("Sandbox launchers changed after preflight.", code="sandbox_unavailable")
    if python is None:
        raise HarnessError(
            "A system-managed /usr/bin/python3 is required for the in-sandbox gateway forwarder.",
            "unsupported_environment",
        )
    with tempfile.TemporaryDirectory(
        prefix="harness-etc-", dir=os.path.realpath(tempfile.gettempdir())
    ) as private:
        files = _passwd_files(Path(private))
        launch = _sandbox_argv(
            forwarder_argv(command, python=python),
            root,
            native_policy,
            bwrap=bwrap,
            prlimit=prlimit,
            writable=[],
            writable_root=True,
            extra_env=environment,
            extra_binds=[(str(socket_path), GATEWAY_SOCKET)],
            extra_ro_files=files,
            path_env=_NATIVE_PATH,
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HarnessError(
                "The session wall-time budget was exhausted before launch.", "budget_exhausted"
            )
        result = _run_bounded(
            launch, timeout=remaining, max_output=max_output, stdin=stdin, cancel=cancel
        )
    return replace(result, wall_seconds=round(time.monotonic() - started, 6))


def native_session_policy(wall_seconds: float) -> RunnerPolicy:
    """Resource policy for one native CLI session (Node/Bun/Rust host binaries).

    RLIMIT_AS is virtual address space, which JavaScript runtimes reserve
    generously; RLIMIT_NPROC is per real user. CPU time is allowed to exceed wall
    time because host CLIs are multi-threaded. Wall time remains the hard bound.
    """
    wall = float(wall_seconds)
    return RunnerPolicy(
        max_wall_seconds=wall,
        max_output_bytes=_MAX_OUTPUT,
        max_processes=1024,
        max_memory_mb=16_384,
        max_file_bytes=64 * 1024 * 1024,
        max_open_files=4096,
        tmpfs_bytes=1024 * 1024 * 1024,
        cpu_seconds=min(86_400, math.ceil(wall * 8) + 1),
    )


def probe_native_host(executable: str, *, timeout: float = 20) -> dict:
    """Identify a trusted native CLI by running ``--version`` inside the sandbox."""
    path = trusted_native_executable(executable)
    toolchains = (str(path.parent),) if path.is_relative_to("/opt") else ()
    policy = replace(native_session_policy(timeout), read_only_paths=toolchains)
    with tempfile.TemporaryDirectory(
        prefix="harness-host-", dir=os.path.realpath(tempfile.gettempdir())
    ) as temporary:
        result = run_isolated([str(path), "--version"], Path(temporary), policy)
    if not result.ok or not result.stdout.strip():
        raise HarnessError(
            "The native executable did not report a version inside the sandbox: "
            + (result.stderr.strip()[:300] or f"exit {result.returncode}"),
            "unsupported_environment",
        )
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {
        "executable": str(path),
        "version": result.stdout.strip().splitlines()[0][:256],
        "sha256": digest.hexdigest(),
    }


def host_info(host: str, executable: str | None = None) -> dict:
    """Detect the requested CLI and report only verified capabilities.

    Metadata inspection never starts an unsandboxed CLI or reads provider stores.
    Only a root-owned system install can be mounted into the native sandbox.
    """
    if host not in ("codex", "claude"):
        raise HarnessError("target_host must be codex or claude.")
    found = executable or shutil.which(host)
    report = {
        "host": host,
        "installed": found is not None,
        "binary": str(Path(found).resolve()) if found else None,
        "version": None,
        "trusted_install": False,
        "help_available": False,
        "capabilities_verified": False,
        "model_execution_available": False,
    }
    if not report["installed"]:
        return {**report, "reason": f"{host} is not installed; no runtime was provisioned."}
    try:
        trusted_native_executable(str(found))
        report["trusted_install"] = True
    except HarnessError as exc:
        return {**report, "reason": str(exc)}
    sandbox = probe_sandbox()
    if not sandbox.available:
        return {**report, "reason": sandbox.reason}
    try:
        identity = probe_native_host(str(found), timeout=20)
        report["version"] = identity["version"]
        report["help_available"] = True
        return {
            **report,
            "reason": "Sandboxed version probe passed. Model execution additionally requires a "
            "native configuration section, a provider credential and --allow-model-calls.",
        }
    except HarnessError as exc:
        return {**report, "reason": str(exc)}


def _native_inputs(model: str, executable: str) -> None:
    if not isinstance(model, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}", model
    ):
        raise HarnessError("A nonempty, explicit model identifier without whitespace is required.")
    if not isinstance(executable, str) or not executable or any(c.isspace() for c in executable):
        raise HarnessError("The native executable must be one path or command name.")
    _validate_argv([executable])


def codex_gateway_overrides(base_url: str) -> list[str]:
    """Route Codex through the Harness gateway as a custom Responses provider.

    The token in ``HARNESS_GATEWAY_TOKEN`` is a per-session placeholder that the
    gateway exchanges for the real credential. Retries are bounded because every
    retry is a counted provider request.
    """
    if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{2,5}/v1", base_url or ""):
        raise HarnessError("The Codex gateway URL must be the sandbox loopback forwarder.")
    provider = (
        '{name="Harness gateway",base_url="' + base_url + '",wire_api="responses",'
        'env_key="HARNESS_GATEWAY_TOKEN",request_max_retries=1,stream_max_retries=1}'
    )
    return [
        "-c",
        'model_provider="harness_gateway"',
        "-c",
        "model_providers.harness_gateway=" + provider,
        "-c",
        'history.persistence="none"',
    ]


def build_codex_argv(
    model: str,
    *,
    executable: str = "codex",
    gateway_base_url: str | None = None,
    workdir: str = "/workspace",
) -> list[str]:
    """Prepare the documented restricted Codex profile; prompt is read from stdin.

    Verified against codex-cli 0.163: root AGENTS.md and ``.agents/skills`` in the
    working directory are loaded with this profile. Hooks need persisted trust,
    which an isolated CODEX_HOME never has; no bypass flag is ever passed. Its
    flags alone are not a host safety boundary; outer OS confinement is required.

    The same argv serves API-key and subscription credentials: Codex always talks to
    the custom Responses provider at the forwarder, and only the gateway knows whether
    the upstream is the OpenAI API or the ChatGPT backend.
    """
    _native_inputs(model, executable)
    gateway = codex_gateway_overrides(gateway_base_url) if gateway_base_url else []
    return [
        executable,
        "exec",
        "--model",
        model,
        "--sandbox",
        "workspace-write",
        "-c",
        'approval_policy="never"',
        "-c",
        'web_search="disabled"',
        "-c",
        "sandbox_workspace_write.network_access=false",
        *gateway,
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--json",
        "--color",
        "never",
        "--skip-git-repo-check",
        "--cd",
        workdir,
        "-",
    ]


CLAUDE_ROLLOUT_TOOLS = "Read,Edit,Write,Glob,Grep,Skill"
CLAUDE_PROPOSER_TOOLS = "Read,Edit,Write,Glob,Grep"


def build_claude_argv(
    model: str,
    *,
    executable: str = "claude",
    max_turns: int = 8,
    profile: str = "rollout",
) -> list[str]:
    """Prepare native Claude with command/MCP tools absent.

    Claude Code's default setting sources apply. ``rollout`` evaluates a candidate
    faithfully: the workspace-root CLAUDE.md and ``.claude/skills`` load (verified
    against Claude Code 2.1.282). The other sources add nothing: user settings come
    from the empty private CLAUDE_CONFIG_DIR, and the staged workspace can never
    contain ``.claude/settings*.json``. ``proposer`` has no Skill tool and runs in a
    workspace whose harness lies under ``context/``, so it starts without the
    harness under edit as its instructions. No ``--bare``: it also removes
    Write/Glob/Grep. Approved acceptance commands are executed by the
    deterministic runner, not granted to Claude.
    """
    _native_inputs(model, executable)
    _bounded_integer("max_turns", max_turns, 1, 200)
    if profile not in ("rollout", "proposer"):
        raise HarnessError("Claude profile must be rollout or proposer.")
    tools = CLAUDE_ROLLOUT_TOOLS if profile == "rollout" else CLAUDE_PROPOSER_TOOLS
    return [
        executable,
        "--print",
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "dontAsk",
        "--tools",
        tools,
        "--allowedTools",
        tools,
        "--disallowedTools",
        "mcp__*",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--no-session-persistence",
        "--max-turns",
        str(max_turns),
    ]


def require_model_execution(host: str, native: object | None = None) -> None:
    """Refuse model execution unless every independently enforced gate is present.

    A user assertion, environment variable, reported model cost or CLI turn cap
    cannot satisfy this gate. Execution additionally requires an explicit
    ``native`` configuration (hard request/token/cost limits), the credential-safe
    provider gateway and a passing sandbox probe; there is no bypass switch.
    """
    if host not in ("codex", "claude"):
        raise HarnessError("target_host must be codex or claude.")
    sandbox = probe_sandbox()
    reasons = []
    if native is None:
        reasons.extend(
            [
                "No native configuration section supplies the credential-safe provider gateway "
                "settings and hard spending and provider-request limits.",
                "Native refinement runs only through `harness refine --allow-model-calls`.",
            ]
        )
    if shutil.which(host) is None and native is None:
        reasons.insert(0, f"The {host} executable is not installed.")
    if not sandbox.available:
        reasons.insert(0, sandbox.reason)
    if not reasons:
        return
    raise HarnessError(
        f"Model-backed {host} execution is disabled. " + " ".join(reasons),
        code="sandbox_unavailable" if not sandbox.available else "unsupported_environment",
        details={"host": host, "sandbox": sandbox.to_dict(), "blockers": reasons},
    )
