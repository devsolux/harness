"""Credential-isolated provider gateway with independently enforced limits.

The native host CLI runs in a sandbox without network access. Its only route to
a model provider is a loopback forwarder to this gateway's Unix socket, which
runs in the Harness parent process (a thread, not a daemon or service). The
gateway owns three responsibilities no other component can:

* **Credential isolation.** The real provider credential is read once from the
  parent environment and injected upstream. Sandboxed sessions receive only a
  per-session random token that is useless outside this gateway and is revoked
  when the session ends.
* **Hard request limit.** Every forwarded request is counted before it is sent;
  the configured maximum is never exceeded.
* **Token and estimated-cost limits.** Usage is read from each provider
  response. New requests are refused once either limit is reached. A request
  already in flight can overshoot by at most its own usage, and the cost is an
  estimate from configured token prices, not a provider billing cap. If usage
  cannot be observed for a model response the gateway stops (fail closed).

Only fixed provider routes are forwarded to one fixed HTTPS origin. Upstream
401/403 trips the gateway. Refusals use a non-retryable 400, which both host CLIs
were observed to stop on after a single request.
"""

from __future__ import annotations

import base64
import http.client
import json
import math
import os
import re
import secrets
import socket
import socketserver
import ssl
import stat
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from .errors import HarnessError

_ANTHROPIC_ROUTES = {
    ("POST", "/v1/messages"): {"model": True, "query": {"", "beta=true"}},
    ("POST", "/v1/messages/count_tokens"): {"model": False, "query": {"", "beta=true"}},
    ("GET", "/v1/models"): {"model": False, "query": None},
}
# One profile per (provider, credential kind). ``family`` selects the wire format the
# usage meter reads; ``inject`` says how the real credential is attached upstream.
PROVIDERS: dict[str, dict[str, Any]] = {
    "anthropic": {
        "family": "anthropic",
        "inject": "api_key",
        "upstream": "https://api.anthropic.com",
        "routes": _ANTHROPIC_ROUTES,
    },
    # A Claude subscription token (claude setup-token): Claude Code sends it as a Bearer
    # with its own anthropic-beta header, which passes through unchanged.
    "anthropic_oauth": {
        "family": "anthropic",
        "inject": "bearer",
        "upstream": "https://api.anthropic.com",
        "routes": _ANTHROPIC_ROUTES,
    },
    "openai": {
        "family": "openai",
        "inject": "bearer",
        "upstream": "https://api.openai.com",
        "routes": {
            ("POST", "/v1/responses"): {"model": True, "query": {""}},
            ("GET", "/v1/models"): {"model": False, "query": None},
        },
    },
    # A ChatGPT sign-in: the sandboxed Codex is unchanged (custom provider at the
    # forwarder); the gateway alone translates to the ChatGPT backend, which speaks the
    # same Responses wire format: /v1/responses becomes /backend-api/codex/responses with
    # a Bearer access token, the account id header and store=false.
    "openai_chatgpt": {
        "family": "openai",
        "inject": "bearer_account",
        "upstream": "https://chatgpt.com/backend-api/codex",
        "routes": {
            ("POST", "/v1/responses"): {"model": True, "query": {""}, "upstream_path": "/responses"},
            ("GET", "/v1/models"): {"model": False, "query": None, "upstream_path": "/models"},
        },
    },
}
AUTH_MODES = ("subscription", "api_key")
HOST_PROVIDER = {"claude": "anthropic", "codex": "openai"}
SUBSCRIPTION_PROVIDER = {"claude": "anthropic_oauth", "codex": "openai_chatgpt"}


def provider_for(host: str, auth_mode: str = "api_key") -> str:
    """The gateway profile for one host and credential kind."""
    if auth_mode not in AUTH_MODES:
        raise HarnessError("native.auth_mode must be subscription or api_key.")
    table = SUBSCRIPTION_PROVIDER if auth_mode == "subscription" else HOST_PROVIDER
    if host not in table:
        raise HarnessError("target_host must be codex or claude.")
    return table[host]


def upstream_host(provider: str, upstream: str | None) -> str:
    """The host that would receive the credential."""
    return validate_upstream(upstream or PROVIDERS[provider]["upstream"])[1]


def check_upstream(provider: str, upstream: str | None, allowed_host: str | None) -> str:
    """Refuse a non-default credential destination unless the user named it on the CLI."""
    host = upstream_host(provider, upstream)
    if host != upstream_host(provider, None) and host != allowed_host:
        raise HarnessError(
            f"native.upstream_base_url sends the provider credential to {host}, not the "
            f"provider's own host. Re-run with --allow-upstream {host} only if you trust it.",
            "invalid_request",
        )
    return host


_DROP_REQUEST = frozenset(
    {
        "authorization",
        "x-api-key",
        "cookie",
        "host",
        "connection",
        "keep-alive",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "accept-encoding",
        "openai-organization",
        "openai-project",
        "chatgpt-account-id",
    }
)
_KEEP_RESPONSE = re.compile(
    r"(content-type|retry-after|request-id|x-request-id|anthropic-ratelimit-.*|"
    r"x-ratelimit-.*|openai-processing-ms|openai-version)\Z"
)
_TOKEN = re.compile(r"hgw-[A-Za-z0-9_-]{43}\Z")
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
MAX_RECORDS = 20_000


@dataclass(frozen=True)
class GatewayLimits:
    max_requests: int
    max_total_tokens: int
    max_cost_usd: float
    input_usd_per_million_tokens: float
    output_usd_per_million_tokens: float
    max_request_bytes: int = 32 * 1024 * 1024
    max_response_bytes: int = 64 * 1024 * 1024
    upstream_timeout_seconds: float = 600

    def __post_init__(self) -> None:
        for name in ("max_requests", "max_total_tokens", "max_request_bytes", "max_response_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise HarnessError(f"Gateway {name} must be a positive integer.")
        # A zero cost cap or zero prices mean "not metered in dollars": a subscription is
        # bounded by its plan limits and by the hard request, token and wall caps.
        for name in (
            "max_cost_usd",
            "input_usd_per_million_tokens",
            "output_usd_per_million_tokens",
            "upstream_timeout_seconds",
        ):
            value = getattr(self, name)
            floor = 0 if name != "upstream_timeout_seconds" else None
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or (value <= 0 if floor is None else value < 0)
            ):
                raise HarnessError(f"Gateway {name} must be a non-negative finite number.")


def validate_upstream(url: str, *, allow_loopback_http: bool = False) -> tuple[str, str, int, str]:
    """Return (scheme, host, port, path prefix) for one fixed upstream origin."""
    if not isinstance(url, str) or len(url) > 512 or any(c.isspace() for c in url):
        raise HarnessError("The provider upstream must be a URL without whitespace.")
    parts = urlsplit(url)
    loopback = parts.hostname == "127.0.0.1"
    if parts.scheme != "https" and not (
        allow_loopback_http and parts.scheme == "http" and loopback
    ):
        raise HarnessError("The provider upstream must use HTTPS.")
    if (
        not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", parts.hostname)
    ):
        raise HarnessError("The provider upstream must be a plain origin without credentials.")
    prefix = parts.path.rstrip("/")
    if prefix and not re.fullmatch(r"(/[A-Za-z0-9._~-]+)+", prefix):
        raise HarnessError("The provider upstream path prefix is not canonical.")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return parts.scheme, parts.hostname, port, prefix


def read_credential(name: str) -> str:
    """Read the explicitly named credential variable from the parent process."""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", name):
        raise HarnessError("native.credential_env must name an environment variable.")
    value = os.environ.get(name, "")
    if not value:
        raise HarnessError(
            f"The provider credential variable {name} is not set in this terminal. Export it "
            "for this command only; Harness never stores or forwards it to the sandbox.",
            "unsupported_environment",
        )
    if len(value) > 4096 or not re.fullmatch(r"[\x21-\x7e]+", value):
        raise HarnessError(
            f"The provider credential in {name} is not a single printable token.",
            "unsupported_environment",
        )
    return value


AUTH_DIR_VARIABLE = "HARNESS_AUTH_DIR"
CLAUDE_TOKEN_FILE = "claude-oauth-token"
CODEX_AUTH_FILE = "auth.json"
SUBSCRIPTION_EXPIRY_MARGIN_SECONDS = 15 * 60
_CLAUDE_TOKEN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"


def launcher(environ: Mapping[str, str] | None = None) -> str:
    """The command a user types for a next step: ``harness-docker`` inside the container
    that wrapper starts (it sets HARNESS_DOCKER=1), otherwise ``harness``. A sign-in or
    review run on the host would miss the container's volumes."""
    env = os.environ if environ is None else environ
    return "harness-docker" if env.get("HARNESS_DOCKER") == "1" else "harness"


def auth_directory(environ: Mapping[str, str] | None = None) -> Path:
    """Where `harness login claude` keeps the subscription token (0700, 0600 files)."""
    env = os.environ if environ is None else environ
    explicit = env.get(AUTH_DIR_VARIABLE)
    if explicit:
        return Path(explicit)
    config_home = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "harness"


def default_credential_file(host: str, environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    if host == "codex":
        return Path(env.get("CODEX_HOME") or str(Path.home() / ".codex")) / CODEX_AUTH_FILE
    return auth_directory(env) / CLAUDE_TOKEN_FILE


def _private_file_text(path: Path, *, what: str) -> str:
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise HarnessError(f"{what} is not available: {path} does not exist.", "unsupported_environment") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise HarnessError(
            f"{what} must be a private regular file (mode 0600): {path}", "unsupported_environment"
        )
    if info.st_size > 65536:
        raise HarnessError(f"{what} is unexpectedly large: {path}", "unsupported_environment")
    with open(path, "r", encoding="utf-8", errors="strict") as handle:
        return handle.read()


def jwt_claims(token: str) -> dict[str, Any]:
    """The payload of a JWT-shaped token without any verification; {} when not a JWT."""
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    payload = parts[1]
    try:
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        claims = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return {}
    return claims if isinstance(claims, dict) else {}


def read_subscription_credential(
    host: str,
    credential_env: str | None = None,
    credential_file: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, str | None]:
    """The subscription credential the gateway injects, read once; never written back.

    Claude: the one-year token from ``claude setup-token``, from the named variable
    (``CLAUDE_CODE_OAUTH_TOKEN``) or the private token file. Codex: its own ChatGPT
    ``auth.json`` (``auth_mode`` chatgpt), whose access token and account id are used
    as Codex itself would; a token that is expired or within fifteen minutes of expiry
    is refused, because Harness never calls the refresh endpoint (OpenAI reserves that
    to Codex): run ``codex login`` or any codex command to refresh it first.
    """
    env = os.environ if environ is None else environ
    if host == "claude":
        name = credential_env or _CLAUDE_TOKEN_VARIABLE
        if name != _CLAUDE_TOKEN_VARIABLE:
            raise HarnessError("The Claude subscription variable is CLAUDE_CODE_OAUTH_TOKEN.")
        value = env.get(name, "")
        source = name
        if not value:
            path = Path(credential_file) if credential_file else default_credential_file("claude", env)
            try:
                value = _private_file_text(path, what="The Claude subscription token file").strip()
            except HarnessError as exc:
                raise HarnessError(
                    f"No Claude subscription sign-in: export {name} from `claude setup-token`, "
                    f"or store it with `{launcher(env)} login claude`. ({exc})",
                    "unsupported_environment",
                ) from exc
            source = str(path)
        if len(value) > 4096 or not re.fullmatch(r"[\x21-\x7e]+", value):
            raise HarnessError(
                f"The Claude subscription token in {source} is not a single printable token.",
                "unsupported_environment",
            )
        return value, None
    if host != "codex":
        raise HarnessError("target_host must be codex or claude.")
    path = Path(credential_file) if credential_file else default_credential_file("codex", env)
    try:
        text = _private_file_text(path, what="The Codex ChatGPT sign-in (auth.json)")
        data = json.loads(text)
    except HarnessError as exc:
        raise HarnessError(
            "No Codex ChatGPT sign-in: run "
            + (
                "`harness-docker login codex`"
                if launcher(env) == "harness-docker"
                else "`codex login` (or `harness login codex`)"
            )
            + f" first. ({exc})",
            "unsupported_environment",
        ) from exc
    except ValueError as exc:
        raise HarnessError(f"The Codex auth file is not valid JSON: {path}", "unsupported_environment") from exc
    tokens = data.get("tokens") if isinstance(data, dict) else None
    mode = data.get("auth_mode") if isinstance(data, dict) else None
    if not isinstance(tokens, dict) or (mode not in (None, "chatgpt")):
        raise HarnessError(
            f"The Codex sign-in in {path} is not a ChatGPT sign-in (auth_mode {mode!r}); run "
            "`codex login` with your ChatGPT account, or use api_key mode.",
            "unsupported_environment",
        )
    access = tokens.get("access_token")
    if not isinstance(access, str) or len(access) > 8192 or not re.fullmatch(r"[\x21-\x7e]+", access):
        raise HarnessError(f"The Codex access token in {path} is missing or malformed.", "unsupported_environment")
    claims = jwt_claims(access)
    account = tokens.get("account_id")
    if not account:
        id_claims = jwt_claims(str(tokens.get("id_token") or ""))
        auth_claim = id_claims.get("https://api.openai.com/auth")
        account = auth_claim.get("chatgpt_account_id") if isinstance(auth_claim, dict) else None
    if not isinstance(account, str) or not _ACCOUNT_ID.fullmatch(account):
        raise HarnessError(f"The ChatGPT account id in {path} is missing or malformed.", "unsupported_environment")
    expires = claims.get("exp")
    if isinstance(expires, (int, float)) and not isinstance(expires, bool):
        remaining = float(expires) - time.time()
        if remaining < SUBSCRIPTION_EXPIRY_MARGIN_SECONDS:
            state = "has expired" if remaining <= 0 else f"expires in {int(remaining // 60)} minutes"
            raise HarnessError(
                f"The Codex ChatGPT access token {state}; Harness never refreshes it. Run "
                "`codex login` or any codex command to refresh, then retry.",
                "unsupported_environment",
            )
    return access, account


class _UsageMeter:
    """Read provider usage from a JSON body or an SSE stream without buffering it all.

    ``terminal`` records whether the provider's own end-of-response event (or a
    complete JSON body) was seen; without it the usage is partial by definition.
    """

    def __init__(self, provider: str, streaming: bool):
        self.provider = provider
        self.streaming = streaming
        self.pending = b""
        self.body = bytearray()
        self.fields: dict[str, int] = {}
        self.overflow = False
        self.terminal = False
        self.relayed_bytes = 0

    def _usage(self, usage: object) -> None:
        if not isinstance(usage, dict):
            return
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            value = usage.get(key)
            if type(value) is int and value >= 0:
                self.fields[key] = max(self.fields.get(key, 0), value)

    def _event(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("type")
        if self.provider == "anthropic":
            message = data.get("message")
            if isinstance(message, dict):
                self._usage(message.get("usage"))
            self._usage(data.get("usage"))
            if kind == "message_stop":
                self.terminal = True
        else:
            response = data.get("response")
            if isinstance(response, dict):
                self._usage(response.get("usage"))
            self._usage(data.get("usage"))
            if kind in ("response.completed", "response.incomplete", "response.failed"):
                self.terminal = True

    def feed(self, chunk: bytes) -> None:
        self.relayed_bytes += len(chunk)
        if not self.streaming:
            if len(self.body) + len(chunk) > 16 * 1024 * 1024:
                self.overflow = True
                return
            self.body.extend(chunk)
            return
        self.pending += chunk
        while b"\n" in self.pending:
            line, self.pending = self.pending.split(b"\n", 1)
            line = line.strip()
            if line.startswith(b"data:"):
                try:
                    self._event(json.loads(line[5:].strip() or b"null"))
                except (ValueError, RecursionError):
                    continue
        if len(self.pending) > 16 * 1024 * 1024:
            self.overflow = True
            self.pending = b""

    def finish(self) -> dict[str, int] | None:
        """Complete usage, or ``None`` when it is partial, unparseable or oversized."""
        if not self.streaming and not self.overflow:
            try:
                parsed = json.loads(bytes(self.body) or b"null")
            except (ValueError, RecursionError):
                parsed = None
            if isinstance(parsed, dict):
                self._event(parsed)
                self.terminal = True
        if (
            self.overflow
            or not self.terminal
            or "input_tokens" not in self.fields
            or "output_tokens" not in self.fields
        ):
            return None
        return dict(self.fields)


INTERRUPTED_OUTPUT_ALLOWANCE = 4096


def _conservative(body: bytes, meter: _UsageMeter) -> dict[str, int]:
    """Charge a partial response: never less than observed, usually much more.

    Output is charged at the request's declared maximum when it has one; otherwise
    at one token per relayed byte plus a fixed allowance for tokens generated after
    the last relayed byte. Unseen input is charged at one token per request byte.
    """
    try:
        request = json.loads(body) if body else None
    except (ValueError, RecursionError):
        request = None
    maximum = None
    if isinstance(request, dict):
        declared = request.get("max_tokens", request.get("max_output_tokens"))
        if type(declared) is int and declared > 0:
            maximum = declared
    observed = meter.fields
    output = maximum if maximum is not None else meter.relayed_bytes + INTERRUPTED_OUTPUT_ALLOWANCE
    return {
        "input_tokens": max(observed.get("input_tokens", 0), 0 if observed else len(body)),
        "cache_creation_input_tokens": observed.get("cache_creation_input_tokens", 0),
        "cache_read_input_tokens": observed.get("cache_read_input_tokens", 0),
        "output_tokens": max(output, observed.get("output_tokens", 0)),
    }


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False


class ProviderGateway:
    """One run-scoped gateway: start(), issue() a token per session, close()."""

    def __init__(
        self,
        provider: str,
        credential: str,
        limits: GatewayLimits,
        socket_path: Path,
        *,
        upstream: str | None = None,
        model: str | None = None,
        on_stop: Callable[[str, str], None] | None = None,
        allow_loopback_http_upstream: bool = False,
        account_id: str | None = None,
    ):
        if provider not in PROVIDERS:
            raise HarnessError("Unsupported provider for the native gateway.")
        if PROVIDERS[provider]["inject"] == "bearer_account":
            if not isinstance(account_id, str) or not _ACCOUNT_ID.fullmatch(account_id):
                raise HarnessError("The ChatGPT account id is missing or malformed.")
        elif account_id is not None:
            raise HarnessError("An account id applies only to the ChatGPT profile.")
        if not isinstance(limits, GatewayLimits):
            raise HarnessError("Validated gateway limits are required.")
        if not isinstance(credential, str) or not re.fullmatch(r"[\x21-\x7e]{1,4096}", credential):
            raise HarnessError("The provider credential must be a single printable token.")
        self.provider = provider
        self.family = PROVIDERS[provider]["family"]
        self.inject = PROVIDERS[provider]["inject"]
        self.account_id = account_id
        self.limits = limits
        self.model = model
        self.routes = PROVIDERS[provider]["routes"]
        self.scheme, self.host, self.port, self.prefix = validate_upstream(
            upstream or PROVIDERS[provider]["upstream"],
            allow_loopback_http=allow_loopback_http_upstream,
        )
        self.socket_path = Path(socket_path)
        self._credential = credential
        self._on_stop = on_stop
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._sessions: dict[str, dict[str, Any]] = {}
        self._records: list[dict[str, Any]] = []
        self._inflight: dict[int, tuple[str, http.client.HTTPConnection]] = {}
        self._handlers = 0
        self.requests = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.estimated_cost_usd = 0.0
        self.refusals = 0
        self.stop_reason: str | None = None
        self.stop_code = "budget_exhausted"
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self._ssl = ssl.create_default_context()

    # ----- lifecycle -------------------------------------------------------------
    def start(self) -> ProviderGateway:
        parent = self.socket_path.parent
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise HarnessError("The gateway socket directory must be private.", "integrity_error")
        if len(str(self.socket_path).encode()) > 100:
            raise HarnessError(
                "The gateway socket path is too long for AF_UNIX; use a shorter TMPDIR.",
                "unsupported_environment",
            )
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "HarnessGateway"
            sys_version = ""

            def log_message(self, format, *args):  # noqa: A002 - http.server API
                return

            def address_string(self) -> str:
                return "sandbox"

            def do_GET(self):  # noqa: N802 - http.server API
                gateway._handle(self)

            def do_POST(self):  # noqa: N802 - http.server API
                gateway._handle(self)

            def do_PUT(self):  # noqa: N802 - http.server API
                gateway._refuse(self, "Method is not allowed through the Harness gateway.")

            do_DELETE = do_PATCH = do_PUT  # noqa: N815 - http.server API

        old_umask = os.umask(0o177)
        try:
            self._server = _Server(str(self.socket_path), Handler)
        finally:
            os.umask(old_umask)
        os.chmod(self.socket_path, 0o600)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="harness-gateway", daemon=True
        )
        self._thread.start()
        return self

    def close(self, *, drain_seconds: float = 15) -> None:
        """Stop accepting, abort in-flight upstream requests and wait for their charges."""
        with self._lock:
            for session in self._sessions.values():
                session["active"] = False
            connections = [connection for _, connection in self._inflight.values()]
        for connection in connections:
            _abort(connection)
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        with self._idle:
            self._idle.wait_for(lambda: self._handlers == 0, timeout=drain_seconds)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        self._credential = ""

    def __enter__(self) -> ProviderGateway:
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # ----- sessions and accounting ------------------------------------------------
    def issue(self, label: str) -> str:
        token = "hgw-" + secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = {
                "label": str(label)[:200],
                "active": True,
                "inflight": 0,
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "estimated_cost_usd": 0.0,
                "refusals": 0,
            }
        return token

    def revoke(self, token: str, *, drain_seconds: float = 10) -> dict[str, Any]:
        """End a session: abort its in-flight requests, wait for their charges, report."""
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return {}
            session["active"] = False
            connections = [conn for owner, conn in self._inflight.values() if owner == token]
        for connection in connections:
            _abort(connection)
        with self._idle:
            self._idle.wait_for(lambda: session["inflight"] == 0, timeout=drain_seconds)
            return {
                key: value for key, value in session.items() if key not in ("active", "inflight")
            }

    def stop(self, reason: str, code: str = "budget_exhausted") -> None:
        """Refuse every later request; ``code`` tells the run why (limit vs failure)."""
        callback = None
        with self._lock:
            if self.stop_reason is None:
                self.stop_reason = reason
                self.stop_code = code
                callback = self._on_stop
        if callback is not None:
            callback(reason, code)

    def exhausted(self) -> str | None:
        with self._lock:
            return self._limit_reason()

    def _limit_reason(self) -> str | None:
        if self.stop_reason is not None:
            return self.stop_reason
        limits = self.limits
        if self.requests >= limits.max_requests:
            return f"The provider request limit ({limits.max_requests}) is exhausted."
        if self.input_tokens + self.output_tokens >= limits.max_total_tokens:
            return f"The provider token limit ({limits.max_total_tokens}) is exhausted."
        if limits.max_cost_usd > 0 and self.estimated_cost_usd >= limits.max_cost_usd:
            return f"The estimated cost limit (${limits.max_cost_usd:.2f}) is exhausted."
        return None

    def usage(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provider": self.provider,
                "upstream_host": self.host,
                "model": self.model,
                "requests": self.requests,
                "refusals": self.refusals,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "total_tokens": self.input_tokens + self.output_tokens,
                "estimated_cost_usd": round(self.estimated_cost_usd, 6),
                "stop_reason": self.stop_reason,
                "in_flight_at_report": len(self._inflight),
                "limits": asdict(self.limits),
                "enforcement": {
                    "requests": "hard: counted before forwarding; never exceeded",
                    "tokens": "hard between requests; one in-flight response can overshoot",
                    "cost": "estimated from configured token prices (cache writes at 2x "
                    "input); enforced between requests; not a provider billing cap",
                    "interrupted_responses": "charged at the request's declared maximum, "
                    "else one token per relayed byte plus "
                    f"{INTERRUPTED_OUTPUT_ALLOWANCE} tokens",
                },
                "sessions": [
                    {k: v for k, v in session.items() if k not in ("active", "inflight")}
                    for session in self._sessions.values()
                ],
            }

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(record) for record in self._records]

    def _record(self, entry: dict[str, Any]) -> None:
        if len(self._records) < MAX_RECORDS:
            self._records.append(entry)

    # ----- HTTP handling ----------------------------------------------------------------
    def _error_body(self, message: str) -> bytes:
        if self.family == "anthropic":
            body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
        else:
            body = {
                "error": {
                    "message": message,
                    "type": "invalid_request_error",
                    "code": "harness_gateway_refused",
                }
            }
        return json.dumps(body).encode()

    def _refuse(
        self, handler: BaseHTTPRequestHandler, message: str, token: str | None = None
    ) -> None:
        with self._lock:
            self.refusals += 1
            session = self._sessions.get(token or "")
            if session is not None:
                session["refusals"] += 1
            self._record(
                {
                    "seq": len(self._records) + 1,
                    "session": session["label"] if session else None,
                    "method": handler.command,
                    "path": handler.path.split("?", 1)[0][:200],
                    "outcome": "refused",
                    "reason": message[:300],
                }
            )
        self._send_simple(handler, 400, self._error_body(message))

    def _client_token(self, handler: BaseHTTPRequestHandler) -> str:
        raw = handler.headers.get("x-api-key", "") if self.family == "anthropic" else ""
        if not raw:
            authorization = handler.headers.get("authorization", "")
            if authorization[:7].lower() == "bearer ":
                raw = authorization[7:].strip()
        return raw

    def _read_body(self, handler: BaseHTTPRequestHandler) -> bytes | None:
        maximum = self.limits.max_request_bytes
        if handler.headers.get("transfer-encoding", "").lower() == "chunked":
            body = bytearray()
            while True:
                line = handler.rfile.readline(1024)
                try:
                    size = int(line.split(b";", 1)[0].strip(), 16)
                except ValueError:
                    return None
                if size == 0:
                    handler.rfile.readline(1024)
                    return bytes(body)
                if size < 0 or len(body) + size > maximum:
                    return None
                body.extend(handler.rfile.read(size))
                handler.rfile.readline(1024)
        length = handler.headers.get("content-length")
        if length is None:
            return b""
        try:
            size = int(length)
        except ValueError:
            return None
        if size < 0:
            return None
        if size > maximum:
            # Discard (never buffer) a bounded oversize body so the client gets a clear 400.
            remaining = min(size, 4 * maximum)
            while remaining > 0:
                chunk = handler.rfile.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            return None
        return handler.rfile.read(size)

    def _connection(self) -> http.client.HTTPConnection:
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.host,
                self.port,
                timeout=self.limits.upstream_timeout_seconds,
                context=self._ssl,
            )
        return http.client.HTTPConnection(
            self.host, self.port, timeout=self.limits.upstream_timeout_seconds
        )

    def _admit(self, handler: BaseHTTPRequestHandler):
        """Validate route, token, body and model; return (route, token, session, body)."""
        path, _, query = handler.path.partition("?")
        if handler.headers.get("upgrade", "").lower() == "websocket":
            # The gateway speaks HTTP only; 426 is the signal Codex documents for falling
            # back from its WebSocket transport.
            self._read_body(handler)
            self._send_simple(handler, 426, self._error_body("Use HTTP through the gateway."))
            return None
        route = self.routes.get((handler.command, path))
        if (
            route is None
            or not re.fullmatch(r"[\x21-\x7e]{0,200}", query)
            or (route["query"] is not None and query not in route["query"])
        ):
            # Drain (bounded) before answering so the client sees the 400, not a reset.
            self._read_body(handler)
            self._refuse(handler, "This provider route is not allowed through the Harness gateway.")
            return None
        token = self._client_token(handler)
        with self._lock:
            session = self._sessions.get(token) if _TOKEN.fullmatch(token or "") else None
            if session is not None and not session["active"]:
                session = None
        if session is None:
            self._read_body(handler)
            self._refuse(handler, "Unknown or expired Harness session token.")
            return None
        body = self._read_body(handler)
        if body is None:
            self._refuse(
                handler, "The request body exceeds the gateway limit or is malformed.", token
            )
            return None
        if handler.command == "POST":
            encoding = handler.headers.get("content-encoding", "identity").lower()
            try:
                request = json.loads(body) if encoding == "identity" and body else None
            except (ValueError, RecursionError):
                request = None
            if not isinstance(request, dict):
                self._refuse(handler, "Gateway requests must be uncompressed JSON objects.", token)
                return None
            if self.model is not None and request.get("model") != self.model:
                self._refuse(
                    handler,
                    f"Harness pins the configured model {self.model!r}; requested "
                    f"{str(request.get('model'))[:100]!r}.",
                    token,
                )
                return None
        return route, token, session, body, path, query

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        with self._lock:
            self._handlers += 1
        try:
            admitted = self._admit(handler)
            if admitted is not None:
                self._forward(handler, *admitted)
        except Exception:  # never let an unexpected error skip accounting or leak details
            self._send_simple(handler, 502, self._error_body("The Harness gateway failed."))
        finally:
            with self._idle:
                self._handlers -= 1
                self._idle.notify_all()

    def _forward(self, handler, route, token, session, body, path, query) -> None:
        started = time.monotonic()
        with self._lock:
            reason = self._limit_reason()
            sequence = 0
            if reason is None:
                self.requests += 1
                session["requests"] += 1
                sequence = self.requests
        if reason is not None:
            self.stop(reason)
            self._refuse(handler, "Harness budget: " + reason, token)
            return
        headers = {
            key: value
            for key, value in handler.headers.items()
            if key.lower() not in _DROP_REQUEST and "\r" not in value and "\n" not in value
        }
        headers["Accept-Encoding"] = "identity"
        headers["Content-Length"] = str(len(body))
        if self.inject == "api_key":
            headers["x-api-key"] = self._credential
        else:
            headers["Authorization"] = "Bearer " + self._credential
            if self.inject == "bearer_account":
                headers["ChatGPT-Account-ID"] = self.account_id or ""
        upstream_path = route.get("upstream_path", path)
        target = self.prefix + upstream_path + (f"?{query}" if query else "")
        if self.provider == "openai_chatgpt" and route["model"]:
            # The ChatGPT backend does not store responses; Codex sends store=false itself
            # in that mode, so the translated request says the same.
            request = json.loads(body)
            request["store"] = False
            body = json.dumps(request, separators=(",", ":")).encode()
            headers["Content-Length"] = str(len(body))
        record: dict[str, Any] = {
            "seq": sequence,
            "session": session["label"],
            "method": handler.command,
            "path": path,
        }
        meter = _UsageMeter(self.family, False)
        status = 0
        accounted: list[bool] = []

        def account(relay_ok: bool) -> None:
            if not accounted:
                accounted.append(True)
                self._account(route, session, record, status, body, meter, relay_ok, started)

        connection = self._connection()
        with self._lock:
            self._inflight[sequence] = (token, connection)
            session["inflight"] += 1
        try:
            try:
                connection.request(handler.command, target, body=body or None, headers=headers)
                response = connection.getresponse()
            except (OSError, http.client.HTTPException, ValueError) as exc:
                with self._lock:
                    self._record(
                        {**record, "outcome": "upstream_error", "reason": type(exc).__name__}
                    )
                # The request may have reached the provider; charge it conservatively.
                status = 200 if route["model"] else 0
                meter.relayed_bytes = 0
                account(False)
                self._send_simple(
                    handler,
                    502,
                    self._error_body("The provider could not be reached through the gateway."),
                )
                return
            status = response.status
            if status in (401, 403):
                response.read(64 * 1024)
                reason = f"The provider rejected the configured credential (HTTP {status})."
                with self._lock:
                    self._record({**record, "status": status, "outcome": "auth_rejected"})
                accounted.append(True)
                # Stop before answering so no later request can slip in first.
                self.stop(reason, "execution_failed")
                self._refuse(handler, "Harness gateway stopped: " + reason, token)
                return
            meter.streaming = "text/event-stream" in response.getheader("content-type", "")
            relay_ok = self._relay(handler, response, meter, account)
            account(relay_ok)
        except Exception:
            account(False)
            raise
        finally:
            connection.close()
            with self._idle:
                self._inflight.pop(sequence, None)
                session["inflight"] -= 1
                self._idle.notify_all()

    def _account(
        self,
        route: dict[str, Any],
        session: dict[str, Any],
        record: dict[str, Any],
        status: int,
        body: bytes,
        meter: _UsageMeter,
        relay_ok: bool,
        started: float,
    ) -> None:
        """Charge observed usage; partial responses are charged conservatively."""
        success = 200 <= status < 300
        usage = meter.finish() if success and relay_ok else None
        estimated = False
        if usage is None and route["model"] and success:
            usage = _conservative(body, meter)
            estimated = True
        input_tokens = output_tokens = 0
        cost = 0.0
        if usage is not None:
            creation = usage.get("cache_creation_input_tokens", 0)
            plain = usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
            input_tokens = plain + creation
            output_tokens = usage.get("output_tokens", 0)
            cost = (
                (plain + 2 * creation) * self.limits.input_usd_per_million_tokens
                + output_tokens * self.limits.output_usd_per_million_tokens
            ) / 1_000_000
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self.estimated_cost_usd += cost
            session["input_tokens"] += input_tokens
            session["output_tokens"] += output_tokens
            session["estimated_cost_usd"] = round(session["estimated_cost_usd"] + cost, 6)
            self._record(
                {
                    **record,
                    "status": status,
                    "outcome": "forwarded" if relay_ok else "relay_interrupted",
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "estimated_cost_usd": round(cost, 6),
                    "usage_estimated": estimated,
                    "seconds": round(time.monotonic() - started, 3),
                }
            )

    def _send_simple(self, handler: BaseHTTPRequestHandler, status: int, body: bytes) -> None:
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.wfile.write(body)
        except (OSError, ValueError):
            pass
        handler.close_connection = True

    def _relay(
        self,
        handler: BaseHTTPRequestHandler,
        response: http.client.HTTPResponse,
        meter: _UsageMeter,
        account: Callable[[bool], None],
    ) -> bool:
        """Stream the upstream body as chunked HTTP/1.1, metering usage.

        ``account`` runs as soon as the provider's terminal event is parsed (and at
        the latest after the last byte), before that data reaches the client, so a
        client can never start its next request ahead of this charge.
        """
        total = 0
        try:
            handler.send_response(response.status)
            for key, value in response.getheaders():
                if _KEEP_RESPONSE.fullmatch(key.lower()):
                    handler.send_header(key, value)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Connection", "close")
            handler.end_headers()
            while True:
                chunk = response.read1(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > self.limits.max_response_bytes:
                    meter.overflow = True
                    account(False)
                    return False
                meter.feed(chunk)
                if meter.terminal:
                    account(True)
                handler.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                handler.wfile.flush()
            account(True)
            handler.wfile.write(b"0\r\n\r\n")
            handler.wfile.flush()
            return True
        except (OSError, http.client.HTTPException, ValueError):
            account(False)
            return False
        finally:
            handler.close_connection = True


def _abort(connection: http.client.HTTPConnection) -> None:
    """Close an upstream connection from another thread; its reader then fails."""
    sock = getattr(connection, "sock", None)
    try:
        if sock is not None:
            sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
