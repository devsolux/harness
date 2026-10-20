"""The Harness product CLI: explicit scope, bounded evidence, human adoption."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Iterator, cast

from .. import __version__
from . import promotion, runner
from .errors import HarnessError
from .project_adapter import ProjectTaskAdapter, _output_excerpt, redact
from .redaction import credential_shapes
from .run_config import (
    MAX_DISCOVERED_TESTS,
    MAX_TASK_BYTES,
    RunConfig,
    canonical_project,
    native_template,
    project_template,
    read_regular,
    template,
)
from .state import StateStore, open_directory

MAX_ARTIFACT_BYTES = 1024 * 1024


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise HarnessError(message)


def _common(parser: argparse.ArgumentParser, *, defaults: bool = False) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        default=False if defaults else argparse.SUPPRESS,
        help="Emit a stable JSON result, including errors",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=None if defaults else argparse.SUPPRESS,
        help="Explicit external state root; never inside an approved project",
    )


def _project_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--task-file", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)


def make_parser() -> Parser:
    parser = Parser(prog="harness", description=__doc__)
    _common(parser, defaults=True)
    parser.add_argument("--version", action="store_true", help="Show the exact runtime version")
    commands = parser.add_subparsers(dest="command")

    doctor = commands.add_parser("doctor", help="Read-only runtime, host, and sandbox diagnostics")
    doctor.add_argument("--expected-version", default=__version__)
    doctor.add_argument(
        "--config", type=Path, help="Also check this configuration's native readiness"
    )
    demo = commands.add_parser(
        "demo", help="Exercise the real method with deterministic local fixtures"
    )
    demo.add_argument("--mode", choices=("parallel", "sequential"), default="parallel")
    demo.add_argument("--k", type=int, choices=range(1, 5), default=1)
    init = commands.add_parser(
        "init", help="Print a configuration template; write only with --output"
    )
    init.add_argument("--project", required=True, type=Path)
    init.add_argument("--host", choices=("codex", "claude"), default="codex")
    init.add_argument("--output", type=Path)
    init.add_argument("--native-model", help="Include a reviewable native section for MODEL")
    init.add_argument(
        "--auth-mode",
        choices=("subscription", "api_key"),
        default="subscription",
        help="How the gateway authenticates: your Claude.ai/ChatGPT sign-in, or a provider API key",
    )
    init.add_argument(
        "--native-executable", help="System-installed host CLI path (default: PATH lookup)"
    )
    refine = commands.add_parser(
        "refine",
        help="Preview scope (--dry-run) or run native Propose-Probe-Compose refinement",
    )
    _project_options(refine)
    refine.add_argument("--mode", choices=("parallel", "sequential"))
    refine.add_argument("--k", type=int, choices=range(1, 5))
    refine.add_argument("--dry-run", action="store_true")
    refine.add_argument(
        "--allow-model-calls",
        action="store_true",
        help="Explicitly authorize billable native sessions within the configured limits",
    )
    refine.add_argument(
        "--allow-upstream",
        metavar="HOST",
        help="Explicitly trust a non-default provider host named by native.upstream_base_url",
    )
    evaluate = commands.add_parser(
        "evaluate", help="Compare an existing candidate using approved offline checks"
    )
    _project_options(evaluate)
    evaluate.add_argument("--candidate-dir", required=True, type=Path)
    inspect = commands.add_parser(
        "inspect", help="Read verified run identity and candidate evidence"
    )
    inspect.add_argument("run_id")
    diff = commands.add_parser("diff", help="Show the exact candidate diff and its approval digest")
    diff.add_argument("run_id")
    diff.add_argument("--candidate", default="candidate")
    adopt = commands.add_parser(
        "adopt", help="Adopt an eligible diff after direct terminal confirmation"
    )
    adopt.add_argument("run_id")
    adopt.add_argument("--candidate", required=True)
    rollback = commands.add_parser(
        "rollback", help="Restore an adoption only when adopted files are unchanged"
    )
    rollback.add_argument("adoption_id")
    recover = commands.add_parser(
        "recover", help="Safely recover an interrupted adoption transaction"
    )
    recover.add_argument("adoption_id")
    login = commands.add_parser(
        "login",
        help="Store a subscription sign-in for native refinement (claude setup-token / codex login)",
    )
    login.add_argument("host", choices=("claude", "codex"))
    login.add_argument("--executable", help="The host CLI to run (default: PATH lookup)")
    for subparser in (
        login,
        doctor,
        demo,
        init,
        refine,
        evaluate,
        inspect,
        diff,
        adopt,
        rollback,
        recover,
    ):
        _common(subparser)
    return parser


def _print(result: dict, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, ensure_ascii=True, sort_keys=True, allow_nan=False))
        return
    if "error" in result:
        error = result["error"]
        print(_terminal_text(f"Harness: {error['message']} [{error['code']}]"), file=sys.stderr)
        if error["details"]:
            print(json.dumps(error["details"], indent=2, ensure_ascii=True), file=sys.stderr)
    elif result.get("command") == "version":
        print(f"Harness {__version__}")
    elif "diff" in result:
        print(_terminal_text(result["diff"]) or "No file changes.")
        print(f"Eligible: {result.get('eligible', False)}. {result.get('reason', '')}")
        print(f"Approval digest: {result['digest']}")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=True, sort_keys=True))


def _terminal_text(value: str) -> str:
    return "".join(char for char in value if char.isprintable() or char in "\n\t")


def _confirm(action: str, digest: str, detail: str) -> str:
    """Read from the controlling terminal; no --yes, stdin pipe, or LLM flag exists.

    The terminal is opened unbuffered in binary mode: a buffered read-write stream
    needs a seekable file, which no terminal is, so Linux and macOS refused the
    former text mode before the prompt appeared.
    """
    try:
        with open("/dev/tty", "rb+", buffering=0) as terminal:
            if not terminal.isatty():
                raise OSError("No controlling terminal")
            prompt = (
                f"{_terminal_text(detail)}\n"
                f"To {action}, type this entire digest yourself:\n{digest}\n> "
            )
            pending = memoryview(prompt.encode("utf-8"))
            while pending:
                written = terminal.write(pending)
                if not written:
                    raise OSError("The terminal accepted no output")
                pending = pending[written:]
            answer = terminal.readline(129).decode("utf-8", errors="replace").strip()
    except OSError as exc:
        raise HarnessError(
            "This action requires the user's direct confirmation in a terminal; no changes were applied",
            "user_declined",
        ) from exc
    if answer != digest:
        raise HarnessError(
            "Confirmation did not match the reviewed digest; no changes were applied",
            "user_declined",
        )
    return answer


_TEST_DIRECTORIES = frozenset({"test", "tests", "spec", "specs", "__tests__"})


def _looks_like_test(path: str) -> bool:
    parts = path.split("/")
    if any(part.lower() in _TEST_DIRECTORIES for part in parts[:-1]):
        return True
    name = parts[-1].lower()
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return stem.startswith(("test_", "spec_")) or stem.endswith(
        ("_test", "_spec", ".test", ".spec")
    )


def _check_readiness(config: RunConfig, snapshot: dict | None) -> dict:
    """Static, read-only preflight of the approved checks against the sandbox contract.

    Nothing runs. The sandbox mounts this host's system directories, so a command
    that cannot resolve here cannot start there either. ``snapshot`` (the exact-file
    snapshot of the approved inputs) lets workspace-relative commands be checked as
    well; ``None`` leaves those to a command that has a snapshot.
    """
    staged = None
    if snapshot is not None:
        staged = {
            name: entry["mode"]
            for name, entry in snapshot.items()
            if entry["exists"] and name not in config.editable_paths
        }
    problems = []
    for argv in config.validation_commands:
        problem = runner.check_command_preflight(argv, staged)
        if problem:
            problems.append(f"{' '.join(argv)[:160]}: {problem}")
    advice = []
    if config.native is not None:
        unprotected = sorted(
            {name for name in config.input_paths if _looks_like_test(name)}
            - set(config.protected_paths)
        )
        if not config.protected_paths:
            advice.append(
                "No protected_paths: a rollout could edit the acceptance tests before the "
                "checks run. List every acceptance-test file in protected_paths."
            )
        elif unprotected:
            advice.append(
                "Test-like inputs are not in protected_paths, so a rollout may edit them "
                "before the checks run: " + ", ".join(unprotected[:20])
            )
    limits = runner.check_limits(
        runner.RunnerPolicy(max_output_bytes=config.budget.max_output_bytes)
    )
    return {
        "commands": len(config.validation_commands),
        "runnable": not problems,
        "problems": problems,
        "advice": advice,
        "limits": limits,
        "meaning": "Static preflight only: the sandbox mounts this host's system directories, "
        "so a check that cannot resolve here cannot start there. Nothing was executed.",
    }


def _require_runnable_checks(config: RunConfig, snapshot: dict) -> dict:
    """Refuse before any state write, check or model call when a check cannot start."""
    readiness = _check_readiness(config, snapshot)
    if readiness["problems"]:
        raise HarnessError(
            "An approved check cannot start in the sandbox; fix validation_commands or "
            "input_paths before any check or model call runs.",
            "invalid_request",
            details={"check_readiness": readiness, "model_calls": 0, "project_writes": 0},
        )
    return readiness


def _sizing_advice(config: RunConfig) -> list[str]:
    """Non-blocking arithmetic on the configured limits; refusals stay in _budget_problems."""
    native = config.native
    if native is None:
        return []
    forecast = config.forecast()
    sizing = forecast["sizing"]
    advice = []
    if not sizing["sessions_cover_retries"]:
        advice.append(
            f"native.max_sessions ({native.max_sessions}) is below the forecast maximum "
            f"({forecast['maximum_native_sessions']}): a retried proposal can exhaust the "
            "session limit and end the run budget_exhausted."
        )
    if not sizing["wall_budget_covers_minimum_sessions"]:
        advice.append(
            f"budget.max_wall_seconds ({config.budget.max_wall_seconds}) is below "
            f"{sizing['wall_seconds_if_minimum_sessions_run_to_timeout']} s, the time "
            f"{forecast['minimum_native_sessions']} sessions need at "
            f"native.session_timeout_seconds ({native.session_timeout_seconds}) with "
            f"budget.max_concurrency {config.budget.max_concurrency}; the run may stop "
            "budget_exhausted."
        )
    if (
        config.target_host == "claude"
        and sizing["requests_per_session_at_cap"] < native.max_turns
    ):
        advice.append(
            f"budget.max_model_calls ({config.budget.max_model_calls}) allows about "
            f"{sizing['requests_per_session_at_cap']} requests per minimum session, below "
            f"native.max_turns ({native.max_turns}); a long session can be cut short by the "
            "request cap."
        )
    return advice


def _native_readiness(config: RunConfig) -> dict:
    """Static, read-only native checks: no subprocess, model call or credential read."""
    native = config.native
    if native is None:
        return {"configured": False, "problems": ["The configuration has no native section."]}
    problems = _budget_problems(config)
    trusted = True
    try:
        runner.trusted_native_executable(native.executable)
    except HarnessError as exc:
        trusted = False
        problems.append(str(exc))
    from .gateway import provider_for, read_subscription_credential, upstream_host

    provider = provider_for(config.target_host, native.auth_mode)
    destination = upstream_host(provider, native.upstream_base_url)
    if destination != upstream_host(provider, None):
        problems.append(
            f"The credential would be sent to {destination}, not the provider's own host; "
            f"refine requires --allow-upstream {destination}."
        )
    if native.auth_mode == "api_key":
        credential_present = bool(os.environ.get(native.credential_env or ""))
        if not credential_present:
            problems.append(f"The credential variable {native.credential_env} is not set.")
    else:
        try:
            read_subscription_credential(
                config.target_host, native.credential_env, native.credential_file
            )
            credential_present = True
        except HarnessError as exc:
            credential_present = False
            problems.append(str(exc))
    return {
        "configured": True,
        "host": config.target_host,
        "executable": native.executable,
        "trusted_executable": trusted,
        "model": native.model,
        "auth_mode": native.auth_mode,
        "billing": "plan usage (the sign-in's own rate limits)"
        if native.auth_mode == "subscription"
        else "api (per token, estimated from configured prices)",
        "credential_env": native.credential_env,
        "credential_file": native.credential_file,
        "credential_present": credential_present,
        "provider_destination": destination,
        "protected_paths": list(config.protected_paths),
        "problems": problems,
        "advice": _sizing_advice(config),
        "ready_except_sandbox_and_authorization": not problems,
    }


def _budget_problems(config: RunConfig) -> list[str]:
    native = config.native
    if native is None:
        return ["The configuration has no native section."]
    forecast = config.forecast()
    needed = forecast["minimum_native_sessions"]
    problems = []
    if native.auth_mode == "api_key":
        if config.budget.max_estimated_cost_usd <= 0:
            problems.append("Set budget.max_estimated_cost_usd above zero for native execution.")
        if native.input_usd_per_million_tokens <= 0 or native.output_usd_per_million_tokens <= 0:
            problems.append(
                "Set native.input_usd_per_million_tokens and native.output_usd_per_million_tokens "
                "from the provider's current prices; cost enforcement needs them."
            )
    if native.max_sessions < needed:
        problems.append(f"native.max_sessions must be at least {needed} for this mode and k.")
    if config.budget.max_model_calls < needed:
        problems.append(f"budget.max_model_calls must be at least {needed} provider requests.")
    return problems


def _doctor(expected_version: str, config_path: Path | None = None) -> tuple[dict, int]:
    sandbox = runner.probe_sandbox()
    container = runner.container_context()
    selected = RunConfig.load(config_path) if config_path is not None else None
    hosts = {
        host: runner.host_info(
            host,
            selected.native.executable
            if selected is not None and selected.native is not None and selected.target_host == host
            else None,
        )
        for host in ("codex", "claude")
    }
    runtime_ok = sys.platform == "linux" and sys.version_info[:2] == (3, 12)
    candidates = (
        [hosts[selected.target_host]]
        if selected is not None and selected.native is not None
        else list(hosts.values())
    )
    native_ready = (
        runtime_ok
        and sandbox.available
        and any(report.get("trusted_install") and report.get("version") for report in candidates)
    )
    result = {
        "command": "doctor",
        "version": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
        "runtime_supported": runtime_ok,
        "version_matches": expected_version == __version__,
        "hosts": hosts,
        "container": container,
        "sandbox": {**sandbox.to_dict(), "advice": runner.sandbox_advice(sandbox)},
        "offline_demo_available": True,
        "native_execution_implemented": True,
        "native_execution_enabled": native_ready,
        "release_ready": False,
        "blockers": [
            "Live native acceptance (authenticated Codex and Claude end-to-end runs on a "
            "supported non-root Linux host) has not been recorded for this build.",
            "Native model execution additionally needs a reviewed native configuration, a "
            "provider credential in the terminal and `refine --allow-model-calls`.",
        ],
    }
    if not runtime_ok:
        result["blockers"].insert(
            0,
            "Only Linux with Python 3.12 has an implemented project runner. On macOS or another "
            "host, build the Linux workspace image once with `harness-docker build` and run "
            "the same commands through `harness-docker`.",
        )
    if selected is not None:
        readiness = _native_readiness(selected)
        checks = _check_readiness(selected, None)
        result["native_readiness"] = readiness
        result["check_readiness"] = checks
        native_ready = native_ready and not readiness["problems"] and not checks["problems"]
        result["native_execution_enabled"] = native_ready
    if expected_version != __version__ or not runtime_ok:
        return result, 3
    if not sandbox.available:
        return result, 5
    return result, 0 if native_ready else 3


def _demo(mode: str, k: int) -> dict:
    from ..core.schedule import mode_token, run_domain
    from ..demo import DemoAdapter, DemoProposer

    with _private_temporary("harness-demo-") as temporary:
        root = Path(temporary)
        adapter = DemoAdapter(root)
        proposer = DemoProposer(adapter.spec.channels["proposer"])
        progress = io.StringIO()
        with contextlib.redirect_stdout(progress):
            summary = run_domain(
                "accounting",
                adapter.tasks(),
                k,
                adapter=adapter,
                prop=proposer,
                runs_root=adapter.spec.runs_root,
                library_root=root / "library",
                modes=(mode_token(mode),),
            )
        return {
            "command": "demo",
            "version": __version__,
            "mode": mode,
            "k": k,
            "tasks_completed": summary["done"],
            "tasks_failed": summary["failed"],
            "rollouts": adapter.execution_count,
            "scripted_editor_calls": len(proposer._calls),
            "model_calls": 0,
            "cost_usd": 0,
            "project_writes": 0,
            "trivial_selection": k == 1,
            "native_host_verified": False,
        }


def _load_config(args: argparse.Namespace) -> RunConfig:
    config = RunConfig.load(args.config)
    if getattr(args, "mode", None) is not None:
        config = replace(config, mode=args.mode)
    if getattr(args, "k", None) is not None:
        config = replace(config, k=args.k)
    return config


def _read_task(args: argparse.Namespace) -> str:
    try:
        task = read_regular(args.task_file, limit=MAX_TASK_BYTES).decode("utf-8").strip()
    except UnicodeError as exc:
        raise HarnessError("Task must be valid UTF-8") from exc
    if not task or "\0" in task:
        raise HarnessError("Task must be nonempty text without NUL")
    shapes = credential_shapes(task)
    if shapes:
        raise HarnessError(
            "The task text contains a credential-shaped value (" + ", ".join(shapes) + "). "
            "Remove it: the task is stored verbatim in run evidence and quoted in trajectories.",
            "invalid_request",
            details={"credential_shapes": shapes},
        )
    return task


def _adapter(args: argparse.Namespace, work_root: Path) -> ProjectTaskAdapter:
    return ProjectTaskAdapter(args.project, _load_config(args), _read_task(args), work_root)


def _private_temporary(prefix: str) -> tempfile.TemporaryDirectory:
    """A private temp directory on a symlink-free canonical path."""
    return tempfile.TemporaryDirectory(prefix=prefix, dir=os.path.realpath(tempfile.gettempdir()))


_CLAUDE_SETUP_TOKEN = re.compile(rb"sk-ant-oat01-[A-Za-z0-9_-]{20,}")
_CLAUDE_SETUP_TOKEN_PREFIX = b"sk-ant-oat01-"
_TOKEN_PLACEHOLDER = b"<token stored by harness login>"


def _hold_back_token(buffer: bytes) -> tuple[bytes, bytes]:
    """Split a relayed chunk so a token that may continue in the next chunk is held back.

    Returns (safe to print now, keep for the next chunk): a token start whose tail is
    still all token characters, or a partial ``sk-ant-oat01-`` prefix, waits.
    """
    index = buffer.rfind(_CLAUDE_SETUP_TOKEN_PREFIX)
    if index != -1 and re.fullmatch(
        rb"[A-Za-z0-9_-]*", buffer[index + len(_CLAUDE_SETUP_TOKEN_PREFIX) :]
    ):
        return buffer[:index], buffer[index:]
    for length in range(len(_CLAUDE_SETUP_TOKEN_PREFIX) - 1, 0, -1):
        if buffer.endswith(_CLAUDE_SETUP_TOKEN_PREFIX[:length]):
            return buffer[:-length], buffer[-length:]
    return buffer, b""


def _run_on_terminal(argv: list[str]) -> tuple[int, bytes]:
    """Run a vendor CLI on its own pseudo-terminal and relay it to the user's terminal.

    The child sees a real (300-column) TTY, so interactive prompts render and a long
    token is never wrapped. Everything it prints is relayed as it arrives with setup
    tokens replaced; the raw transcript is returned for the caller to extract the token.
    Keystrokes go straight to the child while the user's terminal is in raw mode.
    """
    import codecs
    import fcntl
    import pty
    import select
    import struct
    import termios
    import tty

    pid, master = pty.fork()
    if pid == 0:  # pragma: no cover - the child image
        os.execvp(argv[0], argv)
    rows = 50
    with contextlib.suppress(OSError, ValueError):
        rows = os.get_terminal_size().lines
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 300, 0, 0))
    try:
        stdin_fd: int | None = sys.stdin.fileno()
    except (OSError, ValueError):
        stdin_fd = None
    saved = None
    if stdin_fd is not None:
        try:
            saved = termios.tcgetattr(stdin_fd)
            tty.setraw(stdin_fd)
        except (termios.error, OSError, ValueError):
            saved = None
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    transcript = bytearray()
    pending = b""

    def emit(chunk: bytes, final: bool = False) -> None:
        sys.stdout.write(decoder.decode(_CLAUDE_SETUP_TOKEN.sub(_TOKEN_PLACEHOLDER, chunk), final))
        sys.stdout.flush()

    readers = [master] + ([stdin_fd] if stdin_fd is not None else [])
    try:
        while True:
            ready, _, _ = select.select(readers, [], [])
            if master in ready:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    data = b""
                if not data:
                    break
                transcript.extend(data)
                head, pending = _hold_back_token(pending + data)
                emit(head)
            if stdin_fd is not None and stdin_fd in ready:
                try:
                    typed = os.read(stdin_fd, 1024)
                except OSError:
                    typed = b""
                if typed:
                    os.write(master, typed)
                else:
                    readers.remove(stdin_fd)
        emit(pending, final=True)
    finally:
        if saved is not None and stdin_fd is not None:
            termios.tcsetattr(stdin_fd, termios.TCSADRAIN, saved)
        os.close(master)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), bytes(transcript)


def _login(args: argparse.Namespace) -> dict:
    """Run the host CLI's own subscription sign-in and keep only what the gateway needs.

    Claude: ``claude setup-token`` prints a one-year subscription token after the
    browser flow (a sign-in URL, then a pasted code); it runs on a pseudo-terminal so its
    prompts render, and the token is stored 0600 in the Harness auth directory, never echoed.
    Codex: ``codex login --device-auth`` writes its own ``auth.json`` under CODEX_HOME,
    which Codex keeps refreshed; Harness only reads it later.
    """
    from .gateway import (
        CLAUDE_TOKEN_FILE,
        auth_directory,
        default_credential_file,
        read_subscription_credential,
    )

    executable = args.executable or shutil.which(args.host)
    if executable is None:
        raise HarnessError(f"{args.host} is not installed.", "unsupported_environment")
    if not sys.stdin.isatty():
        raise HarnessError(
            "login needs your terminal: the host CLI shows a sign-in URL or code there.",
            "user_declined",
        )
    if args.host == "codex":
        target = default_credential_file("codex")
        home = target.parent
        home.mkdir(parents=True, exist_ok=True)
        status = subprocess.call(
            [executable, "login", "--device-auth"], env={**os.environ, "CODEX_HOME": str(home)}
        )
        if status != 0:
            raise HarnessError(f"codex login exited with status {status}.", "execution_failed")
        read_subscription_credential("codex", None, str(target))
        return {"command": "login", "host": "codex", "credential_file": str(target), "stored": True}
    directory = auth_directory()
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    target = directory / CLAUDE_TOKEN_FILE
    # The vendor flow is interactive (a sign-in URL, then a pasted code), so it runs on
    # a pseudo-terminal; only the printed token is kept, and it is never echoed.
    status, transcript = _run_on_terminal([executable, "setup-token"])
    tokens = _CLAUDE_SETUP_TOKEN.findall(transcript)
    if status != 0 or not tokens:
        raise HarnessError(
            "claude setup-token did not complete; no token was stored.", "execution_failed"
        )
    token = max(tokens, key=len).decode("ascii")
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    os.chmod(target, 0o600)
    return {"command": "login", "host": "claude", "credential_file": str(target), "stored": True}


def _write_template(args: argparse.Namespace) -> dict:
    project = canonical_project(args.project)
    message = (
        "Review the template: enumerate every required input file and choose the exact "
        "acceptance commands."
    )
    native_model = getattr(args, "native_model", None)
    if native_model:
        executable = (
            getattr(args, "native_executable", None)
            or shutil.which(args.host)
            or f"/usr/bin/{args.host}"
        )
        content = native_template(
            args.host, native_model, os.path.realpath(executable), auth_mode=args.auth_mode
        )
        if args.auth_mode == "subscription":
            from .gateway import launcher

            message += (
                f" Native execution uses your {'Claude.ai' if args.host == 'claude' else 'ChatGPT'} "
                f"sign-in: run `{launcher()} login {args.host}` first; usage counts against that "
                "plan's limits, not per token. Install the host CLI as a root-owned system "
                "binary."
            )
        else:
            message += (
                " Native execution stays refused until you set the provider's current token "
                "prices and a nonzero budget.max_estimated_cost_usd, and install the host CLI "
                "as a root-owned system binary."
            )
        message += (
            " List your acceptance-test files in protected_paths so a rollout cannot pass by "
            "editing them."
        )
    else:
        content = template(args.host)
    content, missing, tests = project_template(project, content)
    if tests is None:
        message += (
            f" tests/ holds more than {MAX_DISCOVERED_TESTS} files, so the inputs were not "
            "discovered; list the acceptance tests yourself."
        )
    elif tests:
        message += (
            f" Inputs list the test files found below tests/ ({len(tests)}), which are also "
            "protected, and README.md when present; add every source file the checks import."
        )
    if missing:
        message += (
            " These input paths do not exist in the project and must be replaced before a dry "
            "run: " + ", ".join(missing[:20])
        )
    result = {
        "command": "init",
        "project": str(project),
        "configuration": content,
        "missing_paths": missing,
        "message": message,
    }
    if args.output is not None:
        target = args.output.expanduser().absolute()
        for path in (target, *target.parents):
            if path.is_symlink():
                raise HarnessError("Configuration output must not traverse symlinks")
        try:
            parent_fd = open_directory(target.parent)
            try:
                descriptor = os.open(
                    target.name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=parent_fd,
                )
                try:
                    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
                        output.write(json.dumps(content, indent=2) + "\n")
                        output.flush()
                        os.fsync(output.fileno())
                    os.fsync(parent_fd)
                except BaseException:
                    os.unlink(target.name, dir_fd=parent_fd)
                    raise
            finally:
                os.close(parent_fd)
        except FileExistsError as exc:
            raise HarnessError(
                "Configuration output already exists; no file was overwritten", "conflict"
            ) from exc
        except OSError as exc:
            raise HarnessError(
                "Cannot write configuration to the selected existing directory", "execution_failed"
            ) from exc
        result["written"] = str(target)
    return result


def _preview_refinement(args: argparse.Namespace) -> dict:
    # No run/state directory is created. Work-root APIs are not called by preview.
    adapter = _adapter(
        args, Path(os.path.realpath(tempfile.gettempdir())) / "harness-preview-unused"
    )
    native = adapter.config.native
    return {
        "command": "refine",
        "dry_run": True,
        "identity": adapter.identity,
        "snapshot": adapter.snapshot,
        "baseline": adapter.baseline,
        "forecast": adapter.config.forecast(),
        "native": None if native is None else asdict(native),
        "native_readiness": _native_readiness(adapter.config),
        "check_readiness": _check_readiness(adapter.config, adapter.snapshot),
        "model_calls": 0,
        "project_writes": 0,
        "native_execution_enabled": False,
        "message": "Scope preview only: no model call, project command or state write. A real "
        "run requires --allow-model-calls; a selected final still requires independent "
        "evidence and human adoption.",
    }


def _review_argv(
    args: argparse.Namespace, store: StateStore, run_id: str, candidate_id: str, project: Path
) -> list[str]:
    """The `harness diff` command that reviews a result's candidate, as the user types it.

    Inside the container harness-docker starts, it is the wrapper's command line with the
    read-only project mount `diff` needs. The state root is named only when --state-dir
    or HARNESS_STATE_DIR chose it. The default root is found again by the next command;
    under harness-docker it is the container's state volume, not a host path.
    """
    from .gateway import launcher

    argv = ["harness", "diff", run_id, "--candidate", candidate_id]
    if launcher() == "harness-docker":
        argv = ["harness-docker", "--mount", f"{project}:ro", *argv[1:]]
    if args.state_dir is not None or "HARNESS_STATE_DIR" in os.environ:
        argv.extend(("--state-dir", str(store.root)))
    return argv


def _sandbox_refusal(sandbox: runner.SandboxStatus) -> HarnessError:
    """The refusal for an unusable sandbox, with the remedy doctor would show."""
    message = " ".join([sandbox.reason, *runner.sandbox_advice(sandbox)])
    return HarnessError(
        message, "sandbox_unavailable", details={"model_calls": 0, "project_writes": 0}
    )


def _evaluate(args: argparse.Namespace, store: StateStore) -> tuple[dict, int]:
    sandbox = runner.probe_sandbox()
    if not sandbox.available:
        raise _sandbox_refusal(sandbox)
    with _private_temporary("harness-task-") as temporary:
        adapter = _adapter(args, Path(temporary))
        _require_runnable_checks(adapter.config, adapter.snapshot)
        candidate = adapter.read_candidate(args.candidate_dir)
        adapter.assert_fresh()
        run_id = store.create_run(adapter.identity, adapter.baseline, adapter.snapshot)
        deadline = time.monotonic() + adapter.config.budget.max_wall_seconds
        try:
            baseline_rows = adapter.evaluate_checks(adapter.baseline, deadline=deadline)
            candidate_rows = adapter.evaluate_checks(candidate, deadline=deadline)
            adapter.assert_fresh()
        except HarnessError as exc:
            store.write_artifact(
                run_id, "failure.json", json.dumps({"error": exc.to_dict()}).encode()
            )
            exc.details["run_id"] = run_id
            raise
        usage = {
            "model_calls": 0,
            "cost_usd": 0,
            "validation_processes": 2
            * len(adapter.config.validation_commands)
            * adapter.config.validation_repetitions,
            "wall_seconds": adapter.config.budget.max_wall_seconds
            - max(0, deadline - time.monotonic()),
            "resume_supported": False,
        }
        artifact = store.write_artifact(
            run_id, "usage.json", json.dumps(usage, sort_keys=True).encode()
        )
        evidence = {
            "baseline": baseline_rows,
            "candidate": candidate_rows,
            "baseline_run_complete": True,
            "candidate_run_complete": True,
            "artifacts": {"usage.json": artifact},
            "provenance": {
                "kind": "deterministic_checks",
                "native_host_verified": False,
                "meaning": "Observed outcomes of approved checks on a source snapshot with each instruction tree. No native model rollout was performed.",
            },
        }
        record = store.record_candidate(run_id, "candidate", candidate, evidence)
        validation = record["validation"]
        return {
            "command": "evaluate",
            "run_id": run_id,
            "candidate_id": "candidate",
            **validation,
            "usage": usage,
            "adopted": False,
            "native_host_verified": False,
            "next_argv": _review_argv(args, store, run_id, "candidate", adapter.project),
        }, 0 if validation["eligible"] else 6


@contextlib.contextmanager
def _interrupts(stop) -> Iterator[None]:
    """Turn SIGINT/SIGTERM into a cooperative stop so every session is killed promptly.

    The handler only records the signal; a watcher thread calls ``stop`` so the
    handler never contends for a lock the interrupted thread may hold.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    received: list[int] = []
    finished = threading.Event()

    def handler(number, frame):
        received.append(number)

    def watch():
        while not finished.wait(0.05):
            if received:
                stop("Interrupted; running sessions were terminated.", "cancelled")
                return

    previous = {
        number: signal.signal(number, handler) for number in (signal.SIGINT, signal.SIGTERM)
    }
    watcher = threading.Thread(target=watch, name="harness-interrupts", daemon=True)
    watcher.start()
    try:
        yield
    finally:
        finished.set()
        watcher.join(timeout=1)
        if received:
            stop("Interrupted; running sessions were terminated.", "cancelled")
        for number, old in previous.items():
            signal.signal(number, old)


def _bounded_json(value: Any) -> bytes:
    content = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    if len(content) <= MAX_ARTIFACT_BYTES:
        return content
    return json.dumps({"truncated": True, "bytes": len(content)}).encode()


def _bounded_records(records: list[dict]) -> bytes:
    """Keep as many per-request records as fit; totals live in a separate artifact."""
    kept = list(records)
    while kept:
        content = json.dumps(
            {"records": kept, "total_records": len(records), "kept": len(kept)},
            sort_keys=True,
            default=str,
        ).encode()
        if len(content) <= MAX_ARTIFACT_BYTES:
            return content
        kept = kept[: len(kept) * 3 // 4]
    return json.dumps({"records": [], "total_records": len(records), "kept": 0}).encode()


def _bounded_text(path: Path, scrub, *, patterns: bool = True) -> bytes:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return b""
    encoded = scrub(text, patterns=patterns).encode("utf-8")
    if len(encoded) > MAX_ARTIFACT_BYTES:
        encoded = encoded[:MAX_ARTIFACT_BYTES] + b"\n...(artifact truncated)\n"
    return encoded


def _refine_native(args: argparse.Namespace, store: StateStore) -> tuple[dict, int]:
    """Baseline, Propose-Probe-Compose, selection, then independent native validation."""
    from ..core.schedule import Namespace, mode_token, run_task
    from ..core.spec import BenchmarkAdapter
    from . import native
    from .gateway import (
        GatewayLimits,
        ProviderGateway,
        check_upstream,
        provider_for,
        read_credential,
        read_subscription_credential,
    )

    sandbox = runner.probe_sandbox()
    if not sandbox.available:
        raise _sandbox_refusal(sandbox)
    config = _load_config(args)
    if config.native is None:
        raise HarnessError(
            "Native refinement is not configured. Add a reviewed native section (see "
            "`harness init --native-model MODEL`) with hard session, request, token and cost "
            "limits.",
            "unsupported_environment",
        )
    if not args.allow_model_calls:
        raise HarnessError(
            "Native refinement makes billable model calls. Review `refine --dry-run`, then pass "
            "--allow-model-calls to authorize sessions within the configured limits.",
            "invalid_request",
        )
    problems = _budget_problems(config)
    if problems:
        raise HarnessError(
            "The native budget is incomplete.", "invalid_request", details={"problems": problems}
        )
    task = _read_task(args)
    provider = provider_for(config.target_host, config.native.auth_mode)
    destination = check_upstream(provider, config.native.upstream_base_url, args.allow_upstream)
    if config.native.auth_mode == "api_key":
        credential = read_credential(config.native.credential_env or "")
        account_id = None
    else:
        credential, account_id = read_subscription_credential(
            config.target_host, config.native.credential_env, config.native.credential_file
        )
    host = runner.probe_native_host(config.native.executable)
    socket_root = os.path.realpath("/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir())
    with (
        _private_temporary("harness-native-") as temporary,
        tempfile.TemporaryDirectory(prefix="hgw-", dir=socket_root) as socket_dir,
    ):
        os.chmod(socket_dir, 0o700)
        work = Path(temporary)
        adapter = ProjectTaskAdapter(args.project, config, task, work / "task")
        _require_runnable_checks(config, adapter.snapshot)
        identity = adapter.bind_native_host(host)
        adapter.assert_fresh()
        run_id = store.create_run(identity, adapter.baseline, adapter.snapshot)
        budget = native.RunBudget(config)
        limits = GatewayLimits(
            max_requests=config.budget.max_model_calls,
            max_total_tokens=config.native.max_total_tokens,
            max_cost_usd=config.budget.max_estimated_cost_usd,
            input_usd_per_million_tokens=config.native.input_usd_per_million_tokens,
            output_usd_per_million_tokens=config.native.output_usd_per_million_tokens,
        )
        gateway = ProviderGateway(
            provider,
            credential,
            limits,
            Path(socket_dir) / "g.sock",
            upstream=config.native.upstream_base_url,
            model=config.native.model,
            on_stop=budget.stop,
            account_id=account_id,
        )
        mode = mode_token(config.mode)
        runtime = None
        core = None
        validation: dict[str, Any] | None = None
        chosen_tree: dict[str, str] | None = None
        selection: dict[str, Any] = {}
        failure: HarnessError | None = None
        try:
            with gateway, _interrupts(budget.stop):
                runtime = native.NativeRuntime(
                    config, host, gateway, budget, work / "native", secrets=(credential,)
                )
                adapter.attach_native(runtime)
                proposer = native.NativeProposer(runtime, audit_dir=work / "audit")
                runs_root = work / "experiments"
                core = run_task(
                    adapter.task_id,
                    config.k,
                    adapter=cast(BenchmarkAdapter, adapter),
                    prop=proposer,
                    runs_root=runs_root,
                    modes=(mode,),
                )
                selection = dict(core.selections.get(mode) or {})
                label = str(selection.get("chosen_label") or "")
                if selection.get("ok") and label:
                    task_dir = Namespace(
                        adapter.spec.name, adapter.substrate.name, mode, config.k
                    ).task_dir(runs_root, adapter.task_id)
                    try:
                        chosen_tree = adapter.tree_from(task_dir / "harnesses" / label)
                    except ValueError as exc:
                        failure = HarnessError(
                            f"The selected harness failed validation: {exc}", "candidate_rejected"
                        )
                if (
                    chosen_tree is not None
                    and chosen_tree != adapter.baseline
                    and budget.stop_reason is None
                ):
                    validation = native.validate(
                        runtime,
                        baseline=dict(adapter.baseline),
                        candidate=chosen_tree,
                        prompt=adapter.task,
                        materialize=adapter.materialize,
                        excerpt=_output_excerpt,
                        protected={path: adapter.sources[path] for path in config.protected_paths},
                    )
        except HarnessError as exc:
            failure = exc
        except Exception as exc:  # always persist usage and failure evidence after spend
            failure = HarnessError(
                f"Native refinement failed unexpectedly ({type(exc).__name__}); no success "
                "is claimed.",
                "internal_error",
            )
        usage = gateway.usage()
        sessions = budget.summary()
        scrub = (
            runtime.scrub
            if runtime is not None
            else (lambda text, patterns=True: redact(text, (credential,), patterns=patterns))
        )
        artifacts: dict[str, str] = {}

        def save(relative: str, content: bytes) -> None:
            artifacts[relative] = store.write_artifact(run_id, relative, content)

        save("native/host.json", _bounded_json(host))
        save("native/provider-usage.json", _bounded_json(usage))
        save("native/provider-records.json", _bounded_records(gateway.records()))
        save("native/sessions.json", _bounded_json(sessions))
        if core is not None:
            save(
                "native/core-summary.json",
                scrub(json.dumps(core.to_dict(), default=str), patterns=False).encode()[
                    :MAX_ARTIFACT_BYTES
                ],
            )
        executions = work / "native" / "executions"
        if executions.is_dir():
            for directory in sorted(executions.iterdir())[:60]:
                for name in ("result.json", "trajectory.md", "changes.diff"):
                    content = _bounded_text(directory / name, scrub, patterns=name != "result.json")
                    if content:
                        save(f"native/rollouts/{directory.name}/{name}", content)
        outcome: dict[str, Any] = {
            "comparison": "indeterminate",
            "eligible": False,
            "reason": "No candidate reached independent validation.",
        }
        candidate_id = None
        if chosen_tree is not None and chosen_tree == adapter.baseline:
            outcome = {
                "comparison": "unchanged",
                "eligible": False,
                "reason": "The selected final keeps the baseline instructions.",
            }
        if validation is not None and chosen_tree is not None:
            evidence = {
                "baseline": validation["baseline"],
                "candidate": validation["candidate"],
                "baseline_run_complete": validation["baseline_run_complete"],
                "candidate_run_complete": validation["candidate_run_complete"],
                "artifacts": artifacts,
                "provenance": {
                    "kind": "native_rollouts",
                    "native_host_verified": True,
                    "host": host,
                    "model": config.native.model,
                    "mode": config.mode,
                    "k": config.k,
                    "selected_label": selection.get("chosen_label"),
                    "trivial_selection": bool(selection.get("trivial")),
                    "selection_is_not_eligibility": True,
                    "provider_destination": destination,
                    "protected_paths": list(config.protected_paths),
                    "protected_inputs_restored": validation["protected_inputs_restored"],
                    "meaning": "Approved checks observed on fresh, interleaved native rollouts of "
                    "the unchanged baseline and the selected candidate under identical task, "
                    "model, host and sandbox conditions.",
                },
            }
            record = store.record_candidate(run_id, "candidate", chosen_tree, evidence)
            outcome = record["validation"]
            candidate_id = "candidate"
        adapter.assert_fresh()
        result: dict[str, Any] = {
            "command": "refine",
            "dry_run": False,
            "run_id": run_id,
            "candidate_id": candidate_id,
            "host": host,
            "provider_destination": destination,
            "mode": config.mode,
            "k": config.k,
            "core_status": core.status if core is not None else "not_started",
            "core_errors": [scrub(str(error))[:500] for error in (core.errors if core else [])],
            "selection": {
                "ok": bool(selection.get("ok")),
                "chosen_label": selection.get("chosen_label"),
                "trivial": bool(selection.get("trivial")),
                "chosen_tree_is_base": chosen_tree == adapter.baseline if chosen_tree else None,
                "note": "Selection picks a final to validate; it is not evidence of improvement.",
            },
            **outcome,
            "message": "Eligible: the approved checks demonstrate an improvement. Review the exact "
            "diff before any adoption."
            if outcome.get("eligible")
            else "No demonstrated improvement",
            "usage": {
                key: usage[key]
                for key in (
                    "requests",
                    "refusals",
                    "input_tokens",
                    "output_tokens",
                    "total_tokens",
                    "estimated_cost_usd",
                    "stop_reason",
                    "enforcement",
                )
            }
            | {"native_sessions": sessions["sessions"], "wall_seconds": sessions["wall_seconds"]},
            "adopted": False,
            "project_writes": 0,
            "native_host_verified": True,
        }
        if candidate_id:
            result["next_argv"] = _review_argv(args, store, run_id, candidate_id, adapter.project)
        if failure is not None or budget.stop_reason is not None:
            error = failure or HarnessError(budget.stop_reason or "stopped", budget.stop_code)
            store.write_artifact(
                run_id, "failure.json", json.dumps({"error": error.to_dict()}, default=str).encode()
            )
            raise HarnessError(str(error), error.code, details={**error.details, "result": result})
        return result, 0 if outcome.get("eligible") else 6


def _dispatch(args: argparse.Namespace) -> tuple[dict, int]:
    if args.version:
        return {"command": "version", "name": "Harness", "version": __version__}, 0
    if not args.command:
        raise HarnessError("Choose a command; run harness --help")
    if args.command == "doctor":
        return _doctor(args.expected_version, args.config)
    if args.command == "demo":
        result = _demo(args.mode, args.k)
        return result, 9 if result["tasks_failed"] else 0
    if args.command == "init":
        return _write_template(args), 0
    if args.command == "login":
        return _login(args), 0
    if args.command == "refine" and args.dry_run:
        return _preview_refinement(args), 0
    store = StateStore(args.state_dir)
    if args.command == "refine":
        return _refine_native(args, store)
    if args.command == "evaluate":
        return _evaluate(args, store)
    if args.command == "inspect":
        manifest = store.load_run(args.run_id)
        candidates = {
            name: store.load_candidate(args.run_id, name)
            for name in store.candidate_ids(args.run_id)
        }
        return {
            "command": "inspect",
            "manifest": manifest,
            "candidates": candidates,
            "resume_supported": False,
            "automatic_adoption": False,
        }, 0
    if args.command == "diff":
        return promotion.preview(store, args.run_id, args.candidate), 0
    if args.command == "adopt":
        review = promotion.preview(store, args.run_id, args.candidate)
        if not review["eligible"]:
            raise HarnessError(review["reason"], "candidate_rejected")
        approval = _confirm("adopt exactly this candidate", review["digest"], review["diff"])
        return promotion.adopt(store, args.run_id, args.candidate, approval), 0
    if args.command in {"rollback", "recover"}:
        review = promotion.preview_rollback(store, args.adoption_id)
        approval = _confirm(f"{args.command} this adoption", review["digest"], review["diff"])
        operation = promotion.rollback if args.command == "rollback" else promotion.recover
        return operation(store, args.adoption_id, expected_digest=approval), 0
    raise HarnessError("Unsupported command")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in arguments
    try:
        args = make_parser().parse_args(arguments)
        as_json = args.json
        result, status = _dispatch(args)
    except HarnessError as exc:
        result, status = {"version": __version__, "error": exc.to_dict()}, exc.exit_code
    except KeyboardInterrupt:
        result = {
            "version": __version__,
            "error": {
                "code": "cancelled",
                "message": "Operation interrupted; inspect any recorded transaction before continuing",
                "details": {},
            },
        }
        status = 130
    except (OSError, ValueError) as exc:
        failure = HarnessError(
            redact(f"Operation failed: {type(exc).__name__}: {exc}")[:1000], "execution_failed"
        )
        result, status = {"version": __version__, "error": failure.to_dict()}, failure.exit_code
    except Exception as exc:
        failure = HarnessError(
            f"Internal failure ({type(exc).__name__}); no success is claimed. Inspect recorded state before retrying.",
            "internal_error",
        )
        result, status = {"version": __version__, "error": failure.to_dict()}, failure.exit_code
    try:
        _print(result, as_json=as_json)
    except BrokenPipeError:
        try:
            print("Harness: output consumer closed the stream", file=sys.stderr)
        except OSError:
            pass
        return 9
    return status


if __name__ == "__main__":
    raise SystemExit(main())
