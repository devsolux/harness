"""Strict, explicit project scope and budgets, independent of model instructions."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath

from .. import __version__
from .errors import HarnessError
from .gateway import validate_upstream
from .state import canonical_project as checked_project
from .state import open_directory, read_file_at, valid_relpath

SCHEMA_VERSION = 1
MAX_CONFIG_BYTES = 128 * 1024
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_HARNESS_BYTES = 64 * 1024
MAX_BASELINE_HARNESS_BYTES = 2 * 1024 * 1024
MAX_TASK_BYTES = 64 * 1024
_NAME = r"[a-z0-9][a-z0-9_-]{0,63}"
_MODEL = r"[A-Za-z0-9][A-Za-z0-9._:@+\-]{0,199}"
# Claude Code's model aliases (`claude --model sonnet` requests the full id it maps the
# alias to, as observed with Claude Code 2.1.292); `[1m]` variants fail _MODEL anyway.
CLAUDE_MODEL_ALIASES = frozenset({"default", "best", "sonnet", "opus", "haiku", "opusplan"})
# Only provider API-key variables can be named; a config cannot point the gateway
# at an unrelated secret such as a cloud access key.
CREDENTIAL_VARIABLES = {
    "claude": frozenset({"ANTHROPIC_API_KEY"}),
    "codex": frozenset({"OPENAI_API_KEY", "CODEX_API_KEY"}),
}
_OPERATOR_CREDENTIAL = re.compile(r"HARNESS_[A-Z0-9_]{1,40}_API_KEY")
# How the gateway obtains the provider credential: a subscription sign-in (Claude's
# `claude setup-token` token, Codex's ChatGPT `auth.json`) or a provider API key.
AUTH_MODES = ("subscription", "api_key")
SUBSCRIPTION_VARIABLES = {"claude": "CLAUDE_CODE_OAUTH_TOKEN"}
OFFLINE_EXECUTION = "none"
NATIVE_EXECUTION = "native-gateway-v1"
OFFLINE_SANDBOX = "linux-bwrap-network-none-v1"
NATIVE_SANDBOX = "linux-bwrap-native-gateway-v1"
_HOSTS = {"codex": ("AGENTS.md", ".agents"), "claude": ("CLAUDE.md", ".claude")}
_SECRET_PARTS = {".git", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".harness"}


def canonical_project(path: Path | str) -> Path:
    original = Path(os.path.abspath(Path(path).expanduser()))
    root = checked_project(original)
    if root == Path.home():
        raise HarnessError("Choose a specific project directory, not a filesystem or home root")
    return root


def relative_path(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise HarnessError("Each scoped path must be a nonempty relative path of at most 512 chars")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise HarnessError("Scoped paths must be valid UTF-8") from exc
    return valid_relpath(value)


def is_editable_path(host: str, value: str) -> bool:
    try:
        value = relative_path(value)
        instruction, folder = _HOSTS[host]
    except (HarnessError, KeyError):
        return False
    return value == instruction or bool(
        re.fullmatch(rf"{re.escape(folder)}/skills/{_NAME}/SKILL\.md", value)
    )


def _source_allowed(host: str, value: str) -> bool:
    parts = PurePosixPath(value).parts
    name = parts[-1].lower()
    if any(part.lower() in _SECRET_PARTS for part in parts):
        return False
    if (
        name == ".env"
        or name.startswith(".env.")
        or name.endswith((".pem", ".key", ".p12", ".pfx"))
    ):
        return False
    if name in {
        "credentials",
        "credentials.json",
        "auth.json",
        "id_rsa",
        "id_ed25519",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".git-credentials",
    }:
        return False
    if any(part in {".codex", ".claude", ".agents"} for part in parts):
        return is_editable_path(host, value)
    if name in {"agents.md", "agents.override.md", "claude.md", "claude.local.md", ".mcp.json"}:
        return is_editable_path(host, value)
    return True


def read_regular(path: Path, *, limit: int, root: Path | None = None) -> bytes:
    """Read through descriptor-anchored parents with one canonical filesystem policy."""
    path = Path(os.path.abspath(path))
    boundary = path.parent if root is None else root
    try:
        relative = path.relative_to(boundary).as_posix()
    except ValueError as exc:
        raise HarnessError("File is outside the approved project") from exc
    try:
        descriptor = open_directory(boundary)
        try:
            content, _mode = read_file_at(descriptor, relative, limit=limit)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise HarnessError(f"Cannot safely read file: {path.name}") from exc
    return content


def _keys(data: dict, allowed: set[str], required: set[str], name: str) -> None:
    if not isinstance(data, dict):
        raise HarnessError(f"{name} must be a JSON object")
    extra, missing = set(data) - allowed, required - set(data)
    if extra or missing:
        raise HarnessError(
            f"Invalid {name} fields", details={"unknown": sorted(extra), "missing": sorted(missing)}
        )


def _integer(value: object, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise HarnessError(f"{name} must be an integer between {low} and {high}")
    return value


def _number(value: object, name: str, low: float, high: float) -> float:
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)  # type: ignore[arg-type]
        or not low <= value <= high  # type: ignore[operator]
    ):
        raise HarnessError(f"{name} must be finite and between {low} and {high}")
    return float(value)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Budget:
    """Run limits. ``max_model_calls`` is the hard provider-request cap enforced by the
    gateway; ``max_estimated_cost_usd`` is enforced between requests from observed
    usage and configured token prices (an estimate, not a provider billing cap)."""

    max_wall_seconds: int = 300
    max_model_calls: int = 16
    max_estimated_cost_usd: float = 0.0
    max_concurrency: int = 1
    max_output_bytes: int = 262144

    @classmethod
    def parse(cls, data: dict) -> Budget:
        names = set(cls.__dataclass_fields__)
        _keys(data, names, names, "budget")
        cost = data["max_estimated_cost_usd"]
        if type(cost) not in (int, float) or not math.isfinite(cost) or not 0 <= cost <= 1000:
            raise HarnessError(
                "budget.max_estimated_cost_usd must be finite and between 0 and 1000"
            )
        return cls(
            _integer(data["max_wall_seconds"], "budget.max_wall_seconds", 1, 43_200),
            _integer(data["max_model_calls"], "budget.max_model_calls", 0, 100_000),
            float(cost),
            _integer(data["max_concurrency"], "budget.max_concurrency", 1, 4),
            _integer(data["max_output_bytes"], "budget.max_output_bytes", 1024, 2 * 1024 * 1024),
        )


@dataclass(frozen=True)
class NativeConfig:
    """Explicit native host execution settings; no value is inferred from the environment.

    ``auth_mode`` is ``subscription`` (Claude: the ``claude setup-token`` token in
    ``CLAUDE_CODE_OAUTH_TOKEN`` or the stored token file; Codex: the ChatGPT sign-in in
    its ``auth.json``) or ``api_key`` (``credential_env`` names the parent-process
    variable). ``credential_file`` overrides the default file in subscription mode. No
    credential value is ever stored, logged or passed to the sandbox. In ``api_key``
    mode token prices drive the estimated-cost limit and must come from the provider's
    current price list; a subscription is metered by the plan's own rate limits, so the
    request, token, session and wall-time caps are the enforced limits there.
    """

    executable: str
    model: str
    credential_env: str | None
    max_sessions: int
    max_total_tokens: int
    input_usd_per_million_tokens: float
    output_usd_per_million_tokens: float
    upstream_base_url: str | None = None
    session_timeout_seconds: int = 900
    max_turns: int = 40
    max_transcript_bytes: int = 8 * 1024 * 1024
    auth_mode: str = "api_key"
    credential_file: str | None = None

    REQUIRED = frozenset(
        {
            "executable",
            "model",
            "max_sessions",
            "max_total_tokens",
            "input_usd_per_million_tokens",
            "output_usd_per_million_tokens",
        }
    )

    @classmethod
    def parse(cls, data: dict, host: str = "codex") -> NativeConfig:
        names = set(cls.__dataclass_fields__)
        _keys(data, names, set(cls.REQUIRED), "native")
        executable = data["executable"]
        if (
            not isinstance(executable, str)
            or not executable.startswith("/")
            or len(executable) > 4096
            or any(char.isspace() or char == "\0" for char in executable)
            or ".." in PurePosixPath(executable).parts
        ):
            raise HarnessError("native.executable must be an absolute path without whitespace")
        model = data["model"]
        if not isinstance(model, str) or not re.fullmatch(_MODEL, model):
            raise HarnessError("native.model must be one explicit model identifier")
        if host == "claude" and model.lower() in CLAUDE_MODEL_ALIASES:
            # Claude Code resolves an alias to a full id before it sends a request, so
            # the gateway's exact model pin would refuse every request of the run.
            raise HarnessError(
                f"native.model must be the provider's full Claude model id, not the Claude "
                f"Code alias {model!r}: Claude Code sends the resolved id, which the "
                "gateway's model pin would refuse."
            )
        auth_mode = data.get("auth_mode", "api_key")
        if auth_mode not in AUTH_MODES:
            raise HarnessError("native.auth_mode must be subscription or api_key")
        credential = data.get("credential_env")
        if auth_mode == "api_key":
            if not isinstance(credential, str) or not (
                credential in CREDENTIAL_VARIABLES.get(host, frozenset())
                or _OPERATOR_CREDENTIAL.fullmatch(credential)
            ):
                allowed = ", ".join(sorted(CREDENTIAL_VARIABLES.get(host, ())))
                raise HarnessError(
                    f"native.credential_env must be a provider API-key variable ({allowed}) or "
                    "HARNESS_<NAME>_API_KEY in api_key mode"
                )
        else:
            expected = SUBSCRIPTION_VARIABLES.get(host)
            if credential is None:
                credential = expected
            elif credential != expected:
                raise HarnessError(
                    "native.credential_env in subscription mode is CLAUDE_CODE_OAUTH_TOKEN for "
                    "Claude and absent for Codex, whose ChatGPT sign-in is read from auth.json"
                )
        credential_file = data.get("credential_file")
        if credential_file is not None and (
            not isinstance(credential_file, str)
            or not credential_file.startswith("/")
            or len(credential_file) > 4096
            or any(char.isspace() or char == "\0" for char in credential_file)
            or ".." in PurePosixPath(credential_file).parts
        ):
            raise HarnessError("native.credential_file must be an absolute path without whitespace")
        upstream = data.get("upstream_base_url")
        if upstream is not None:
            validate_upstream(upstream)
        parsed = cls(
            executable,
            model,
            credential,
            _integer(data["max_sessions"], "native.max_sessions", 1, 512),
            _integer(data["max_total_tokens"], "native.max_total_tokens", 1, 2_000_000_000),
            _number(
                data["input_usd_per_million_tokens"],
                "native.input_usd_per_million_tokens",
                0,
                10_000,
            ),
            _number(
                data["output_usd_per_million_tokens"],
                "native.output_usd_per_million_tokens",
                0,
                10_000,
            ),
            upstream,
            _integer(
                data.get("session_timeout_seconds", 900), "native.session_timeout_seconds", 30, 3600
            ),
            _integer(data.get("max_turns", 40), "native.max_turns", 1, 200),
            _integer(
                data.get("max_transcript_bytes", 8 * 1024 * 1024),
                "native.max_transcript_bytes",
                64 * 1024,
                32 * 1024 * 1024,
            ),
        )
        return replace(parsed, auth_mode=auth_mode, credential_file=credential_file)


@dataclass(frozen=True)
class RunConfig:
    target_host: str
    input_paths: tuple[str, ...]
    editable_paths: tuple[str, ...]
    validation_commands: tuple[tuple[str, ...], ...]
    budget: Budget
    validation_repetitions: int = 2
    mode: str = "parallel"
    k: int = 1
    schema_version: int = SCHEMA_VERSION
    native: NativeConfig | None = None
    # Approved inputs (normally the acceptance tests) restored to their snapshot bytes
    # before each native validation check, so a rollout cannot pass by editing them.
    protected_paths: tuple[str, ...] = ()

    @classmethod
    def parse(cls, data: dict) -> RunConfig:
        names = set(cls.__dataclass_fields__)
        _keys(data, names, names - {"native", "protected_paths"}, "configuration")
        if type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION:
            raise HarnessError(
                "Only fresh schema_version 1 is supported; no legacy migration is performed"
            )
        host = data["target_host"]
        if not isinstance(host, str) or host not in _HOSTS:
            raise HarnessError("target_host must be codex or claude")
        if data["mode"] not in ("parallel", "sequential"):
            raise HarnessError("Choose exactly one mode: parallel or sequential")
        paths = {}
        for field in ("input_paths", "editable_paths"):
            values = data[field]
            if not isinstance(values, list) or not 1 <= len(values) <= 2000:
                raise HarnessError(f"{field} must contain 1 to 2000 explicit file paths")
            checked = tuple(relative_path(value) for value in values)
            if len(set(checked)) != len(checked):
                raise HarnessError(f"Duplicate paths in {field}")
            paths[field] = checked
        if not all(is_editable_path(host, name) for name in paths["editable_paths"]):
            raise HarnessError(
                "Editable paths are restricted to the host's root instructions and skill SKILL.md files"
            )
        if not all(_source_allowed(host, name) for name in paths["input_paths"]):
            raise HarnessError(
                "Input scope includes credential files or unapproved host configuration"
            )
        commands = data["validation_commands"]
        if not isinstance(commands, list) or not 1 <= len(commands) <= 20:
            raise HarnessError("validation_commands must contain 1 to 20 explicit argv arrays")
        normalized = []
        for command in commands:
            if not isinstance(command, list) or not 1 <= len(command) <= 128:
                raise HarnessError(
                    "Each validation command must be an argv array, never a shell string"
                )
            if any(
                not isinstance(arg, str) or not arg or len(arg) > 8192 or "\0" in arg
                for arg in command
            ):
                raise HarnessError(
                    "Command arguments must be bounded, nonempty strings without NUL"
                )
            try:
                command_bytes = sum(len(arg.encode("utf-8")) + 1 for arg in command)
            except UnicodeError as exc:
                raise HarnessError("Command arguments must be valid UTF-8") from exc
            if command_bytes > 128 * 1024:
                raise HarnessError("Each command must fit the runner's 128 KiB argument bound")
            normalized.append(tuple(command))
        if len(json.dumps(data, ensure_ascii=True).encode()) > MAX_CONFIG_BYTES:
            raise HarnessError("Configuration exceeds its 128 KiB serialized size bound")
        return cls(
            host,
            paths["input_paths"],
            paths["editable_paths"],
            tuple(normalized),
            Budget.parse(data["budget"]),
            _integer(data["validation_repetitions"], "validation_repetitions", 2, 5),
            data["mode"],
            _integer(data["k"], "k", 1, 4),
            SCHEMA_VERSION,
            None if data.get("native") is None else NativeConfig.parse(data["native"], host),
            _protected(data.get("protected_paths", []), paths["input_paths"]),
        )

    @classmethod
    def load(cls, path: Path) -> RunConfig:
        try:
            raw = json.loads(
                read_regular(path, limit=MAX_CONFIG_BYTES),
                parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)),
                object_pairs_hook=_unique_object,
            )
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise HarnessError(
                "Configuration must be valid UTF-8 JSON with unique keys and finite numbers"
            ) from exc
        return cls.parse(raw)

    def to_dict(self) -> dict:
        return json.loads(json.dumps(asdict(self)))

    def forecast(self) -> dict:
        # Existing recursion: k baselines + 2k probes + k compositions. At most
        # two proposal-validation attempts, each allowing two transport attempts.
        selection = 0 if self.k == 1 else 1
        validation = 2 * self.validation_repetitions
        native = self.native
        result = {
            "mode": self.mode,
            "k": self.k,
            "rollout_sessions": 4 * self.k,
            "improvement_stages": 3 * self.k,
            "selection_sessions": selection,
            "minimum_model_sessions": 7 * self.k + selection,
            "maximum_model_sessions_with_retries": 16 * self.k + 2 * selection,
            "independent_validation_rollouts": validation,
            "minimum_native_sessions": 7 * self.k + selection + validation,
            "maximum_native_sessions": 16 * self.k + 2 * selection + validation,
            "optional_reflection_sessions": {"minimum": 0, "maximum_with_retries": 0},
            "forecast_scope": "Core proposal, probe, composition and selection sessions, then "
            "independent baseline and candidate validation rollouts. Run-local experience "
            "reflection is not used for a single-task product run.",
            "validation_invocations_for_one_comparison": 2
            * len(self.validation_commands)
            * self.validation_repetitions,
            "trivial_selection": self.k == 1,
            "call_semantics": "A native CLI session can make several provider calls. Sessions "
            "are counted separately from provider requests; the gateway caps requests.",
            "native_configured": native is not None,
        }
        if native is None:
            result["cost_enforcement"] = (
                "No native section: no model execution is possible, so no spend can occur."
            )
            return result
        result["enforced_limits"] = {
            "wall_seconds": {"limit": self.budget.max_wall_seconds, "enforcement": "hard"},
            "native_sessions": {"limit": native.max_sessions, "enforcement": "hard"},
            "concurrent_sessions": {"limit": self.budget.max_concurrency, "enforcement": "hard"},
            "provider_requests": {
                "limit": self.budget.max_model_calls,
                "enforcement": "hard, counted by the gateway before forwarding",
            },
            "total_tokens": {
                "limit": native.max_total_tokens,
                "enforcement": "hard between requests; one in-flight response can overshoot",
            },
            "estimated_cost_usd": {
                "limit": self.budget.max_estimated_cost_usd,
                "enforcement": "estimated from gateway-observed tokens and configured prices; "
                "enforced between requests; not a provider billing cap",
            },
            "session_seconds": {"limit": native.session_timeout_seconds, "enforcement": "hard"},
            "session_transcript_bytes": {
                "limit": native.max_transcript_bytes,
                "enforcement": "hard; an output flood ends the session as incomplete",
            },
        }
        result["cost_enforcement"] = (
            "Requests are capped by the gateway; the dollar figure is an estimate from configured "
            "token prices and is not an authoritative provider billing cap."
        )
        minimum = result["minimum_native_sessions"]
        wall_needed = (
            math.ceil(minimum / self.budget.max_concurrency) * native.session_timeout_seconds
        )
        result["sizing"] = {
            "sessions_cover_retries": native.max_sessions >= result["maximum_native_sessions"],
            "requests_per_session_at_cap": self.budget.max_model_calls // minimum,
            "wall_seconds_if_minimum_sessions_run_to_timeout": wall_needed,
            "wall_budget_covers_minimum_sessions": self.budget.max_wall_seconds >= wall_needed,
            "max_turns_per_session": native.max_turns,
            "meaning": "Arithmetic on the configured limits; nothing here raises a limit. A "
            "session that reaches its timeout or turn cap is incomplete and its checks "
            "count as failed.",
        }
        return result

    def identity(
        self, project: Path, task: str, snapshot: dict, *, native_host: dict | None = None
    ) -> dict:
        if native_host is not None and self.native is None:
            raise HarnessError("Native identity requires a native configuration section")
        digest = hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        native = native_host is not None
        return {
            **self.to_dict(),
            "runtime_version": __version__,
            "engine_version": "method-2",
            "input_scope": "exact_files",
            "plugin_version": __version__,
            "runtime_source_sha256": runtime_source_digest(),
            "project_root": str(project),
            "project_revision": digest,
            "task": task,
            "task_id": "task-" + hashlib.sha256(task.encode()).hexdigest()[:16],
            "sandbox_policy": NATIVE_SANDBOX if native else OFFLINE_SANDBOX,
            "experience_snapshot": None,
            "model_execution": NATIVE_EXECUTION if native else OFFLINE_EXECUTION,
            "native_host": dict(native_host) if native_host is not None else None,
        }


def _protected(values: object, inputs: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(values, list) or len(values) > 2000:
        raise HarnessError("protected_paths must be a list of approved input paths")
    checked = tuple(relative_path(value) for value in values)
    if len(set(checked)) != len(checked) or not set(checked) <= set(inputs):
        raise HarnessError("protected_paths must be unique entries of input_paths")
    return checked


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def template(host: str = "codex") -> dict:
    instruction = _HOSTS[host][0]
    return RunConfig(
        host,
        ("README.md", "tests/test_harness.py"),
        (instruction,),
        (("python3", "-m", "unittest", "discover", "-s", "tests"),),
        Budget(),
    ).to_dict()


def native_template(host: str, model: str, executable: str, auth_mode: str = "api_key") -> dict:
    """A reviewable native section. In ``api_key`` mode prices are zero on purpose:
    refine refuses to run until the operator enters the provider's current token prices
    and a cost cap. In ``subscription`` mode the sign-in's plan limits apply instead."""
    if auth_mode not in AUTH_MODES:
        raise HarnessError("auth_mode must be subscription or api_key")
    data = template(host)
    data["budget"] = {**data["budget"], "max_wall_seconds": 3600, "max_model_calls": 400}
    # The acceptance tests must not be editable by a rollout's agent before checks run.
    data["protected_paths"] = ["tests/test_harness.py"]
    if auth_mode == "subscription":
        credential_env = SUBSCRIPTION_VARIABLES.get(host)
    else:
        credential_env = "ANTHROPIC_API_KEY" if host == "claude" else "OPENAI_API_KEY"
    data["native"] = asdict(
        NativeConfig(
            executable=executable,
            model=model,
            credential_env=credential_env,
            auth_mode=auth_mode,
            max_sessions=16,
            max_total_tokens=4_000_000,
            input_usd_per_million_tokens=0.0,
            output_usd_per_million_tokens=0.0,
        )
    )
    RunConfig.parse(data)
    return data


MAX_DISCOVERED_TESTS = 500


def _regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _test_files(project: Path, host: str) -> list[str] | None:
    """Regular files below ``tests/``, without following any symlink; ``None`` past the bound."""
    top = project / "tests"
    try:
        if not stat.S_ISDIR(os.lstat(top).st_mode):
            return []
    except OSError:
        return []
    found = []
    for directory, folders, files in os.walk(top, followlinks=False):
        folders[:] = sorted(
            name for name in folders if name != "__pycache__" and not name.startswith(".")
        )
        for name in sorted(files):
            path = Path(directory) / name
            if name.startswith(".") or name.endswith((".pyc", ".pyo")) or not _regular_file(path):
                continue
            relative = path.relative_to(project).as_posix()
            try:
                relative = relative_path(relative)
            except HarnessError:
                continue
            if not _source_allowed(host, relative) or os.lstat(path).st_size > MAX_FILE_BYTES:
                continue
            found.append(relative)
            if len(found) > MAX_DISCOVERED_TESTS:
                return None
    return sorted(found)


def project_template(project: Path, data: dict) -> tuple[dict, list[str], list[str] | None]:
    """Replace a template's placeholder inputs with files that exist in ``project``.

    The inputs become the top-level README.md, when present, and every regular file below
    ``tests/``, the template check's discovery root; those test files are also protected,
    so a rollout cannot pass by editing them. Nothing is read or followed through a
    symlink. The result is still a proposal: source files the checks import must be added
    by the operator. Returns the configuration, the input paths absent from the project
    and the discovered test files (``None`` when ``tests/`` exceeds the discovery bound).
    """
    tests = _test_files(project, data["target_host"])
    if tests:
        readme = ["README.md"] if _regular_file(project / "README.md") else []
        data = {**data, "input_paths": readme + tests, "protected_paths": tests}
    missing = [name for name in data["input_paths"] if not _regular_file(project / name)]
    RunConfig.parse(data)
    return data, missing, tests


def runtime_source_digest() -> str:
    """Bind identity to actual installed product/core code, including local edits."""
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()
