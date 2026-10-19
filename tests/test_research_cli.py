"""Reference execution opt-in and first-party launcher regressions, without models."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness.cli import run_sweep
from harness.core.proposer import Proposer
from harness.core.spec import ChannelSpec
from harness.substrate.codex import CodexSubstrate

ROOT = Path(__file__).resolve().parents[1]
CELL = ["--bench", "lab", "--mode", "parallel", "--k", "1"]
OPT_IN = "HARNESS_ALLOW_REFERENCE_EXECUTION"


class ReferenceExecutionGateTests(unittest.TestCase):
    def test_real_execution_requires_exact_explicit_opt_in(self):
        for value in (None, "", "0", "true", "yes", "01", " 1", "1 "):
            with self.subTest(value=value):
                environment = {} if value is None else {OPT_IN: value}
                error = io.StringIO()
                with (
                    patch.dict(os.environ, environment, clear=True),
                    patch.object(run_sweep, "_main") as dispatch,
                    contextlib.redirect_stderr(error),
                ):
                    self.assertEqual(run_sweep.main(CELL), 2)
                dispatch.assert_not_called()
                self.assertIn(f"{OPT_IN}=1", error.getvalue())
                self.assertIn("not a sandbox", error.getvalue())

    def test_exact_opt_in_dispatches_only_the_requested_arguments(self):
        with (
            patch.dict(os.environ, {OPT_IN: "1"}, clear=True),
            patch.object(run_sweep, "_main", return_value=17) as dispatch,
        ):
            self.assertEqual(run_sweep.main(CELL), 17)
        dispatch.assert_called_once()
        parsed = dispatch.call_args.args[0]
        self.assertEqual((parsed.bench, parsed.k, parsed.modes), ("lab", 1, "parallel"))
        self.assertFalse(parsed.dry_run)

    def test_dry_run_dispatches_without_opt_in(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(run_sweep, "_main", return_value=0) as dispatch,
        ):
            self.assertEqual(run_sweep.main([*CELL, "--dry-run"]), 0)
        dispatch.assert_called_once()
        self.assertTrue(dispatch.call_args.args[0].dry_run)

    def test_help_never_dispatches_without_opt_in(self):
        output = io.StringIO()
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(run_sweep, "_main") as dispatch,
            contextlib.redirect_stdout(output),
            self.assertRaises(SystemExit) as stopped,
        ):
            run_sweep.main(["--help"])
        self.assertEqual(stopped.exception.code, 0)
        dispatch.assert_not_called()
        self.assertIn("harness-research", output.getvalue())


class ResearchShellWorkflowTests(unittest.TestCase):
    def _run_wrapper(self, script: str, arguments: list[str], research_exit: int):
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            calls = temporary / "calls.txt"
            for command in ("harness-research", "harness-check", "harness-judge", "harness-report"):
                executable = temporary / command
                code = research_exit if command == "harness-research" else 0
                executable.write_text(
                    "#!/bin/sh\n"
                    f"printf '%s\\n' '{command}' >> \"$HARNESS_TEST_CALLS\"\n"
                    f"exit {code}\n",
                    encoding="utf-8",
                )
                executable.chmod(0o700)
            environment = {
                "PATH": str(temporary) + os.pathsep + os.defpath,
                "HARNESS_TEST_CALLS": str(calls),
            }
            result = subprocess.run(
                ["bash", str(ROOT / "scripts" / script), *arguments],
                cwd=temporary,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
            )
            recorded = calls.read_text().splitlines() if calls.exists() else []
            return result, recorded

    def test_refused_or_failed_research_never_runs_preflight_judge_or_report(self):
        for script in ("run_lab.sh", "run_jobbench.sh", "run_workbuddy.sh"):
            for exit_code in (1, 2):
                with self.subTest(script=script, exit_code=exit_code):
                    result, recorded = self._run_wrapper(script, [], exit_code)
                    self.assertEqual(result.returncode, exit_code, result.stderr)
                    self.assertEqual(recorded, ["harness-research"])

    def test_preview_and_help_never_fall_through_to_judge(self):
        for script in ("run_lab.sh", "run_jobbench.sh", "run_workbuddy.sh"):
            for argument in ("--dry-run", "--help", "-h"):
                with self.subTest(script=script, argument=argument):
                    result, recorded = self._run_wrapper(script, [argument], 0)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(recorded, ["harness-research"])

    def test_successful_execution_preserves_judge_then_report_order(self):
        for script in ("run_lab.sh", "run_jobbench.sh", "run_workbuddy.sh"):
            with self.subTest(script=script):
                result, recorded = self._run_wrapper(script, [], 0)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(recorded, ["harness-research", "harness-judge", "harness-report"])


class FirstPartyLauncherContractTests(unittest.TestCase):
    def test_codex_arguments_request_sandbox_and_deny_escalation(self):
        command = CodexSubstrate().exec_argv(
            "Read the supplied task", Path("/reviewed/work"), "test-model"
        )
        self.assertEqual(command[command.index("--sandbox") + 1], "workspace-write")
        self.assertIn('approval_policy="never"', command)
        self.assertIn("--json", command)
        self.assertFalse(any("bypass" in value or "danger" in value for value in command))
        self.assertNotIn("--yolo", command)

    def test_claude_proposer_requests_only_explicit_file_tools(self):
        proposer = Proposer(ChannelSpec("claude_cli", "test-model"))
        response = Mock(stdout='{"result":"complete","subtype":"success"}', stderr="", returncode=0)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("harness.core.proposer.shutil.which", return_value="claude"),
            patch("harness.core.proposer.subprocess.run", return_value=response) as run,
        ):
            self.assertEqual(
                proposer._claude_cli(Path(directory), "Read the task", "", 5), ("complete", 0.0, "")
            )
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--permission-mode") + 1], "dontAsk")
        allowed = {"Read", "Glob", "Grep", "Edit", "Write"}
        self.assertEqual(set(command[command.index("--tools") + 1].split(",")), allowed)
        self.assertEqual(set(command[command.index("--allowedTools") + 1].split(",")), allowed)
        self.assertIn("--bare", command)
        self.assertEqual(command[command.index("--disallowedTools") + 1], "mcp__*")
        self.assertFalse(any("bypass" in value or "danger" in value for value in command))
        self.assertEqual(run.call_args.kwargs["input"], "Read the task")


if __name__ == "__main__":
    unittest.main()
