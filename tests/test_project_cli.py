"""Real CLI/state integration with explicit fake check results, never fake host proof."""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import cli, docker_cli
from harness.project.errors import HarnessError
from harness.project.redaction import credential_shapes
from harness.project.run_config import native_template, template
from harness.project.runner import CommandResult, SandboxStatus

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "instruction-policy"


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

    def test_native_refine_without_sandbox_never_calls_the_proposer(self):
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

    def test_init_proposes_existing_inputs_and_protects_the_tests(self):
        tests = self.project / "tests"
        (tests / "helpers" / "__pycache__").mkdir(parents=True)
        (tests / ".cache").mkdir()
        (tests / "test_policy.py").write_text("pass\n")
        (tests / "helpers" / "data.json").write_text("{}\n")
        (tests / "helpers" / "__pycache__" / "data.cpython-312.pyc").write_bytes(b"\0")
        (tests / ".cache" / "test_hidden.py").write_text("pass\n")
        (tests / "server.pem").write_text("not a real key\n")
        (tests / "test_linked.py").symlink_to(self.project / "README.md")
        for host in ("codex", "claude"):
            with self.subTest(host=host):
                output = self.root / f"{host}.json"
                status, result = self.invoke(
                    "init", "--project", str(self.project), "--host", host,
                    "--output", str(output),
                )
                self.assertEqual(status, 0, result)
                configuration = result["configuration"]
                self.assertEqual(
                    configuration["input_paths"],
                    ["README.md", "tests/helpers/data.json", "tests/test_policy.py"],
                )
                self.assertEqual(
                    configuration["protected_paths"],
                    ["tests/helpers/data.json", "tests/test_policy.py"],
                )
                self.assertEqual(result["missing_paths"], [])
                self.assertEqual(json.loads(output.read_text()), configuration)
                status, preview = self.invoke(
                    "refine", "--project", str(self.project), "--task-file", str(self.task),
                    "--config", str(output), "--dry-run",
                )
                self.assertEqual(status, 0, preview)

    def test_init_names_placeholders_it_could_not_replace(self):
        status, result = self.invoke("init", "--project", str(self.project))
        self.assertEqual(status, 0)
        self.assertEqual(result["missing_paths"], ["tests/test_harness.py"])
        self.assertIn("tests/test_harness.py", result["message"])
        # A symlinked tests/ directory is never followed.
        outside = self.root / "outside-tests"
        outside.mkdir()
        (outside / "test_outside.py").write_text("pass\n")
        (self.project / "tests").symlink_to(outside, target_is_directory=True)
        status, result = self.invoke("init", "--project", str(self.project))
        self.assertEqual(result["configuration"]["input_paths"], template()["input_paths"])
        self.assertEqual(result["missing_paths"], ["tests/test_harness.py"])

    def test_init_does_not_discover_past_its_bound(self):
        (self.project / "tests").mkdir()
        for name in ("test_a.py", "test_b.py"):
            (self.project / "tests" / name).write_text("pass\n")
        with patch("harness.project.run_config.MAX_DISCOVERED_TESTS", 1):
            status, result = self.invoke("init", "--project", str(self.project))
        self.assertEqual(status, 0)
        self.assertEqual(result["configuration"]["input_paths"], template()["input_paths"])
        self.assertIn("were not discovered", result["message"])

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
        # The refusal carries the same remedy doctor shows, here for a non-Linux host.
        with (
            patch(
                "harness.project.cli.runner.probe_sandbox",
                return_value=SandboxStatus(False, "Only Linux has an implemented project runner."),
            ),
            patch("harness.project.cli.runner.sys.platform", "darwin"),
        ):
            status, result = self.invoke(
                "evaluate", *self.scope, "--candidate-dir", str(self.candidate),
                "--state-dir", str(self.state),
            )
        self.assertEqual(status, 5)
        self.assertIn("`harness-docker build`", result["error"]["message"])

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

    def test_confirmation_reads_the_typed_digest_from_a_real_terminal(self):
        # A child whose controlling terminal is a pseudo-terminal, as in the user's own
        # terminal or `docker run -t`: the prompt must appear, the exact digest is
        # accepted and any other answer is refused. Every other test mocks _confirm,
        # which hid that the former text-mode open failed on every terminal.
        import pty
        import select

        digest = "b" * 64
        for typed, expected in ((digest, 0), ("c" * 64, 4)):
            pid, master = pty.fork()
            if pid == 0:  # pragma: no cover - the child
                try:
                    code = 0 if cli._confirm("adopt", digest, "exact diff") == digest else 3
                except HarnessError as exc:
                    code = 4 if exc.code == "user_declined" and "did not match" in str(exc) else 5
                except BaseException:
                    code = 6
                os._exit(code)
            output = b""
            status = None
            deadline = time.monotonic() + 30
            try:
                while b"> " not in output and time.monotonic() < deadline:
                    if select.select([master], [], [], 0.2)[0]:
                        try:
                            output += os.read(master, 4096)
                        except OSError:
                            break
                with contextlib.suppress(OSError):
                    os.write(master, typed.encode() + b"\n")
                # Keep reading: a terminal process cannot exit while its echoed output
                # is unread, so a blocking wait here would deadlock.
                while status is None and time.monotonic() < deadline:
                    finished, raw = os.waitpid(pid, os.WNOHANG)
                    if finished:
                        status = raw
                    elif select.select([master], [], [], 0.2)[0]:
                        with contextlib.suppress(OSError):
                            output += os.read(master, 4096)
                if status is None:
                    os.kill(pid, 9)
                    os.waitpid(pid, 0)
            finally:
                os.close(master)
            self.assertIsNotNone(status, "the confirmation did not finish")
            assert status is not None
            self.assertIn(b"exact diff", output)
            self.assertIn(b"To adopt, type this entire digest yourself:", output)
            self.assertEqual(os.waitstatus_to_exitcode(status), expected, typed)


class ShippedExampleTests(unittest.TestCase):
    """The examples/instruction-policy README lifecycle on a copy of the shipped fixture.

    The sandbox is a TEST DOUBLE that runs the example's own check on each staged copy, so
    this proves the fixture and the CLI lifecycle, not confinement.
    """

    invoke = ProjectCliTests.invoke

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.project = root / "project"
        shutil.copytree(EXAMPLE / "project", self.project)
        self.state = ["--state-dir", str(root / "state")]
        self.checked = []

    def _check(self, argv, workspace, policy, **kwargs):
        self.assertEqual(argv[0], "python3")
        self.checked.append((workspace / "AGENTS.md").read_text())
        started = time.monotonic()
        completed = subprocess.run(
            [sys.executable, *argv[1:]],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        return CommandResult(
            completed.returncode, completed.stdout, completed.stderr, time.monotonic() - started
        )

    def evaluate(self, state=None):
        with (
            patch(
                "harness.project.cli.runner.probe_sandbox",
                return_value=SandboxStatus(True, "TEST DOUBLE: no real sandbox"),
            ),
            patch("harness.project.project_adapter.runner.run_isolated", side_effect=self._check),
        ):
            return self.invoke(
                "evaluate",
                "--project",
                str(self.project),
                "--task-file",
                str(EXAMPLE / "task.md"),
                "--config",
                str(EXAMPLE / "config.json"),
                "--candidate-dir",
                str(EXAMPLE / "candidate"),
                *(self.state if state is None else state),
            )

    def test_next_argv_names_the_state_root_only_when_it_was_chosen(self):
        root = Path(self.state[1]).parent
        status, result = self.evaluate()
        self.assertEqual(status, 0, result)
        self.assertEqual(
            result["next_argv"],
            ["harness", "diff", result["run_id"], "--candidate", "candidate", *self.state],
        )
        chosen = root / "chosen-state"
        with patch.dict(os.environ, {"HARNESS_STATE_DIR": str(chosen)}):
            status, result = self.evaluate(state=())
        self.assertEqual(status, 0, result)
        self.assertEqual(result["next_argv"][-2:], ["--state-dir", str(chosen)])
        # The default root is found again by the next command. Under harness-docker it is
        # the container's state volume, so naming it would point the host at a path that
        # does not exist there; the printed command must run unchanged after the wrapper.
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(root / "xdg")}):
            os.environ.pop("HARNESS_STATE_DIR", None)
            os.environ.pop("HARNESS_DOCKER", None)
            status, result = self.evaluate(state=())
            self.assertEqual(status, 0, result)
            run_id = result["run_id"]
            self.assertEqual(
                result["next_argv"], ["harness", "diff", run_id, "--candidate", "candidate"]
            )
            status, review = self.invoke(*result["next_argv"][1:])
            self.assertEqual(status, 0, review)
            self.assertTrue(review["eligible"])
        _, command = docker_cli.build_command(
            ["--mount", f"{self.project}:ro", *result["next_argv"][1:]],
            {"PATH": "/usr/bin:/bin"},
            tty=False,
        )
        self.assertIn(f"{docker_cli.STATE_VOLUME}:{docker_cli.CONTAINER_STATE_ROOT}", command)
        self.assertEqual(command[-5:], result["next_argv"])
        # Inside the container harness-docker starts, next_argv is the wrapper's own
        # command line, with the read-only project mount diff needs, to run unchanged.
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(root / "xdg"), "HARNESS_DOCKER": "1"}):
            os.environ.pop("HARNESS_STATE_DIR", None)
            status, result = self.evaluate(state=())
        self.assertEqual(status, 0, result)
        self.assertEqual(
            result["next_argv"],
            ["harness-docker", "--mount", f"{self.project}:ro", "diff", result["run_id"],
             "--candidate", "candidate"],
        )
        _, command = docker_cli.build_command(
            result["next_argv"][1:], {"PATH": "/usr/bin:/bin"}, tty=False
        )
        self.assertIn(f"{self.project}:{self.project}:ro", command)
        self.assertEqual(command[-5:], ["harness", *result["next_argv"][3:]])

    def test_readme_evaluate_review_adopt_and_rollback(self):
        baseline = (self.project / "AGENTS.md").read_text()
        candidate = (EXAMPLE / "candidate" / "AGENTS.md").read_text()
        status, result = self.evaluate()
        self.assertEqual(status, 0, result)
        self.assertEqual(result["comparison"], "improved")
        self.assertTrue(result["eligible"])
        self.assertEqual((result["baseline_passed"], result["candidate_passed"]), (0, 1))
        self.assertEqual(self.checked, [baseline, baseline, candidate, candidate])
        self.assertEqual((self.project / "AGENTS.md").read_text(), baseline)
        run_id = result["run_id"]
        self.assertEqual(result["next_argv"][1:5], ["diff", run_id, "--candidate", "candidate"])
        status, inspected = self.invoke("inspect", run_id, *self.state)
        self.assertEqual(status, 0, inspected)
        self.assertIn("candidate", inspected["candidates"])
        status, review = self.invoke("diff", run_id, "--candidate", "candidate", *self.state)
        self.assertEqual(status, 0, review)
        self.assertIn("+" + candidate.splitlines()[-1], review["diff"])
        confirm = patch(
            "harness.project.cli._confirm", side_effect=lambda action, digest, detail: digest
        )
        with confirm:
            status, receipt = self.invoke("adopt", run_id, "--candidate", "candidate", *self.state)
        self.assertEqual(status, 0, receipt)
        self.assertEqual((self.project / "AGENTS.md").read_text(), candidate)
        # After adoption the baseline already passes: an equal comparison is ineligible.
        status, again = self.evaluate()
        self.assertEqual(status, 6, again)
        self.assertEqual(again["comparison"], "unchanged")
        with confirm:
            status, rolled = self.invoke("rollback", receipt["adoption_id"], *self.state)
        self.assertEqual(status, 0, rolled)
        self.assertEqual((self.project / "AGENTS.md").read_text(), baseline)

    def test_example_evaluates_in_the_real_sandbox(self):
        status = cli.runner.probe_sandbox()
        if not status.available:
            self.skipTest("Actual sandbox unavailable: " + status.reason)
        if not Path("/usr/bin/python3").exists():
            self.skipTest("System Python is required for the example's check.")
        status, result = self.invoke(
            "evaluate",
            "--project",
            str(self.project),
            "--task-file",
            str(EXAMPLE / "task.md"),
            "--config",
            str(EXAMPLE / "config.json"),
            "--candidate-dir",
            str(EXAMPLE / "candidate"),
            *self.state,
        )
        self.assertEqual(status, 0, result)
        self.assertEqual(result["comparison"], "improved")
        self.assertEqual((result["baseline_passed"], result["candidate_passed"]), (0, 1))


if __name__ == "__main__":
    unittest.main()


class DoctorContainerTests(unittest.TestCase):
    """The doctor names the container it runs in and the exact flag a failed probe needs."""

    def doctor(self) -> tuple[int, dict]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = cli.main(["doctor", "--json"])
        return status, json.loads(output.getvalue())

    def test_failed_probe_inside_a_container_reports_context_and_advice(self):
        from harness.project import runner

        failure = SandboxStatus(
            False, "Sandbox probe failed: bwrap: Can't mount proc on /newroot/proc: Operation not permitted"
        )
        with (
            patch.object(runner, "probe_sandbox", return_value=failure),
            patch.object(
                runner, "container_context", return_value={"detected": True, "evidence": ["/.dockerenv"]}
            ),
        ):
            status, result = self.doctor()
        self.assertNotEqual(status, 0)
        self.assertEqual(result["container"], {"detected": True, "evidence": ["/.dockerenv"]})
        self.assertFalse(result["sandbox"]["available"])
        self.assertTrue(any("systempaths=unconfined" in line for line in result["sandbox"]["advice"]))
        self.assertFalse(result["native_execution_enabled"])

    def test_non_linux_host_is_pointed_at_the_workspace_image(self):
        from harness.project import runner

        failure = SandboxStatus(False, "Only Linux has an implemented project runner.")
        with (
            patch.object(runner, "probe_sandbox", return_value=failure),
            patch.object(runner.sys, "platform", "darwin"),
        ):
            status, result = self.doctor()
        self.assertEqual(status, 3)
        self.assertFalse(result["runtime_supported"])
        # An installed user has neither a checkout nor INSTALL.md: the remedy is the
        # wrapper's own build command.
        self.assertIn("`harness-docker build`", result["blockers"][0])
        self.assertNotIn("INSTALL.md", result["blockers"][0])
        advice = " ".join(result["sandbox"]["advice"])
        self.assertIn("`harness-docker build`", advice)
        for repository_only in ("make docker-build", "checkout", "INSTALL.md"):
            self.assertNotIn(repository_only, advice)

    def test_advice_is_empty_for_a_passing_probe_and_maps_known_failures(self):
        from harness.project import runner

        self.assertEqual(runner.sandbox_advice(SandboxStatus(True, "passed")), [])
        with patch.object(runner.sys, "platform", "linux"):
            for reason, flag in (
                ("bwrap: No permissions to create new namespace", "seccomp=unconfined"),
                ("bwrap: pivot_root: Operation not permitted", "seccomp=unconfined"),
                ("bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted", "apparmor"),
            ):
                advice = runner.sandbox_advice(SandboxStatus(False, reason))
                self.assertTrue(any(flag in line for line in advice), reason)
            self.assertEqual(runner.sandbox_advice(SandboxStatus(False, "unknown failure")), [])
            apparmor = runner.sandbox_advice(
                SandboxStatus(False, "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted")
            )
            self.assertIn("HARNESS_DOCKER_RUN_ARGS", apparmor[0])
            # Linux without system Bubblewrap is pointed at the packages or the image too.
            missing = runner.sandbox_advice(
                SandboxStatus(False, "System-managed bubblewrap and prlimit are required.")
            )
            self.assertEqual(len(missing), 1)
            self.assertIn("bubblewrap", missing[0])
            self.assertIn("`harness-docker build`", missing[0])
        context = runner.container_context()
        self.assertIsInstance(context["detected"], bool)
        self.assertIsInstance(context["evidence"], list)


class SubscriptionCliTests(unittest.TestCase):
    """init --auth-mode, harness login and doctor readiness for subscription sign-ins."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.project = self.root / "repo"
        self.project.mkdir()
        (self.project / "README.md").write_text("Project source\n")

    def run_cli(self, *arguments, environ=None, tty=False) -> tuple[int, dict, str]:
        output = io.StringIO()
        patched_env = {k: v for k, v in os.environ.items() if not k.endswith("API_KEY") and k != "CLAUDE_CODE_OAUTH_TOKEN"}
        patched_env.update(environ or {})
        with (
            patch.dict(os.environ, patched_env, clear=True),
            patch.object(sys.stdin, "isatty", return_value=tty),
            contextlib.redirect_stdout(output),
        ):
            status = cli.main([*arguments, "--json"])
        text = output.getvalue()
        return status, json.loads(text.strip().splitlines()[-1]), text

    def test_init_defaults_to_the_subscription_sign_in(self):
        status, result, _ = self.run_cli(
            "init", "--project", str(self.project), "--host", "claude", "--native-model", "m"
        )
        self.assertEqual(status, 0)
        native = result["configuration"]["native"]
        self.assertEqual((native["auth_mode"], native["credential_env"]), ("subscription", "CLAUDE_CODE_OAUTH_TOKEN"))
        self.assertIn("harness login claude", result["message"])
        status, result, _ = self.run_cli(
            "init", "--project", str(self.project), "--host", "claude", "--native-model", "m",
            environ={"HARNESS_DOCKER": "1"},
        )
        self.assertEqual(status, 0)
        self.assertIn("`harness-docker login claude`", result["message"])
        status, result, _ = self.run_cli(
            "init", "--project", str(self.project), "--host", "codex", "--native-model", "m", "--auth-mode", "api_key"
        )
        native = result["configuration"]["native"]
        self.assertEqual((native["auth_mode"], native["credential_env"]), ("api_key", "OPENAI_API_KEY"))
        self.assertIn("token prices", result["message"])

    def test_login_claude_stores_the_setup_token_privately_and_never_prints_it(self):
        fake = self.root / "claude"
        fake.write_text("#!/bin/sh\necho 'Open https://example.invalid/oauth and paste the code'\necho 'sk-ant-oat01-FAKEFAKEFAKEFAKEFAKEFAKEFAKE0001'\n")
        fake.chmod(0o755)
        auth_dir = self.root / "auth"
        status, result, text = self.run_cli(
            "login", "claude", "--executable", str(fake), environ={"HARNESS_AUTH_DIR": str(auth_dir)}, tty=True
        )
        self.assertEqual(status, 0, result)
        stored = Path(result["credential_file"])
        self.assertEqual(stored, auth_dir / "claude-oauth-token")
        self.assertEqual(stored.read_text().strip(), "sk-ant-oat01-FAKEFAKEFAKEFAKEFAKEFAKEFAKE0001")
        self.assertEqual(stat.S_IMODE(stored.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(auth_dir.stat().st_mode), 0o700)
        self.assertNotIn("sk-ant-oat01-FAKE", text)
        self.assertIn("<token stored by harness login>", text)
        status, result, _ = self.run_cli("login", "claude", "--executable", str(fake), environ={"HARNESS_AUTH_DIR": str(auth_dir)}, tty=False)
        self.assertEqual(status, 8)

    def test_login_claude_redacts_a_token_split_across_terminal_chunks(self):
        fake = self.root / "claude"
        fake.write_text(
            "#!/bin/sh\nprintf 'Paste code here if prompted > '\nsleep 0.3\n"
            "printf 'ok\\nYour token: sk-ant-oat01-SPLIT'\nsleep 0.3\n"
            "printf 'SPLITSPLITSPLITSPLITSPLIT0002\\nKeep it secret.\\n'\n"
        )
        fake.chmod(0o755)
        auth_dir = self.root / "auth"
        status, result, text = self.run_cli(
            "login", "claude", "--executable", str(fake), environ={"HARNESS_AUTH_DIR": str(auth_dir)}, tty=True
        )
        self.assertEqual(status, 0, result)
        self.assertEqual(
            (auth_dir / "claude-oauth-token").read_text().strip(),
            "sk-ant-oat01-SPLITSPLITSPLITSPLITSPLITSPLIT0002",
        )
        self.assertIn("Paste code here if prompted >", text)
        self.assertNotIn("sk-ant-oat01-SPLIT", text)
        self.assertEqual(text.count("<token stored by harness login>"), 1)
        self.assertIn("Keep it secret.", text)

    def test_login_codex_runs_the_device_flow_and_validates_the_resulting_file(self):
        import base64

        home = self.root / "codex-home"
        payload = base64.urlsafe_b64encode(json.dumps({"exp": int(time.time()) + 86400}).encode()).rstrip(b"=").decode()
        token = f"eyJhbGciOiJub25lIn0.{payload}.sig"
        auth = json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": token, "refresh_token": "r", "account_id": "acct_fake"}, "last_refresh": "2026-10-19T00:00:00Z"})
        fake = self.root / "codex"
        fake.write_text(f"#!/bin/sh\ntest \"$1\" = login && test \"$2\" = --device-auth || exit 3\numask 077\nmkdir -p \"$CODEX_HOME\"\ncat > \"$CODEX_HOME/auth.json\" <<'JSON'\n{auth}\nJSON\n")
        fake.chmod(0o755)
        status, result, _ = self.run_cli("login", "codex", "--executable", str(fake), environ={"CODEX_HOME": str(home)}, tty=True)
        self.assertEqual(status, 0, result)
        self.assertEqual(result["credential_file"], str(home / "auth.json"))

    def test_doctor_reports_subscription_readiness_without_reading_values(self):
        from harness.project.run_config import native_template

        config = self.root / "config.json"
        data = native_template("claude", "m", "/usr/bin/claude", "subscription")
        config.write_text(json.dumps(data))
        status, result, text = self.run_cli("doctor", "--config", str(config), environ={"HARNESS_AUTH_DIR": str(self.root / "none")})
        readiness = result["native_readiness"]
        self.assertEqual(readiness["auth_mode"], "subscription")
        self.assertFalse(readiness["credential_present"])
        self.assertTrue(any("No Claude subscription sign-in" in p for p in readiness["problems"]))
        self.assertFalse(any("price" in p for p in readiness["problems"]))
        status, result, text = self.run_cli("doctor", "--config", str(config), environ={"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-placeholder-value"})
        readiness = result["native_readiness"]
        self.assertTrue(readiness["credential_present"])
        self.assertIn("plan usage", readiness["billing"])
        self.assertNotIn("placeholder-value", text)
