"""Real CLI/state integration with explicit fake check results, never fake host proof."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import cli
from harness.project.errors import HarnessError
from harness.project.redaction import credential_shapes
from harness.project.run_config import native_template, template
from harness.project.runner import CommandResult, SandboxStatus


class ProjectCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "repo"
        self.project.mkdir()
        (self.project / "README.md").write_text("Project source\n")
        (self.project / "AGENTS.md").write_text("Original instructions\n")
        self.task = self.root / "task.md"
        self.task.write_text("Improve the approved instructions.")
        self.config = self.root / "config.json"
        data = template()
        data["input_paths"] = ["README.md"]
        data["validation_commands"] = [["python3", "-c", "print('approved check')"]]
        self.config.write_text(json.dumps(data))
        self.candidate = self.root / "candidate"
        self.candidate.mkdir()
        (self.candidate / "AGENTS.md").write_text("Improved instructions\n")
        self.state = self.root / "state"
        self.scope = [
            "--project",
            str(self.project),
            "--task-file",
            str(self.task),
            "--config",
            str(self.config),
        ]

    def invoke(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = cli.main([*arguments, "--json"])
        self.assertFalse(errors.getvalue())
        return status, json.loads(output.getvalue())

    def test_version_and_json_argument_errors(self):
        self.assertEqual(
            self.invoke("--version"),
            (0, {"command": "version", "name": "Harness", "version": "1.0.0"}),
        )
        status, result = self.invoke("adopt", "invalid", "--candidate", "candidate", "--yes")
        self.assertEqual(status, 2)
        self.assertEqual(result["error"]["code"], "invalid_request")

    def test_dry_run_makes_no_execution_or_state_writes(self):
        before = {
            p.relative_to(self.project): p.read_bytes()
            for p in self.project.rglob("*")
            if p.is_file()
        }
        with patch("harness.project.cli.runner.run_isolated") as execute:
            status, result = self.invoke(
                "refine", *self.scope, "--state-dir", str(self.state), "--dry-run"
            )
        self.assertEqual(status, 0)
        self.assertEqual(result["forecast"]["minimum_model_sessions"], 7)
        self.assertEqual(result["identity"]["runtime_version"], "1.0.0")
        execute.assert_not_called()
        self.assertFalse(self.state.exists())
        self.assertEqual(
            before,
            {
                p.relative_to(self.project): p.read_bytes()
                for p in self.project.rglob("*")
                if p.is_file()
            },
        )

    def test_dry_run_accepts_a_symlinked_temporary_directory(self):
        # macOS's default TMPDIR (/var/folders/...) is reached through /var -> /private/var.
        real = self.root / "real-tmp"
        real.mkdir()
        linked = self.root / "linked-tmp"
        linked.symlink_to(real, target_is_directory=True)
        with patch("harness.project.cli.tempfile.gettempdir", return_value=str(linked)):
            status, result = self.invoke(
                "refine", *self.scope, "--state-dir", str(self.state), "--dry-run"
            )
        self.assertEqual(status, 0, result)
        self.assertEqual(result["project_writes"], 0)
        self.assertEqual(list(real.iterdir()), [])

    def test_native_refine_does_not_fall_back_to_research_executor(self):
        with patch("harness.core.proposer.Proposer.call") as model:
            status, result = self.invoke("refine", *self.scope)
        self.assertNotEqual(status, 0)
        self.assertIn(result["error"]["code"], {"unsupported_environment", "sandbox_unavailable"})
        model.assert_not_called()

    def test_init_prints_only_and_never_overwrites_output(self):
        output = self.root / "selected.json"
        status, result = self.invoke("init", "--project", str(self.project))
        self.assertEqual(status, 0)
        self.assertNotIn("written", result)
        self.assertEqual(
            self.invoke("init", "--project", str(self.project), "--output", str(output))[0], 0
        )
        content = output.read_bytes()
        self.assertEqual(
            self.invoke("init", "--project", str(self.project), "--output", str(output))[0], 11
        )
        self.assertEqual(output.read_bytes(), content)

    def test_dry_run_reports_check_readiness_and_limits(self):
        status, result = self.invoke("refine", *self.scope, "--dry-run")
        self.assertEqual(status, 0)
        checks = result["check_readiness"]
        self.assertTrue(checks["runnable"])
        self.assertEqual(checks["problems"], [])
        self.assertEqual(checks["limits"]["max_output_bytes"], 262144)
        self.assertEqual(checks["limits"]["network"], "none")
        self.assertIn("/usr/bin", checks["limits"]["mounted_system_directories"])
        self.assertNotIn("sizing", result["forecast"])

    def test_unrunnable_check_is_refused_before_state_or_execution(self):
        data = json.loads(self.config.read_text())
        data["validation_commands"] = [["no-such-acceptance-tool-xyz", "--check"]]
        self.config.write_text(json.dumps(data))
        status, result = self.invoke("refine", *self.scope, "--dry-run")
        self.assertEqual(status, 0)
        self.assertFalse(result["check_readiness"]["runnable"])
        self.assertIn("/usr/bin:/bin", result["check_readiness"]["problems"][0])
        with (
            patch(
                "harness.project.cli.runner.probe_sandbox",
                return_value=SandboxStatus(True, "TEST DOUBLE: no real sandbox"),
            ),
            patch("harness.project.project_adapter.runner.run_isolated") as execute,
        ):
            status, result = self.invoke(
                "evaluate",
                *self.scope,
                "--candidate-dir",
                str(self.candidate),
                "--state-dir",
                str(self.state),
            )
        self.assertEqual(status, 2)
        self.assertEqual(result["error"]["code"], "invalid_request")
        self.assertEqual(result["error"]["details"]["model_calls"], 0)
        self.assertFalse(result["error"]["details"]["check_readiness"]["runnable"])
        self.assertFalse(self.state.exists())
        execute.assert_not_called()

    def test_task_with_a_credential_shaped_value_is_refused(self):
        self.task.write_text("Rotate the secret: policy and fix the password reset flow.")
        self.assertEqual(self.invoke("refine", *self.scope, "--dry-run")[0], 0)
        self.assertEqual(credential_shapes("api_key: see the vault; secret: rotate it"), [])
        for text in (
            "Use OPENAI_API_KEY=sk-" + "a" * 32 + " for the run",
            "Authorization: Bearer " + "b" * 40,
            "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
            "password: " + "c" * 24,
            "AKIA" + "D" * 16 + " is the key",
        ):
            with self.subTest(text=text[:24]):
                self.task.write_text(text)
                status, result = self.invoke("refine", *self.scope, "--dry-run")
                self.assertEqual(status, 2)
                self.assertEqual(result["error"]["code"], "invalid_request")
                self.assertTrue(result["error"]["details"]["credential_shapes"])
                for secret in ("a" * 32, "b" * 40, "c" * 24, "D" * 16):
                    self.assertNotIn(secret, json.dumps(result))
        self.assertFalse(self.state.exists())

    def test_native_dry_run_reports_sizing_advice(self):
        data = native_template("claude", "test-model", "/usr/bin/claude")
        data["input_paths"] = ["README.md"]
        data["protected_paths"] = []
        data["validation_commands"] = [["python3", "-c", "print('approved check')"]]
        data["budget"]["max_estimated_cost_usd"] = 1.0
        data["native"]["input_usd_per_million_tokens"] = 1.0
        data["native"]["output_usd_per_million_tokens"] = 5.0
        self.config.write_text(json.dumps(data))
        (self.project / "CLAUDE.md").write_text("Original instructions\n")
        status, result = self.invoke("refine", *self.scope, "--dry-run")
        self.assertEqual(status, 0, result)
        sizing = result["forecast"]["sizing"]
        self.assertFalse(sizing["sessions_cover_retries"])
        self.assertEqual(sizing["wall_seconds_if_minimum_sessions_run_to_timeout"], 11 * 900)
        self.assertFalse(sizing["wall_budget_covers_minimum_sessions"])
        self.assertEqual(sizing["requests_per_session_at_cap"], 400 // 11)
        advice = result["native_readiness"]["advice"]
        self.assertTrue(any("native.max_sessions" in line for line in advice), advice)
        self.assertTrue(any("budget.max_wall_seconds" in line for line in advice), advice)
        self.assertTrue(any("native.max_turns" in line for line in advice), advice)
        self.assertTrue(
            any("protected_paths" in line for line in result["check_readiness"]["advice"])
        )
        data["native"]["max_sessions"] = 20
        data["budget"]["max_wall_seconds"] = 9900
        data["budget"]["max_model_calls"] = 440
        data["protected_paths"] = ["README.md"]
        self.config.write_text(json.dumps(data))
        status, result = self.invoke("refine", *self.scope, "--dry-run")
        self.assertEqual(status, 0, result)
        self.assertTrue(result["forecast"]["sizing"]["sessions_cover_retries"])
        self.assertEqual(result["native_readiness"]["advice"], [])
        self.assertEqual(result["check_readiness"]["advice"], [])

    def test_doctor_with_config_reports_check_readiness(self):
        status, result = self.invoke("doctor", "--config", str(self.config))
        self.assertIn(status, (3, 5))
        self.assertEqual(result["check_readiness"]["problems"], [])
        self.assertFalse(result["native_readiness"]["configured"])

    def test_sandbox_failure_precedes_state_and_execution(self):
        with (
            patch(
                "harness.project.cli.runner.probe_sandbox",
                return_value=SandboxStatus(False, "Fixture: unavailable"),
            ),
            patch("harness.project.cli.runner.run_isolated") as execute,
        ):
            status, result = self.invoke(
                "evaluate",
                *self.scope,
                "--candidate-dir",
                str(self.candidate),
                "--state-dir",
                str(self.state),
            )
        self.assertEqual(status, 5)
        self.assertEqual(result["error"]["code"], "sandbox_unavailable")
        self.assertFalse(self.state.exists())
        execute.assert_not_called()

    def _evaluate(self, changed=True):
        calls = []

        def check(argv, workspace, policy, **kwargs):
            content = (workspace / "AGENTS.md").read_text()
            calls.append(content)
            self.assertFalse((workspace / "config.json").exists())
            self.assertFalse((workspace / "task.md").exists())
            return CommandResult(
                0 if (changed and "Improved" in content) else 1, "check outcome", "", 0.01
            )

        with (
            patch(
                "harness.project.cli.runner.probe_sandbox",
                return_value=SandboxStatus(True, "TEST DOUBLE: no real sandbox"),
            ),
            patch("harness.project.project_adapter.runner.run_isolated", side_effect=check),
        ):
            status, result = self.invoke(
                "evaluate",
                *self.scope,
                "--candidate-dir",
                str(self.candidate),
                "--state-dir",
                str(self.state),
            )
        self.assertEqual(len(calls), 4)
        return status, result

    def test_evaluate_inspect_diff_adopt_rollback_preserves_unrelated_work(self):
        status, result = self._evaluate()
        self.assertEqual(status, 0)
        self.assertTrue(result["eligible"])
        self.assertFalse(result["native_host_verified"])
        self.assertEqual((self.project / "AGENTS.md").read_text(), "Original instructions\n")
        run_id = result["run_id"]
        status, inspected = self.invoke("inspect", run_id, "--state-dir", str(self.state))
        self.assertEqual(status, 0)
        self.assertIn("candidate", inspected["candidates"])
        status, review = self.invoke("diff", run_id, "--state-dir", str(self.state))
        self.assertEqual(status, 0)
        self.assertIn("+Improved instructions", review["diff"])
        unrelated = self.project / "in-progress.txt"
        unrelated.write_text("Unrelated local work")
        with patch(
            "harness.project.cli._confirm", side_effect=lambda action, digest, detail: digest
        ):
            status, receipt = self.invoke(
                "adopt", run_id, "--candidate", "candidate", "--state-dir", str(self.state)
            )
        self.assertEqual(status, 0)
        self.assertEqual((self.project / "AGENTS.md").read_text(), "Improved instructions\n")
        self.assertEqual(unrelated.read_text(), "Unrelated local work")
        with patch(
            "harness.project.cli._confirm", side_effect=lambda action, digest, detail: digest
        ):
            status, rolled = self.invoke(
                "rollback", receipt["adoption_id"], "--state-dir", str(self.state)
            )
        self.assertEqual(status, 0)
        self.assertEqual(rolled["state"], "rolled_back")
        self.assertEqual((self.project / "AGENTS.md").read_text(), "Original instructions\n")
        self.assertEqual(unrelated.read_text(), "Unrelated local work")

    def test_unchanged_evidence_rejects_and_cannot_be_forced(self):
        status, result = self._evaluate(changed=False)
        self.assertEqual(status, 6)
        self.assertFalse(result["eligible"])
        with patch("harness.project.cli._confirm") as confirmation:
            status, rejected = self.invoke(
                "adopt",
                result["run_id"],
                "--candidate",
                "candidate",
                "--state-dir",
                str(self.state),
            )
        self.assertEqual(status, 6)
        confirmation.assert_not_called()
        self.assertEqual(rejected["error"]["code"], "candidate_rejected")

    def test_direct_terminal_is_required_for_adoption(self):
        with patch("builtins.open", side_effect=OSError("No TTY")):
            with self.assertRaises(HarnessError) as caught:
                cli._confirm("adopt", "a" * 64, "exact diff")
        self.assertEqual(caught.exception.code, "user_declined")


if __name__ == "__main__":
    unittest.main()
