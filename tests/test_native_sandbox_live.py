"""Live Linux acceptance of the native launch: real Bubblewrap, real forwarder and gateway.

Runs only with HARNESS_LIVE_SANDBOX=1, a passing sandbox probe, and a root-owned
stand-in CLI named by HARNESS_FAKE_NATIVE_CLI (tests/support/fake_native_cli.py
installed in a root-owned directory such as /usr/lib/harness-ci, whose ancestors are
root-owned without group/world write). It never contacts a real provider: the gateway's
upstream is a loopback fake. A skip here is not acceptance.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import gateway, native, runner
from harness.project.errors import HarnessError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from support import host_fidelity  # noqa: E402
from support.fake_provider import FakeProvider  # noqa: E402

ENABLED = os.environ.get("HARNESS_LIVE_SANDBOX") == "1"
CLI = os.environ.get("HARNESS_FAKE_NATIVE_CLI", "")
CREDENTIAL = "sk-live-sandbox-test-credential-0000"


@unittest.skipUnless(ENABLED and CLI, "set HARNESS_LIVE_SANDBOX=1 and HARNESS_FAKE_NATIVE_CLI")
class LiveNativeSandboxTests(unittest.TestCase):
    def setUp(self):
        status = runner.probe_sandbox()
        if not status.available:
            self.fail(f"Live sandbox acceptance requested but unavailable: {status.reason}")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(os.path.realpath(temporary.name)) / "workspace"
        self.workspace.mkdir(mode=0o700)
        (self.workspace / "README.md").write_text("approved input\n")
        self.provider = FakeProvider()
        self.provider.__enter__()
        self.addCleanup(self.provider.__exit__, None, None, None)

    def test_only_the_gateway_is_reachable_and_no_secret_or_home_is_visible(self):
        with tempfile.TemporaryDirectory(prefix="hgw-", dir="/tmp") as socket_dir:
            os.chmod(socket_dir, 0o700)
            limits = gateway.GatewayLimits(5, 10_000, 1.0, 1.0, 1.0)
            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": CREDENTIAL}),
                gateway.ProviderGateway(
                    "openai",
                    CREDENTIAL,
                    limits,
                    Path(socket_dir) / "g.sock",
                    upstream=self.provider.base_url,
                    model="fake",
                    allow_loopback_http_upstream=True,
                ) as relay,
            ):
                token = relay.issue("live")
                environment = {
                    **native.host_environment("codex", token),
                    "HARNESS_FAKE_MODEL": "fake",
                    "HARNESS_HOST_HOME": str(Path.home()),
                }
                result = runner.run_native(
                    [CLI, "exec", "--json", "-"],
                    self.workspace,
                    runner.native_session_policy(60),
                    gateway_socket=relay.socket_path,
                    env=environment,
                    max_output=1024 * 1024,
                    stdin="go",
                )
                relay.revoke(token)
                usage = relay.usage()
        self.assertTrue(result.ok, result.stderr)
        events = self.workspace.parent / "events.jsonl"
        events.write_text(result.stdout)
        normalized = native.normalize_codex(result.stdout, events)
        self.assertTrue(normalized.complete)
        report = json.loads(normalized.final_message)
        self.assertEqual(report["gateway_status"], 200)
        self.assertFalse(report["external_network"], "a non-gateway network route exists")
        self.assertFalse(report["credential_visible"], "the credential reached the sandbox")
        self.assertEqual(report["home"], "/home/harness")
        self.assertFalse(report["host_home_visible"], "the host home is mounted")
        self.assertEqual(report["cwd"], "/workspace")
        self.assertTrue(report["workspace_writable"])
        self.assertTrue((self.workspace / "written-by-sandbox.txt").is_file())
        self.assertEqual(usage["requests"], 1)
        self.assertEqual(
            {r["headers"]["authorization"] for r in self.provider.requests},
            {"Bearer " + CREDENTIAL},
        )


@unittest.skipUnless(ENABLED, "set HARNESS_LIVE_SANDBOX=1")
class RealHostCliSandboxTests(unittest.TestCase):
    """The real Claude Code and Codex CLI inside Bubblewrap, through the forwarder and
    gateway, against the loopback fake provider (zero cost). Each host skips where its
    CLI is absent or not a trusted system install; the workspace image has both."""

    def probe(self, host: str, auth_mode: str = "api_key") -> None:
        status = runner.probe_sandbox()
        if not status.available:
            self.fail(f"Live sandbox acceptance requested but unavailable: {status.reason}")
        found = shutil.which(host)
        if found is None:
            self.skipTest(f"{host} is not installed")
        try:
            executable = runner.trusted_native_executable(found)
        except HarnessError as exc:
            self.skipTest(f"{host} is not a trusted system install: {exc}")
        report = host_fidelity.sandbox_probe(host, str(executable), auth_mode=auth_mode)
        self.assertTrue(report["account_id_forwarded"], report)
        for name in (
            "ok",
            "complete",
            "final_message_matches",
            "root_instruction_sent",
            "skill_description_sent",
            "upstream_received_real_credential",
        ):
            with self.subTest(check=name):
                self.assertTrue(report[name], report)
        self.assertFalse(report["cli_environment_had_credential"], report)
        self.assertEqual(report["gateway_requests"], report["upstream_requests"], report)
        self.assertGreaterEqual(report["gateway_requests"], 1, report)
        if host == "claude":
            self.assertTrue(report["tool_profile_honoured"], report)

    def test_claude_code_runs_inside_bubblewrap_through_the_gateway(self):
        self.probe("claude")

    def test_codex_cli_runs_inside_bubblewrap_through_the_gateway(self):
        self.probe("codex")

    def test_claude_code_subscription_sign_in_inside_bubblewrap(self):
        self.probe("claude", auth_mode="subscription")

    def test_codex_cli_chatgpt_sign_in_inside_bubblewrap(self):
        self.probe("codex", auth_mode="subscription")

    def test_codex_inner_sandbox_cannot_nest_and_fails_closed(self):
        """Codex's own command sandbox needs a nested user namespace, which the session
        profile forbids (--disable-userns). It must fail closed: no command may run
        unconfined. A Codex release that changes this needs re-verification here."""
        status = runner.probe_sandbox()
        if not status.available:
            self.fail(f"Live sandbox acceptance requested but unavailable: {status.reason}")
        found = shutil.which("codex")
        if found is None:
            self.skipTest("codex is not installed")
        try:
            executable = runner.trusted_native_executable(found)
        except HarnessError as exc:
            self.skipTest(f"codex is not a trusted system install: {exc}")
        report = host_fidelity.codex_inner_sandbox_probe(str(executable))
        self.assertFalse(report["ran_unconfined"], report)
        self.assertFalse(report["ok"], report)
        self.assertFalse(report["command_ran"], report)


if __name__ == "__main__":
    unittest.main()
