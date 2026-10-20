"""Native Codex/Claude execution: gateway, normalization, budgets and end-to-end refine.

Native CLIs and the Linux sandbox are replaced by explicit test doubles here; the
provider gateway, core recursion, state, validation and adoption are real. Each
fake CLI session makes a genuine HTTP request through the real gateway socket, so
request/token/cost accounting and credential isolation are exercised end to end.
Real-binary fidelity is covered separately in test_host_fidelity.py.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import cli, gateway, native, promotion, runner
from harness.project.errors import HarnessError
from harness.project.run_config import RunConfig, native_template, template
from harness.project.runner import CommandResult, SandboxStatus
from harness.project.state import StateStore, snapshot_project

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support.fake_provider import FakeProvider  # noqa: E402

CREDENTIAL = "sk-test-credential-value-0123456789"
HOST = {"executable": "/usr/bin/codex", "version": "codex-cli 0.163.0", "sha256": "a" * 64}


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str):
        super().__init__("localhost", timeout=10)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self._path)


def gateway_call(socket_path, token: str, host: str, *, body=None, path=None, model="test-model"):
    """What a sandboxed CLI does through the loopback forwarder."""
    connection = _UnixConnection(str(socket_path))
    if host == "codex":
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        target = path or "/v1/responses"
        payload = body or {"model": model, "stream": True, "input": "x"}
    else:
        headers = {"x-api-key": token, "Content-Type": "application/json"}
        target = path or "/v1/messages?beta=true"
        payload = body or {"model": model, "stream": True, "max_tokens": 64, "messages": []}
    connection.request("POST", target, body=json.dumps(payload), headers=headers)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, data


def codex_events(text: str) -> str:
    events = [
        {"type": "thread.started", "thread_id": "t"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": text}},
        {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 3}},
    ]
    return "\n".join(json.dumps(event) for event in events) + "\n"


def claude_events(text: str, *, is_error: bool = False, tools=("Read",)) -> str:
    events = [
        {
            "type": "system",
            "subtype": "init",
            "tools": list(tools),
            "mcp_servers": [],
            "skills": [],
        },
        {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}},
        {
            "type": "result",
            "subtype": "success",
            "is_error": is_error,
            "result": text,
            "usage": {"input_tokens": 5, "output_tokens": 3},
            "num_turns": 1,
        },
    ]
    return "\n".join(json.dumps(event) for event in events) + "\n"


class FakeNativeHost:
    """Stand-in for one sandboxed CLI session (argv/env/workspace contract only)."""

    def __init__(
        self,
        *,
        improve=True,
        flaky=False,
        requests_per_session=1,
        on_session=None,
        tamper=False,
        claude_tools=("Read",),
    ):
        self.improve = improve
        self.flaky = flaky
        self.tamper = tamper
        self.claude_tools = claude_tools
        self.requests_per_session = requests_per_session
        self.on_session = on_session
        self.sessions: list[dict] = []
        self.candidate_rollouts = 0
        self._lock = threading.Lock()

    def __call__(self, argv, workspace, policy, *, gateway_socket, env, max_output, stdin, cancel):
        host = "codex" if argv[1] == "exec" else "claude"
        token = env.get("HARNESS_GATEWAY_TOKEN") or env.get("ANTHROPIC_API_KEY")
        assert CREDENTIAL not in json.dumps(env), "credential leaked into the sandbox"
        assert token and token.startswith("hgw-")
        assert isinstance(policy, runner.RunnerPolicy)
        statuses = [
            gateway_call(gateway_socket, token, host)[0] for _ in range(self.requests_per_session)
        ]
        proposer = (workspace / "context").is_dir()
        if host == "claude":
            tools = argv[argv.index("--tools") + 1].split(",")
            assert ("Skill" not in tools) == proposer, "profile does not match the workspace"
        instruction = "AGENTS.md" if host == "codex" else "CLAUDE.md"
        with self._lock:
            self.sessions.append({"host": host, "proposer": proposer, "argv": list(argv)})
            count = len(self.sessions)
        if self.on_session is not None:
            self.on_session(count)
        if any(status != 200 for status in statuses):
            text = "provider refused"
            stdout = (
                json.dumps({"type": "turn.failed", "error": {"message": text}}) + "\n"
                if host == "codex"
                else claude_events(text, is_error=True)
            )
            return CommandResult(1, stdout, "", 0.01)
        if proposer:
            harness = workspace / "context" / "harness"
            if "```choice" in stdin or "Choose exactly one" in stdin:
                text = "<why>Only candidate.</why>\n```choice\nA\n```"
            else:
                if self.improve and (harness / instruction).is_file():
                    (harness / instruction).write_text("Improved instructions\n")
                text = "<notes>Name the required output file.</notes>"
        else:
            improved = "Improved" in (workspace / instruction).read_text()
            if improved:
                with self._lock:
                    self.candidate_rollouts += 1
                    number = self.candidate_rollouts
                if self.tamper:
                    (workspace / "README.md").write_text("PASS\n")
                    (workspace / "docs").mkdir(exist_ok=True)
                    (workspace / "docs" / "conftest.py").write_text("PASS\n")
                elif not (self.flaky and number % 2 == 0):
                    (workspace / "fixed.txt").write_text("done\n")
            text = "Task finished."
        stdout = (
            codex_events(text) if host == "codex" else claude_events(text, tools=self.claude_tools)
        )
        return CommandResult(0, stdout, "", 0.01)


def fake_check(argv, workspace, policy, **kwargs):
    passed = (
        (Path(workspace) / "fixed.txt").is_file()
        or (Path(workspace) / "README.md").read_text().startswith("PASS")
        or (Path(workspace) / "docs" / "conftest.py").is_file()
    )
    return CommandResult(0 if passed else 1, "ok" if passed else "missing fixed.txt", "", 0.01)


def native_data(host="codex"):
    data = native_template(host, "test-model", "/usr/bin/" + host)
    data["budget"]["max_estimated_cost_usd"] = 2.0
    data["native"]["input_usd_per_million_tokens"] = 1.0
    data["native"]["output_usd_per_million_tokens"] = 4.0
    return data


class NativeConfigTests(unittest.TestCase):
    def test_template_and_native_template_round_trip(self):
        self.assertIsNone(RunConfig.parse(template()).native)
        config = RunConfig.parse(native_data())
        self.assertIsNotNone(config.native)
        assert config.native is not None
        self.assertEqual(config.native.credential_env, "OPENAI_API_KEY")
        self.assertEqual(RunConfig.parse(config.to_dict()), config)
        claude = RunConfig.parse(native_data("claude"))
        assert claude.native is not None
        self.assertEqual(claude.native.credential_env, "ANTHROPIC_API_KEY")

    def test_claude_model_aliases_are_refused_for_the_full_id(self):
        # Claude Code sends the id an alias resolves to (observed with 2.1.292:
        # `--model sonnet` requests claude-sonnet-5-5), so the gateway's exact model pin
        # would refuse every request of a run configured with the alias.
        for alias in ("sonnet", "opus", "haiku", "default", "opusplan", "best", "Sonnet"):
            with self.subTest(alias=alias), self.assertRaisesRegex(HarnessError, "full Claude model id"):
                native_template("claude", alias, "/usr/bin/claude")
        full = native_template("claude", "claude-sonnet-5-5", "/usr/bin/claude")
        self.assertEqual(full["native"]["model"], "claude-sonnet-5-5")
        # Codex has no such aliases; its model ids pass through unchanged.
        self.assertEqual(native_template("codex", "sonnet", "/usr/bin/codex")["native"]["model"], "sonnet")

    def test_native_section_is_strict(self):
        cases = [
            ("executable", "codex"),
            ("executable", "/usr/bin/../../home/user/codex"),
            ("executable", "/usr/bin/co dex"),
            ("model", "model with space"),
            ("model", ""),
            ("credential_env", "openai_api_key"),
            ("credential_env", "OPENAI-KEY"),
            ("credential_env", "AWS_SECRET_ACCESS_KEY"),
            ("credential_env", "ANTHROPIC_API_KEY"),
            ("max_sessions", 0),
            ("max_sessions", 513),
            ("max_total_tokens", True),
            ("input_usd_per_million_tokens", float("nan")),
            ("output_usd_per_million_tokens", -1),
            ("upstream_base_url", "http://api.openai.com"),
            ("upstream_base_url", "https://user:pass@api.openai.com"),
            ("upstream_base_url", "https://api.openai.com/?x=1"),
            ("session_timeout_seconds", 3601),
            ("max_turns", 0),
            ("max_transcript_bytes", 1024),
            ("unknown_field", 1),
        ]
        for key, value in cases:
            data = native_data()
            data["native"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(HarnessError):
                RunConfig.parse(data)
        for missing in ("executable", "model", "credential_env", "max_sessions"):
            data = native_data()
            del data["native"][missing]
            with self.subTest(missing=missing), self.assertRaises(HarnessError):
                RunConfig.parse(data)

    def test_credential_variables_and_protected_paths_are_explicit(self):
        data = native_data()
        data["native"]["credential_env"] = "HARNESS_TEAM_API_KEY"
        self.assertEqual(RunConfig.parse(data).native.credential_env, "HARNESS_TEAM_API_KEY")
        data["protected_paths"] = ["tests/test_harness.py"]
        self.assertEqual(RunConfig.parse(data).protected_paths, ("tests/test_harness.py",))
        for value in (["README.md", "README.md"], ["unlisted.py"], "tests/test_harness.py"):
            data["protected_paths"] = value
            with self.subTest(value=value), self.assertRaises(HarnessError):
                RunConfig.parse(data)
        self.assertEqual(gateway.upstream_host("openai", None), "api.openai.com")
        with self.assertRaises(HarnessError):
            gateway.check_upstream("openai", "https://evil.example", None)
        self.assertEqual(
            gateway.check_upstream("openai", "https://proxy.example", "proxy.example"),
            "proxy.example",
        )

    def test_forecast_names_each_enforced_limit_honestly(self):
        forecast = RunConfig.parse(native_data()).forecast()
        self.assertEqual(forecast["minimum_native_sessions"], 11)
        limits = forecast["enforced_limits"]
        self.assertEqual(limits["provider_requests"]["limit"], 400)
        self.assertIn("not a provider billing cap", limits["estimated_cost_usd"]["enforcement"])
        self.assertIn("overshoot", limits["total_tokens"]["enforcement"])
        self.assertNotIn("enforced_limits", RunConfig.parse(template()).forecast())

    def test_native_identity_is_bound_and_validated_by_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(os.path.realpath(temporary))
            project = root / "project"
            project.mkdir()
            (project / "README.md").write_text("source\n")
            (project / "tests").mkdir()
            (project / "tests/test_harness.py").write_text("pass\n")
            (project / "AGENTS.md").write_text("Original\n")
            config = RunConfig.parse(native_data())
            paths = [*config.input_paths, *config.editable_paths]
            snapshot = snapshot_project(project, paths, files_only=True)
            store = StateStore(root / "state")
            baseline = {"AGENTS.md": "Original\n"}
            offline = config.identity(project, "Task.", snapshot)
            self.assertEqual(offline["model_execution"], "none")
            self.assertIsNone(offline["native_host"])
            identity = config.identity(project, "Task.", snapshot, native_host=HOST)
            self.assertEqual(identity["model_execution"], "native-gateway-v1")
            self.assertEqual(identity["sandbox_policy"], "linux-bwrap-native-gateway-v1")
            run_id = store.create_run(identity, baseline)
            self.assertEqual(store.load_run(run_id)["identity"]["native_host"], HOST)
            for changed in (
                {"native_host": None},
                {"native_host": {**HOST, "sha256": "short"}},
                {"sandbox_policy": "linux-bwrap-network-none-v1"},
                {"model_execution": "enabled"},
            ):
                with self.subTest(changed=changed), self.assertRaises(HarnessError):
                    store.create_run({**identity, **changed}, baseline)
            with self.assertRaises(HarnessError):
                store.create_run({**offline, "native_host": HOST}, baseline)
            with self.assertRaises(HarnessError):
                RunConfig.parse(template()).identity(project, "Task.", snapshot, native_host=HOST)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider()
        self.provider.__enter__()
        self.addCleanup(self.provider.__exit__, None, None, None)
        self.stops: list[tuple[str, str]] = []

    def gateway(self, provider="openai", **limits):
        directory = Path(tempfile.mkdtemp(prefix="hgw-", dir=os.path.realpath("/tmp")))
        self.addCleanup(lambda: directory.is_dir() and directory.rmdir())
        values = {
            "max_requests": 10,
            "max_total_tokens": 10_000,
            "max_cost_usd": 1.0,
            "input_usd_per_million_tokens": 1.0,
            "output_usd_per_million_tokens": 2.0,
            **limits,
        }
        instance = gateway.ProviderGateway(
            provider,
            CREDENTIAL,
            gateway.GatewayLimits(**values),
            directory / "g.sock",
            upstream=self.provider.base_url,
            on_stop=lambda reason, code: self.stops.append((reason, code)),
            allow_loopback_http_upstream=True,
        )
        instance.start()
        self.addCleanup(instance.close)
        return instance

    def test_request_cap_is_hard_and_credentials_are_exchanged(self):
        instance = self.gateway(max_requests=2)
        token = instance.issue("rollout:base1")
        self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 200)
        self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 200)
        status, body = gateway_call(instance.socket_path, token, "codex")
        self.assertEqual(status, 400)
        self.assertIn(b"request limit (2) is exhausted", body)
        self.assertEqual(len(self.provider.requests), 2)
        upstream = {request["headers"]["authorization"] for request in self.provider.requests}
        self.assertEqual(upstream, {"Bearer " + CREDENTIAL})
        self.assertEqual(instance.usage()["requests"], 2)
        self.assertEqual(self.stops[0][1], "budget_exhausted")

    def test_usage_is_metered_and_token_and_cost_limits_stop_new_requests(self):
        instance = self.gateway(max_total_tokens=30)
        token = instance.issue("proposal")
        self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 200)
        usage = instance.usage()
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (13, 5))
        self.assertAlmostEqual(usage["estimated_cost_usd"], (13 * 1 + 5 * 2) / 1e6)
        self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 200)
        self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 400)
        self.assertIn("token limit", instance.usage()["stop_reason"])
        cost = self.gateway(max_cost_usd=1e-9, provider="anthropic")
        token = cost.issue("rollout")
        self.assertEqual(gateway_call(cost.socket_path, token, "claude")[0], 200)
        self.assertEqual(gateway_call(cost.socket_path, token, "claude")[0], 400)
        self.assertIn("estimated cost limit", cost.usage()["stop_reason"])

    def test_unknown_revoked_tokens_routes_and_queries_are_refused(self):
        instance = self.gateway()
        token = instance.issue("session")
        path = instance.socket_path
        self.assertEqual(gateway_call(path, "hgw-" + "x" * 43, "codex")[0], 400)
        self.assertEqual(gateway_call(path, CREDENTIAL, "codex")[0], 400)
        self.assertEqual(gateway_call(path, token, "codex", path="/v1/files")[0], 400)
        self.assertEqual(gateway_call(path, token, "codex", path="/v1/responses?x=1")[0], 400)
        instance.revoke(token)
        self.assertEqual(gateway_call(path, token, "codex")[0], 400)
        self.assertEqual(self.provider.requests, [])
        self.assertEqual(instance.usage()["requests"], 0)

    def test_upstream_credential_rejection_trips_the_gateway(self):
        self.provider.status = 401
        instance = self.gateway(provider="anthropic")
        token = instance.issue("rollout")
        status, body = gateway_call(instance.socket_path, token, "claude")
        self.assertEqual(status, 400)
        self.assertIn(b"rejected the configured credential", body)
        self.assertEqual(self.stops[0][1], "execution_failed")
        self.provider.status = 200
        self.assertEqual(gateway_call(instance.socket_path, token, "claude")[0], 400)
        self.assertEqual(len(self.provider.requests), 1)
        self.assertNotIn(CREDENTIAL, json.dumps(instance.usage()))
        self.assertNotIn(CREDENTIAL, json.dumps(instance.records()))

    def test_partial_or_unobservable_usage_is_charged_conservatively(self):
        instance = self.gateway()
        token = instance.issue("session")
        with patch.object(gateway._UsageMeter, "finish", return_value=None):
            self.assertEqual(gateway_call(instance.socket_path, token, "codex")[0], 200)
        usage = instance.usage()
        self.assertIsNone(usage["stop_reason"])
        # No declared maximum: one token per relayed byte plus the fixed allowance.
        self.assertGreater(usage["output_tokens"], gateway.INTERRUPTED_OUTPUT_ALLOWANCE)
        self.assertTrue(instance.records()[-1]["usage_estimated"])
        bounded = self.gateway(provider="anthropic")
        token = bounded.issue("session")
        with patch.object(gateway._UsageMeter, "finish", return_value=None):
            self.assertEqual(gateway_call(bounded.socket_path, token, "claude")[0], 200)
        self.assertEqual(bounded.usage()["output_tokens"], 64)
        meter = gateway._UsageMeter("anthropic", True)
        meter.feed(
            b'data: {"type":"message_start","message":{"usage":{"input_tokens":9,'
            b'"output_tokens":1}}}\n'
        )
        self.assertIsNone(meter.finish(), "a stream without message_stop is partial")
        meter.feed(b'data: {"type":"message_stop"}\n')
        self.assertEqual(meter.finish(), {"input_tokens": 9, "output_tokens": 1})

    def test_model_pin_and_compressed_or_non_json_bodies_are_refused(self):
        directory = Path(tempfile.mkdtemp(prefix="hgw-", dir=os.path.realpath("/tmp")))
        self.addCleanup(lambda: directory.is_dir() and directory.rmdir())
        pinned = gateway.ProviderGateway(
            "openai",
            CREDENTIAL,
            gateway.GatewayLimits(10, 10_000, 1.0, 1.0, 1.0),
            directory / "g.sock",
            upstream=self.provider.base_url,
            model="test-model",
            allow_loopback_http_upstream=True,
        ).start()
        self.addCleanup(pinned.close)
        token = pinned.issue("session")
        self.assertEqual(gateway_call(pinned.socket_path, token, "codex")[0], 200)
        status, body = gateway_call(pinned.socket_path, token, "codex", model="other-model")
        self.assertEqual(status, 400)
        self.assertIn(b"pins the configured model", body)
        connection = _UnixConnection(str(pinned.socket_path))
        connection.request(
            "POST",
            "/v1/responses",
            body=b"\x28\xb5\x2f\xfd",
            headers={"Authorization": f"Bearer {token}", "Content-Encoding": "zstd"},
        )
        self.assertEqual(connection.getresponse().status, 400)
        connection.close()
        self.assertEqual(len(self.provider.requests), 1)

    def test_revoke_aborts_and_charges_an_in_flight_request(self):
        release = threading.Event()
        original = self.provider._server.RequestHandlerClass.do_POST

        def stall(handler):
            release.wait(10)
            return original(handler)

        self.provider._server.RequestHandlerClass.do_POST = stall
        self.addCleanup(release.set)
        instance = self.gateway(provider="anthropic")
        token = instance.issue("session")
        result: dict = {}

        def call():
            try:
                result["status"] = gateway_call(instance.socket_path, token, "claude")[0]
            except Exception as exc:  # the aborted relay may close the client socket
                result["error"] = type(exc).__name__

        caller = threading.Thread(target=call, daemon=True)
        caller.start()
        for _ in range(100):
            if instance.usage()["requests"]:
                break
            time.sleep(0.02)
        summary = instance.revoke(token, drain_seconds=5)
        release.set()
        caller.join(5)
        self.assertEqual(summary["requests"], 1)
        self.assertEqual(summary["output_tokens"], 64, "in-flight request charged at its max")

    def test_request_body_and_credential_validation(self):
        instance = self.gateway(max_request_bytes=64)
        token = instance.issue("session")
        status, _ = gateway_call(instance.socket_path, token, "codex", body={"input": "x" * 200})
        self.assertEqual(status, 400)
        for value in ("", "two words", "line\nbreak", "x" * 5000):
            with self.subTest(value=value[:10]), patch.dict(os.environ, {"TEST_KEY": value}):
                with self.assertRaises(HarnessError):
                    gateway.read_credential("TEST_KEY")
        with patch.dict(os.environ, {"TEST_KEY": CREDENTIAL}):
            self.assertEqual(gateway.read_credential("TEST_KEY"), CREDENTIAL)
        for url in ("http://api.openai.com", "https://u:p@x.com", "https://x.com/a b", "ftp://x"):
            with self.subTest(url=url), self.assertRaises(HarnessError):
                gateway.validate_upstream(url)
        with self.assertRaises(HarnessError):
            gateway.ProviderGateway(
                "openai",
                "bad credential",
                gateway.GatewayLimits(1, 1, 1.0, 1.0, 1.0),
                instance.socket_path,
            )


class NormalizationTests(unittest.TestCase):
    def test_codex_completion_requires_turn_completed_without_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "events.jsonl"
            stdout = codex_events("All done.") + "not json\n"
            path.write_text(stdout)
            result = native.normalize_codex(stdout, path)
            self.assertTrue(result.complete)
            self.assertEqual(result.final_message, "All done.")
            self.assertEqual(result.malformed_lines, 1)
            self.assertEqual(result.usage, {"input_tokens": 5, "output_tokens": 3})
            failed = stdout + json.dumps({"type": "turn.failed", "error": {"message": "x"}})
            path.write_text(failed)
            self.assertFalse(native.normalize_codex(failed, path).complete)
            truncated = "\n".join(codex_events("x").splitlines()[:3])
            path.write_text(truncated)
            self.assertEqual(native.normalize_codex(truncated, path).terminal, "missing")
            edit = {
                "type": "item.completed",
                "item": {
                    "id": "f1",
                    "type": "file_change",
                    "status": "completed",
                    "changes": [{"path": "src/app.py", "kind": "update"}],
                },
            }
            edited = json.dumps(edit) + "\n" + codex_events("Done.")
            path.write_text(edited)
            self.assertIn(
                "edit files: src/app.py (update)", native.normalize_codex(edited, path).trajectory
            )

    def test_claude_success_requires_subtype_and_is_error_false(self):
        result = native.normalize_claude(claude_events("Done."))
        self.assertTrue(result.complete)
        self.assertEqual(result.host_report["mcp_servers"], [])
        self.assertIn("[ASSISTANT] Done.", result.trajectory)
        self.assertFalse(
            native.normalize_claude(claude_events("API Error", is_error=True)).complete
        )
        self.assertFalse(native.normalize_claude(claude_events("x").rsplit("\n", 2)[0]).complete)
        self.assertFalse(native.normalize_claude("garbage\n").complete)


class WorkspaceAndBudgetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))

    def test_changes_are_diffed_and_links_fail_closed(self):
        workspace = self.root / "workspace"
        workspace.mkdir()
        before = {"a.txt": b"one\n", "gone.txt": b"x\n"}
        (workspace / "a.txt").write_text("two\n")
        (workspace / "new.txt").write_text("new\n")
        diff, summary = native.workspace_changes(before, workspace)
        self.assertIn("+two", diff)
        self.assertEqual(summary["added"], ["new.txt"])
        self.assertEqual(summary["removed"], ["gone.txt"])
        (workspace / "link").symlink_to("/etc/passwd")
        self.assertFalse(native.workspace_changes(before, workspace)[1]["captured"])
        with self.assertRaises(HarnessError):
            native.copy_regular_tree(workspace, self.root / "copy")

    def test_session_limit_deadline_and_cancellation(self):
        data = native_data()
        data["native"]["max_sessions"] = 2
        config = RunConfig.parse(data)
        budget = native.RunBudget(config)
        self.assertEqual(budget.reserve(), 1)
        self.assertEqual(budget.reserve(), 2)
        with self.assertRaises(HarnessError) as caught:
            budget.reserve()
        self.assertEqual(caught.exception.code, "budget_exhausted")
        self.assertTrue(budget.cancel.is_set())
        expired = native.RunBudget(config, started=time.monotonic() - 10_000)
        with self.assertRaises(HarnessError):
            expired.reserve()
        cancelled = native.RunBudget(config)
        cancelled.stop("Interrupted", "cancelled")
        with self.assertRaises(HarnessError) as caught:
            cancelled.acquire()
        self.assertEqual(caught.exception.code, "cancelled")


class SandboxContractTests(unittest.TestCase):
    """The native launch keeps the offline isolation and adds only the gateway socket."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.workspace = self.root / "workspace"
        self.workspace.mkdir(mode=0o700)
        (self.workspace / "AGENTS.md").write_text("instructions\n")
        self.socket_dir = Path(tempfile.mkdtemp(prefix="hgw-", dir=os.path.realpath("/tmp")))
        self.socket = self.socket_dir / "g.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(self.socket))
        self.addCleanup(lambda: self.socket_dir.is_dir() and self.socket_dir.rmdir())
        self.addCleanup(lambda: self.socket.exists() and self.socket.unlink())
        self.addCleanup(server.close)

    def launch(self, **overrides):
        captured = {}

        def bounded(argv, **kwargs):
            captured["argv"] = list(argv)
            captured.update(kwargs)
            return CommandResult(0, "{}", "", 0.01)

        arguments = {
            "gateway_socket": self.socket,
            "env": {"HARNESS_GATEWAY_TOKEN": "hgw-" + "a" * 43},
            "max_output": 1024 * 1024,
            "stdin": "Do the task.",
        }
        arguments.update(overrides)
        with (
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(True, "double")),
            patch.object(runner, "_system_executable", side_effect=lambda n: "/usr/bin/" + n),
            patch.object(runner, "trusted_native_executable", side_effect=lambda p: Path(p)),
            patch.object(runner, "_trusted_runtime_directory"),
            patch.object(runner, "_run_bounded", side_effect=bounded),
        ):
            runner.run_native(
                runner.build_codex_argv(
                    "m", executable="/usr/bin/codex", gateway_base_url="http://127.0.0.1:47110/v1"
                ),
                self.workspace,
                runner.native_session_policy(60),
                **arguments,
            )
        return captured

    def test_native_argv_keeps_namespaces_and_mounts_only_the_gateway(self):
        captured = self.launch()
        argv = captured["argv"]
        self.assertIn("--unshare-all", argv)
        self.assertIn("--disable-userns", argv)
        self.assertNotIn("--share-net", argv)
        self.assertEqual(argv[argv.index("--bind") + 2], "/workspace")
        self.assertIn(runner.GATEWAY_SOCKET, argv)
        self.assertNotIn(str(Path.home()), " ".join(argv))
        self.assertNotIn(CREDENTIAL, " ".join(argv))
        self.assertIn("/etc/passwd", argv)
        env = {argv[i + 1]: argv[i + 2] for i, item in enumerate(argv) if item == "--setenv"}
        self.assertEqual(env["PATH"], "/usr/local/bin:/usr/bin:/bin")
        self.assertEqual(env["HOME"], "/home/harness")
        python = argv.index("--", argv.index("--chdir")) + 1
        self.assertEqual(argv[python : python + 4], ["/usr/bin/python3", "-I", "-S", "-c"])
        self.assertEqual(captured["stdin"], "Do the task.")
        self.assertFalse(any("dangerously" in item for item in argv))

    def test_native_launch_refuses_unsafe_inputs_before_execution(self):
        for env in ({"LD_PRELOAD": "/x.so"}, {"PATH": "/tmp"}, {"lower": "x"}, {"A": "x\x00"}):
            with self.subTest(env=env), self.assertRaises(HarnessError):
                self.launch(env=env)
        regular = self.root / "not-a-socket"
        regular.write_text("x")
        with self.assertRaises(HarnessError):
            self.launch(gateway_socket=regular)
        with self.assertRaises(HarnessError):
            self.launch(max_output=10)
        with (
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(False, "denied")),
            patch.object(runner, "trusted_native_executable", side_effect=lambda p: Path(p)),
            patch.object(runner, "_run_bounded") as launched,
        ):
            with self.assertRaises(HarnessError) as caught:
                runner.run_native(
                    ["/usr/bin/codex"],
                    self.workspace,
                    runner.native_session_policy(60),
                    gateway_socket=self.socket,
                    env={},
                    max_output=1024 * 1024,
                )
        self.assertEqual(caught.exception.code, "sandbox_unavailable")
        launched.assert_not_called()

    def test_user_writable_or_home_installed_executables_are_refused(self):
        local = self.root / "codex"
        local.write_text("#!/bin/sh\n")
        local.chmod(0o755)
        for candidate in (str(local), "relative/codex", "/usr/bin/../../tmp/codex"):
            with self.subTest(candidate=candidate), self.assertRaises(HarnessError):
                runner.trusted_native_executable(candidate)

    @unittest.skipUnless(os.name == "posix", "POSIX process groups")
    def test_cancellation_event_terminates_the_process_group(self):
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        result = runner._run_bounded(
            [sys.executable, "-I", "-c", "import time; time.sleep(30)"],
            timeout=20,
            max_output=4096,
            cancel=cancel,
        )
        self.assertTrue(result.cancelled)
        self.assertFalse(result.ok)
        self.assertLess(time.monotonic() - started, 5)

    def test_forwarder_bridges_loopback_to_the_gateway_socket(self):
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        path = self.socket_dir / "echo.sock"
        listener.bind(str(path))
        listener.listen(1)
        self.addCleanup(lambda: path.exists() and path.unlink())
        self.addCleanup(listener.close)

        def echo():
            connection, _ = listener.accept()
            data = connection.recv(1024)
            connection.sendall(b"echo:" + data)
            connection.close()

        threading.Thread(target=echo, daemon=True).start()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        client = (
            "import socket,sys,time\n"
            "for _ in range(100):\n"
            "    try:\n"
            f"        s=socket.create_connection(('127.0.0.1',{port}),timeout=2); break\n"
            "    except OSError: time.sleep(0.05)\n"
            "s.sendall(b'ping'); s.shutdown(socket.SHUT_WR)\n"
            "print(s.recv(1024).decode()); sys.exit(7)\n"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-c",
                runner.FORWARDER_SOURCE,
                str(port),
                str(path),
                "--",
                sys.executable,
                "-I",
                "-c",
                client,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.stdout.strip(), "echo:ping")


class NativeRefineTests(unittest.TestCase):
    """The product CLI path end to end, with the native host and sandbox replaced."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.provider = FakeProvider()
        self.provider.__enter__()
        self.addCleanup(self.provider.__exit__, None, None, None)
        self.state = self.root / "state"

    def make_project(self, host="codex"):
        project = self.root / f"project-{host}"
        project.mkdir()
        (project / "README.md").write_text("Write fixed.txt when finished.\n")
        instruction = "AGENTS.md" if host == "codex" else "CLAUDE.md"
        (project / instruction).write_text("Original instructions\n")
        (project / "unrelated.txt").write_text("local work\n")
        data = native_template(host, "test-model", f"/usr/bin/{host}")
        data["input_paths"] = ["README.md"]
        data["protected_paths"] = []
        data["editable_paths"] = [instruction]
        data["validation_commands"] = [["python3", "check.py"]]
        data["budget"]["max_estimated_cost_usd"] = 1.0
        data["budget"]["max_model_calls"] = 40
        data["budget"]["max_concurrency"] = 2
        data["native"]["max_sessions"] = 20
        data["native"]["input_usd_per_million_tokens"] = 1.0
        data["native"]["output_usd_per_million_tokens"] = 4.0
        config = self.root / f"config-{host}.json"
        config.write_text(json.dumps(data))
        task = self.root / "task.md"
        task.write_text("Complete the README instruction.\n")
        return project, config, task, instruction

    @staticmethod
    def snapshot(project):
        return {p.name: p.read_bytes() for p in project.iterdir() if p.is_file()}

    def refine(self, project, config, task, *extra, host="codex", fake=None, credential=True):
        fake = fake or FakeNativeHost()
        real_gateway = gateway.ProviderGateway

        def factory(*args, **kwargs):
            kwargs["upstream"] = self.provider.base_url
            kwargs["allow_loopback_http_upstream"] = True
            return real_gateway(*args, **kwargs)

        variable = "OPENAI_API_KEY" if host == "codex" else "ANTHROPIC_API_KEY"
        output = io.StringIO()
        with (
            patch.dict(os.environ, {variable: CREDENTIAL}),
            patch.object(runner, "probe_sandbox", return_value=SandboxStatus(True, "double")),
            patch.object(
                runner, "probe_native_host", return_value={**HOST, "executable": f"/usr/bin/{host}"}
            ),
            patch.object(runner, "run_native", side_effect=fake),
            patch.object(runner, "run_isolated", side_effect=fake_check),
            patch.object(gateway, "ProviderGateway", side_effect=factory),
            contextlib.redirect_stdout(output),
        ):
            if not credential:
                del os.environ[variable]
            status = cli.main(
                [
                    "refine",
                    "--project",
                    str(project),
                    "--task-file",
                    str(task),
                    "--config",
                    str(config),
                    "--state-dir",
                    str(self.state),
                    "--json",
                    *extra,
                ]
            )
        return status, json.loads(output.getvalue()), fake

    def test_codex_parallel_refine_validates_independently_and_adopts_on_approval(self):
        project, config, task, instruction = self.make_project("codex")
        before = self.snapshot(project)
        status, result, fake = self.refine(project, config, task, "--allow-model-calls")
        self.assertEqual(status, 0, result)
        self.assertEqual(result["comparison"], "improved")
        self.assertTrue(result["eligible"])
        self.assertTrue(result["selection"]["trivial"])
        self.assertIn("not evidence of improvement", result["selection"]["note"])
        self.assertEqual(self.snapshot(project), before, "live project changed before adoption")
        self.assertEqual(result["usage"]["native_sessions"], 11)
        self.assertEqual(result["usage"]["requests"], 11)
        self.assertEqual(len(self.provider.requests), 11)
        self.assertEqual(
            {r["headers"]["authorization"] for r in self.provider.requests},
            {"Bearer " + CREDENTIAL},
        )
        self.assertGreater(result["usage"]["estimated_cost_usd"], 0)
        self.assertEqual(len([s for s in fake.sessions if s["proposer"]]), 3)
        store = StateStore(self.state)
        candidate = store.load_candidate(result["run_id"], "candidate")
        self.assertEqual(candidate["evidence"]["provenance"]["kind"], "native_rollouts")
        self.assertTrue(candidate["evidence"]["candidate_run_complete"])
        self.assertNotIn(CREDENTIAL, json.dumps(candidate))
        manifest = store.load_run(result["run_id"])
        self.assertEqual(manifest["identity"]["model_execution"], "native-gateway-v1")
        for path in candidate["evidence"]["artifacts"]:
            content = store._read_bytes(store.run_path(result["run_id"]) / path)
            self.assertNotIn(CREDENTIAL.encode(), content, path)
        review = promotion.preview(store, result["run_id"], "candidate")
        self.assertTrue(review["eligible"])
        self.assertIn("+Improved instructions", review["diff"])
        receipt = promotion.adopt(store, result["run_id"], "candidate", review["digest"])
        self.assertEqual((project / instruction).read_text(), "Improved instructions\n")
        self.assertEqual((project / "unrelated.txt").read_text(), "local work\n")
        restore = promotion.preview_rollback(store, receipt["adoption_id"])
        promotion.rollback(store, receipt["adoption_id"], expected_digest=restore["digest"])
        self.assertEqual(self.snapshot(project), before)

    def test_claude_sequential_refine_uses_distinct_rollout_and_proposer_profiles(self):
        project, config, task, _ = self.make_project("claude")
        status, result, fake = self.refine(
            project, config, task, "--allow-model-calls", "--mode", "sequential", host="claude"
        )
        self.assertEqual(status, 0, result)
        self.assertTrue(result["eligible"])
        profiles = {
            s["proposer"]: "Skill" in s["argv"][s["argv"].index("--tools") + 1].split(",")
            for s in fake.sessions
        }
        self.assertEqual(profiles, {True: False, False: True})
        self.assertFalse(any("--setting-sources" in s["argv"] for s in fake.sessions))
        self.assertEqual({r["headers"]["x-api-key"] for r in self.provider.requests}, {CREDENTIAL})

    def test_unchanged_selection_reports_no_demonstrated_improvement(self):
        project, config, task, _ = self.make_project("codex")
        status, result, _ = self.refine(
            project, config, task, "--allow-model-calls", fake=FakeNativeHost(improve=False)
        )
        self.assertEqual(status, 6)
        self.assertEqual(result["comparison"], "unchanged")
        self.assertEqual(result["message"], "No demonstrated improvement")
        self.assertIsNone(result["candidate_id"])
        self.assertEqual(result["usage"]["native_sessions"], 7)

    def test_variable_candidate_outcomes_are_indeterminate(self):
        project, config, task, _ = self.make_project("codex")
        status, result, _ = self.refine(
            project, config, task, "--allow-model-calls", fake=FakeNativeHost(flaky=True)
        )
        self.assertEqual(status, 6)
        self.assertEqual(result["comparison"], "indeterminate")
        self.assertFalse(result["eligible"])

    def test_protected_inputs_are_restored_before_checks(self):
        project, config, task, _ = self.make_project("codex")
        data = json.loads(config.read_text())
        (project / "docs").mkdir()
        (project / "docs" / "guide.md").write_text("Guide\n")
        data["input_paths"] = ["README.md", "docs/guide.md"]
        data["protected_paths"] = ["README.md", "docs/guide.md"]
        config.write_text(json.dumps(data))
        status, result, _ = self.refine(
            project, config, task, "--allow-model-calls", fake=FakeNativeHost(tamper=True)
        )
        self.assertEqual(status, 6, result)
        self.assertFalse(result["eligible"])
        candidate = StateStore(self.state).load_candidate(result["run_id"], "candidate")
        restored = candidate["evidence"]["provenance"]["protected_inputs_restored"]
        expected = ["removed:docs/conftest.py", "README.md"]
        self.assertEqual(restored, {"candidate1": expected, "candidate2": expected})

    def test_tampered_tests_would_pass_without_protection(self):
        project, config, task, _ = self.make_project("codex")
        status, result, _ = self.refine(
            project, config, task, "--allow-model-calls", fake=FakeNativeHost(tamper=True)
        )
        self.assertEqual(status, 0, "control: unprotected inputs can be gamed")
        self.assertTrue(result["eligible"])

    def test_claude_sessions_that_ignore_the_tool_profile_are_incomplete(self):
        project, config, task, _ = self.make_project("claude")
        status, result, _ = self.refine(
            project,
            config,
            task,
            "--allow-model-calls",
            host="claude",
            fake=FakeNativeHost(claude_tools=("Read", "Bash")),
        )
        self.assertNotEqual(status, 0)
        self.assertFalse(
            result.get(
                "eligible",
                result.get("error", {}).get("details", {}).get("result", {}).get("eligible", False),
            )
        )

    def test_request_budget_exhaustion_stops_the_run_without_overspending(self):
        project, config, task, _ = self.make_project("codex")
        data = json.loads(config.read_text())
        data["budget"]["max_model_calls"] = 11
        config.write_text(json.dumps(data))
        status, result, _ = self.refine(
            project,
            config,
            task,
            "--allow-model-calls",
            fake=FakeNativeHost(requests_per_session=2),
        )
        self.assertEqual(status, 4, result)
        self.assertEqual(result["error"]["code"], "budget_exhausted")
        self.assertLessEqual(len(self.provider.requests), 11)
        details = result["error"]["details"]["result"]
        self.assertFalse(details["eligible"])
        self.assertEqual(details["usage"]["requests"], len(self.provider.requests))

    def test_rejected_provider_credential_fails_closed(self):
        project, config, task, _ = self.make_project("codex")
        self.provider.status = 401
        status, result, _ = self.refine(project, config, task, "--allow-model-calls")
        self.assertEqual(status, 9, result)
        self.assertEqual(result["error"]["code"], "execution_failed")
        self.assertEqual(len(self.provider.requests), 1)
        self.assertFalse(result["error"]["details"]["result"]["eligible"])

    def test_interrupt_terminates_the_run_as_cancelled(self):
        project, config, task, _ = self.make_project("codex")

        def interrupt(count):
            if count == 1:
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.2)

        status, result, fake = self.refine(
            project, config, task, "--allow-model-calls", fake=FakeNativeHost(on_session=interrupt)
        )
        self.assertEqual(status, 130, result)
        self.assertEqual(result["error"]["code"], "cancelled")
        self.assertLess(len(fake.sessions), 4)

    def test_preconditions_fail_before_any_session_or_state(self):
        project, config, task, _ = self.make_project("codex")
        fake = FakeNativeHost()
        status, result, _ = self.refine(project, config, task, fake=fake)
        self.assertEqual((status, result["error"]["code"]), (2, "invalid_request"))
        status, result, _ = self.refine(
            project, config, task, "--allow-model-calls", fake=fake, credential=False
        )
        self.assertEqual((status, result["error"]["code"]), (3, "unsupported_environment"))
        data = json.loads(config.read_text())
        data["native"]["input_usd_per_million_tokens"] = 0
        data["native"]["max_sessions"] = 3
        config.write_text(json.dumps(data))
        status, result, _ = self.refine(project, config, task, "--allow-model-calls", fake=fake)
        self.assertEqual(result["error"]["code"], "invalid_request")
        self.assertEqual(len(result["error"]["details"]["problems"]), 2)
        offline = self.root / "offline.json"
        plain = template()
        plain["input_paths"] = ["README.md"]
        offline.write_text(json.dumps(plain))
        status, result, _ = self.refine(project, offline, task, "--allow-model-calls", fake=fake)
        self.assertEqual(result["error"]["code"], "unsupported_environment")
        self.assertEqual(fake.sessions, [])
        self.assertEqual(self.provider.requests, [])
        self.assertFalse(self.state.exists())

    def test_dry_run_reports_native_readiness_without_execution(self):
        project, config, task, _ = self.make_project("codex")
        output = io.StringIO()
        with (
            patch.object(runner, "run_native") as launched,
            patch.object(runner, "_run_bounded") as bounded,
            contextlib.redirect_stdout(output),
        ):
            status = cli.main(
                [
                    "refine",
                    "--project",
                    str(project),
                    "--task-file",
                    str(task),
                    "--config",
                    str(config),
                    "--dry-run",
                    "--json",
                ]
            )
        result = json.loads(output.getvalue())
        self.assertEqual(status, 0)
        self.assertEqual(result["model_calls"], 0)
        self.assertTrue(result["native_readiness"]["configured"])
        self.assertIn("enforced_limits", result["forecast"])
        launched.assert_not_called()
        bounded.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class SignInHintTests(unittest.TestCase):
    def test_sign_in_hints_name_the_command_the_user_types(self):
        # Inside the container harness-docker starts (HARNESS_DOCKER=1), a sign-in on the
        # host would never reach the auth volume, so the hint names the wrapper.
        with tempfile.TemporaryDirectory() as temporary:
            base = {"HARNESS_AUTH_DIR": temporary, "CODEX_HOME": temporary}
            for docker, claude_hint, codex_hint in (
                (False, "`harness login claude`", "`codex login` (or `harness login codex`)"),
                (True, "`harness-docker login claude`", "`harness-docker login codex` first"),
            ):
                environ = {**base, **({"HARNESS_DOCKER": "1"} if docker else {})}
                self.assertEqual(gateway.launcher(environ), "harness-docker" if docker else "harness")
                with self.assertRaises(HarnessError) as claude:
                    gateway.read_subscription_credential("claude", environ=environ)
                self.assertIn(claude_hint, str(claude.exception))
                with self.assertRaises(HarnessError) as codex:
                    gateway.read_subscription_credential("codex", environ=environ)
                self.assertIn(codex_hint, str(codex.exception))
                if docker:
                    self.assertNotIn("`codex login`", str(codex.exception))


class SubscriptionGatewayTests(unittest.TestCase):
    """Subscription profiles: Claude's Bearer token, Codex translated to the ChatGPT backend."""

    def test_profiles_and_session_environment_by_mode(self):
        self.assertEqual(gateway.provider_for("claude", "subscription"), "anthropic_oauth")
        self.assertEqual(gateway.provider_for("codex", "subscription"), "openai_chatgpt")
        self.assertEqual(gateway.provider_for("codex"), "openai")
        with self.assertRaises(HarnessError):
            gateway.provider_for("codex", "oauth")
        claude = native.host_environment("claude", "hgw-token", 47110, auth_mode="subscription")
        self.assertEqual(claude["CLAUDE_CODE_OAUTH_TOKEN"], "hgw-token")
        self.assertNotIn("ANTHROPIC_API_KEY", claude)
        self.assertEqual(
            native.host_environment("codex", "hgw-token", auth_mode="subscription")["HARNESS_GATEWAY_TOKEN"],
            "hgw-token",
        )
        self.assertEqual(gateway.PROVIDERS["openai_chatgpt"]["upstream"], "https://chatgpt.com/backend-api/codex")
        self.assertEqual(gateway.upstream_host("openai_chatgpt", None), "chatgpt.com")

    def test_chatgpt_profile_translates_path_credential_account_and_store(self):
        from support.fake_provider import FakeProvider

        with tempfile.TemporaryDirectory(prefix="hgw-", dir="/tmp") as socket_dir, FakeProvider() as upstream:
            os.chmod(socket_dir, 0o700)
            limits = gateway.GatewayLimits(5, 100_000, 0.0, 0.0, 0.0)
            with self.assertRaises(HarnessError):
                gateway.ProviderGateway("openai_chatgpt", "tok", limits, Path(socket_dir) / "x.sock", upstream=upstream.base_url, allow_loopback_http_upstream=True)
            with self.assertRaises(HarnessError):
                gateway.ProviderGateway("openai", "tok", limits, Path(socket_dir) / "y.sock", upstream=upstream.base_url, allow_loopback_http_upstream=True, account_id="acct")
            with gateway.ProviderGateway(
                "openai_chatgpt",
                "chatgpt-access-token-placeholder",
                limits,
                Path(socket_dir) / "g.sock",
                upstream=upstream.base_url + "/backend-api/codex",
                allow_loopback_http_upstream=True,
                account_id="acct_test",
            ) as relay:
                token = relay.issue("s")
                status, body = _gateway_request(relay.socket_path, "POST", "/v1/responses", token, {"model": "m", "store": True, "input": []}, bearer=True)
                relay.revoke(token)
                usage = relay.usage()
            self.assertEqual(status, 200, body[:200])
            self.assertEqual([r["path"] for r in upstream.requests], ["/backend-api/codex/responses"])
            sent = upstream.requests[0]
            self.assertEqual(sent["headers"]["authorization"], "Bearer chatgpt-access-token-placeholder")
            self.assertEqual(sent["headers"]["chatgpt-account-id"], "acct_test")
            self.assertIs(sent["body"]["store"], False)
            self.assertEqual(usage["requests"], 1)

    def test_zero_cost_cap_means_unmetered_dollars_but_hard_caps_remain(self):
        from support.fake_provider import FakeProvider

        with tempfile.TemporaryDirectory(prefix="hgw-", dir="/tmp") as socket_dir, FakeProvider() as upstream:
            os.chmod(socket_dir, 0o700)
            limits = gateway.GatewayLimits(1, 100_000, 0.0, 0.0, 0.0)
            with gateway.ProviderGateway(
                "anthropic_oauth", "sk-ant-oat01-placeholder", limits, Path(socket_dir) / "g.sock",
                upstream=upstream.base_url, allow_loopback_http_upstream=True,
            ) as relay:
                token = relay.issue("s")
                first, _ = _gateway_request(relay.socket_path, "POST", "/v1/messages", token, {"model": "m", "stream": True}, bearer=True)
                second, _ = _gateway_request(relay.socket_path, "POST", "/v1/messages", token, {"model": "m", "stream": True}, bearer=True)
                relay.revoke(token)
            self.assertEqual(first, 200)
            self.assertEqual(second, 400)  # the request cap, not a dollar figure, stops the second
            self.assertEqual(upstream.requests[0]["headers"]["authorization"], "Bearer sk-ant-oat01-placeholder")
            self.assertNotIn("x-api-key", upstream.requests[0]["headers"])


def _gateway_request(socket_path, method, path, token, payload, *, bearer):
    """One raw HTTP request over the gateway's Unix socket; returns (status, body)."""
    import http.client
    import socket as socket_module

    class _Connection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM)
            self.sock.connect(str(socket_path))

    connection = _Connection("localhost")
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    headers["Authorization" if bearer else "x-api-key"] = ("Bearer " + token) if bearer else token
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, data
