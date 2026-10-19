"""Exercise adapter/CLI security boundaries without asserting native sandbox proof."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import cli, project_adapter, run_config, state
from harness.project.errors import HarnessError
from harness.project.project_adapter import ProjectTaskAdapter
from harness.project.run_config import RunConfig, read_regular, template
from harness.project.runner import CommandResult


class AdapterSecurityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "README.md").write_text("Approved source\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("Baseline instructions\n", encoding="utf-8")
        self.work = self.root / "work"
        self.data = template()
        self.data["input_paths"] = ["README.md"]
        self.data["validation_commands"] = [["python3", "check.py"]]

    def adapter(self, *, work=None):
        return ProjectTaskAdapter(
            self.project,
            RunConfig.parse(self.data),
            "Improve only the approved instructions.",
            self.work if work is None else work,
        )

    def test_captured_bytes_must_match_the_approved_snapshot(self):
        actual_read = project_adapter.read_regular

        def replaced_read(path, **kwargs):
            if path.name == "README.md":
                return b"Content exchanged after the manifest was observed\n"
            return actual_read(path, **kwargs)

        with patch.object(project_adapter, "read_regular", side_effect=replaced_read):
            with self.assertRaises(HarnessError) as caught:
                self.adapter()
        self.assertEqual(caught.exception.code, "stale_state")
        self.assertFalse(self.work.exists())

    def test_exact_file_scope_does_not_read_a_directorys_children(self):
        (self.project / "README.md").unlink()
        (self.project / "README.md").mkdir()
        (self.project / "README.md" / ".env").write_text("secret=do-not-read\n")
        actual_read = state.read_file_at
        observed = []

        def capture_read(descriptor, relative, **kwargs):
            observed.append(relative)
            return actual_read(descriptor, relative, **kwargs)

        with patch.object(state, "read_file_at", side_effect=capture_read):
            with self.assertRaises(HarnessError):
                self.adapter()
        self.assertNotIn("README.md/.env", observed)
        self.assertFalse(self.work.exists())

    def test_source_reads_remain_anchored_after_parent_path_is_exchanged(self):
        parent = self.root / "approved"
        parent.mkdir()
        (parent / "input.txt").write_text("approved bytes", encoding="utf-8")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "input.txt").write_text("outside secret", encoding="utf-8")
        moved = self.root / "original-approved"
        actual_open = run_config.open_directory

        def exchange_after_open(path, **kwargs):
            descriptor = actual_open(path, **kwargs)
            if path == parent:
                parent.rename(moved)
                parent.symlink_to(outside, target_is_directory=True)
            return descriptor

        with patch.object(run_config, "open_directory", side_effect=exchange_after_open):
            content = read_regular(parent / "input.txt", root=parent, limit=100)
        self.assertEqual(content, b"approved bytes")

    def test_staging_refuses_live_project_symlinks_and_shared_directories(self):
        shared = self.root / "shared-work"
        shared.mkdir(mode=0o755)
        shared.chmod(0o755)
        linked = self.root / "linked-work"
        linked.symlink_to(shared, target_is_directory=True)
        for work in (self.project, self.project / "work", linked, linked / "nested", shared):
            with self.subTest(work=work):
                with self.assertRaises(HarnessError):
                    self.adapter(work=work)
        self.assertFalse((self.project / "work").exists())

    def test_base_harness_and_nested_instruction_parents_are_private(self):
        skill = ".agents/skills/review/SKILL.md"
        self.data["editable_paths"].append(skill)
        source = self.project / skill
        source.parent.mkdir(parents=True)
        source.write_text(
            "---\nname: review\ndescription: Review approved changes.\n---\nRead the tests.\n",
            encoding="utf-8",
        )
        adapter = self.adapter()
        baseline = adapter.base_harness()
        directories = [
            self.work,
            baseline,
            *(path for path in baseline.rglob("*") if path.is_dir()),
        ]
        for path in directories:
            with self.subTest(path=path):
                self.assertEqual(path.stat().st_mode & 0o777, 0o700)
                self.assertEqual(path.stat().st_uid, os.geteuid())
        self.assertEqual((baseline / skill).read_bytes(), source.read_bytes())
        self.assertEqual((baseline / "AGENTS.md").read_text(), "Baseline instructions\n")
        self.assertFalse((baseline / "README.md").exists())
        self.assertTrue(
            all(path.stat().st_nlink == 1 for path in baseline.rglob("*") if path.is_file())
        )

    def test_base_harness_refuses_existing_links_and_preserves_their_targets(self):
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                adapter = self.adapter(work=self.root / f"work-{kind}")
                baseline = adapter.root / "base-harness"
                adapter.root.mkdir(mode=0o700)
                baseline.mkdir(mode=0o700)
                outside = self.root / f"outside-{kind}.md"
                outside.write_text("Unrelated file must survive unchanged.\n", encoding="utf-8")
                destination = baseline / "AGENTS.md"
                if kind == "symlink":
                    destination.symlink_to(outside)
                else:
                    os.link(outside, destination)
                before = outside.read_bytes()
                with self.assertRaises(HarnessError) as caught:
                    adapter.base_harness()
                self.assertEqual(caught.exception.code, "integrity_error")
                self.assertEqual(outside.read_bytes(), before)
                self.assertEqual(destination.is_symlink(), kind == "symlink")
                self.assertEqual(list(baseline.iterdir()), [destination])

    def test_staging_cannot_write_through_a_symlinked_instruction_parent(self):
        skill = ".agents/skills/review/SKILL.md"
        self.data["editable_paths"].append(skill)
        source = self.project / skill
        source.parent.mkdir(parents=True)
        source.write_text("Approved skill prose\n", encoding="utf-8")
        adapter = self.adapter()
        baseline = adapter.root / "base-harness"
        adapter.root.mkdir(mode=0o700)
        baseline.mkdir(mode=0o700)
        outside = self.root / "outside-tree"
        (outside / "skills" / "review").mkdir(parents=True)
        original = outside / "skills" / "review" / "SKILL.md"
        original.write_text("Must not be overwritten\n", encoding="utf-8")
        (baseline / ".agents").symlink_to(outside, target_is_directory=True)
        with self.assertRaises((HarnessError, OSError)):
            adapter.base_harness()
        self.assertEqual(original.read_text(), "Must not be overwritten\n")
        self.assertTrue((baseline / ".agents").is_symlink())

    def test_candidates_cannot_introduce_unapproved_or_executable_content(self):
        adapter = self.adapter()
        candidate = self.root / "candidate"
        candidate.mkdir()
        extra = candidate / "hook.sh"
        extra.write_text("exit 0\n")
        with self.assertRaises(HarnessError) as caught:
            adapter.read_candidate(candidate)
        self.assertEqual(caught.exception.code, "candidate_rejected")
        extra.unlink()
        instruction = candidate / "AGENTS.md"
        instruction.write_text("Approved name but executable mode\n")
        instruction.chmod(0o755)
        with self.assertRaises(HarnessError) as caught:
            adapter.read_candidate(candidate)
        self.assertEqual(caught.exception.code, "candidate_rejected")
        instruction.unlink()
        instruction.symlink_to(self.project / "AGENTS.md")
        with self.assertRaises(HarnessError):
            adapter.read_candidate(candidate)
        instruction.unlink()
        os.link(self.project / "AGENTS.md", instruction)
        with self.assertRaises(HarnessError):
            adapter.read_candidate(candidate)

    def test_deliverable_requires_completion_identity_and_nonempty_trajectory(self):
        adapter = self.adapter()
        rollout = self.root / "rollout-1"
        rollout.mkdir()
        result = rollout / "result.json"
        trajectory = rollout / "trajectory.md"
        for value in ([], None, True, {"complete": True, "run_id": "other"}):
            with self.subTest(value=value):
                result.write_text(json.dumps(value), encoding="utf-8")
                self.assertFalse(adapter.delivered(rollout))
        result.write_text(json.dumps({"complete": True, "run_id": rollout.name}))
        self.assertFalse(adapter.delivered(rollout))
        trajectory.write_text(" \n\t", encoding="utf-8")
        self.assertFalse(adapter.delivered(rollout))
        trajectory.write_text("Observed completed output\n", encoding="utf-8")
        self.assertTrue(adapter.delivered(rollout))

    def test_validation_repetitions_get_fresh_exact_source_copies(self):
        adapter = self.adapter()
        (self.project / ".env").write_text("unapproved secret")
        seen = []

        def observed_check(argv, workspace, policy, **kwargs):
            self.assertEqual(tuple(argv), ("python3", "check.py"))
            self.assertEqual((workspace / "README.md").read_text(), "Approved source\n")
            self.assertEqual((workspace / "AGENTS.md").read_text(), "Candidate instructions\n")
            self.assertFalse((workspace / ".env").exists())
            self.assertFalse((workspace / "worker-leftover").exists())
            (workspace / "worker-leftover").write_text("must not survive the next sample")
            seen.append(workspace)
            return CommandResult(0, "Authorization: Bearer abcdef-secret", "", 0.01)

        with patch.object(project_adapter.runner, "run_isolated", side_effect=observed_check):
            rows = adapter.evaluate_checks(
                {"AGENTS.md": "Candidate instructions\n"}, deadline=time.monotonic() + 10
            )
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(set(seen)), 2)
        self.assertTrue(all(not path.exists() for path in seen))
        self.assertEqual(len(rows[0]["samples"]), 2)
        self.assertNotIn("abcdef-secret", json.dumps(rows))
        self.assertEqual((self.project / "AGENTS.md").read_text(), "Baseline instructions\n")

    def test_staging_consumes_the_total_validation_budget(self):
        adapter = self.adapter()
        with (
            patch.object(project_adapter.time, "monotonic", side_effect=[0.0, 1.1]),
            patch.object(project_adapter.runner, "run_isolated") as execute,
        ):
            with self.assertRaises(HarnessError) as caught:
                adapter.evaluate_checks(adapter.baseline, deadline=1.0)
        self.assertEqual(caught.exception.code, "budget_exhausted")
        execute.assert_not_called()

    def test_repeated_adapter_evidence_never_hides_an_interrupted_sample(self):
        adapter = self.adapter()
        observations = [
            CommandResult(1, "", "", 0.01),
            CommandResult(-9, "", "", 0.01),
            CommandResult(0, "", "", 0.01),
            CommandResult(0, "", "", 0.01),
        ]
        with patch.object(project_adapter.runner, "run_isolated", side_effect=observations):
            evidence = {
                "baseline": adapter.evaluate_checks(
                    adapter.baseline, deadline=time.monotonic() + 10
                ),
                "candidate": adapter.evaluate_checks(
                    {"AGENTS.md": "Candidate\n"}, deadline=time.monotonic() + 10
                ),
                "baseline_run_complete": True,
                "candidate_run_complete": True,
            }
        self.assertEqual(evidence["baseline"][0]["returncode"], 1)
        result = state.evaluate_evidence(adapter.identity, evidence)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["comparison"], "indeterminate")

    def test_output_limit_is_incomplete_evidence_even_with_exit_zero(self):
        adapter = self.adapter()
        observations = [
            CommandResult(1, "", "", 0.01),
            CommandResult(1, "", "", 0.01),
            CommandResult(0, "capped", "", 0.01, output_limited=True),
            CommandResult(0, "capped", "", 0.01, output_limited=True),
        ]
        with patch.object(project_adapter.runner, "run_isolated", side_effect=observations):
            evidence = {
                "baseline": adapter.evaluate_checks(
                    adapter.baseline, deadline=time.monotonic() + 10
                ),
                "candidate": adapter.evaluate_checks(
                    {"AGENTS.md": "Candidate\n"}, deadline=time.monotonic() + 10
                ),
                "baseline_run_complete": True,
                "candidate_run_complete": True,
            }
        self.assertEqual(evidence["candidate"][0]["error"], "output_limit")
        result = state.evaluate_evidence(adapter.identity, evidence)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["comparison"], "indeterminate")

    def test_maximum_comparison_evidence_fits_record_limit_after_json_escaping(self):
        self.data["validation_commands"] = [
            ["python3", "check.py", str(index)] for index in range(20)
        ]
        self.data["validation_repetitions"] = 5
        self.data["budget"]["max_output_bytes"] = 2 * 1024 * 1024
        adapter = self.adapter()
        # Both characters expand from one byte to six in JSON. Captured output
        # exceeds the excerpt cap but stays below the approved process limit.
        noisy_stdout = "\x01" * 9000
        noisy_stderr = "\x02" * 9000
        calls = 0

        def observed_check(argv, workspace, policy, **kwargs):
            nonlocal calls
            calls += 1
            candidate = (workspace / "AGENTS.md").read_text() == "Candidate\n"
            return CommandResult(0 if candidate else 1, noisy_stdout, noisy_stderr, 0.01)

        with patch.object(project_adapter.runner, "run_isolated", side_effect=observed_check):
            evidence = {
                "baseline": adapter.evaluate_checks(
                    adapter.baseline, deadline=time.monotonic() + 30
                ),
                "candidate": adapter.evaluate_checks(
                    {"AGENTS.md": "Candidate\n"}, deadline=time.monotonic() + 30
                ),
                "baseline_run_complete": True,
                "candidate_run_complete": True,
            }
        self.assertEqual(calls, 200)
        for rows in (evidence["baseline"], evidence["candidate"]):
            for row in rows:
                for sample in row["samples"]:
                    self.assertEqual(len(sample["stdout"].encode("utf-8")), 8192)
                    self.assertEqual(len(sample["stderr"].encode("utf-8")), 8192)
                    self.assertTrue(sample["stdout_truncated"])
                    self.assertTrue(sample["stderr_truncated"])
                    self.assertEqual(sample["output_excerpt_limit_bytes"], 16384)
                    self.assertEqual(sample["error"], "")
        encoded = state.canonical_json(evidence)
        self.assertGreater(len(encoded), 18 * 1024 * 1024)
        self.assertLess(len(encoded), state.MAX_RECORD_BYTES)
        # Excerpt truncation is disclosed but does not invent an output-limit
        # violation or erase the independently observed successful exit codes.
        comparison = state.evaluate_evidence(adapter.identity, evidence)
        self.assertTrue(comparison["eligible"])
        self.assertEqual(comparison["comparison"], "improved")

    def test_excerpt_cap_preserves_utf8_and_does_not_retain_unredacted_credentials(self):
        result = project_adapter._output_excerpt(
            "api_key=fixture-secret " + "🚀" * 3000,
            "x" + "é" * 5000,
        )
        self.assertNotIn("fixture-secret", result["stdout"])
        for name in ("stdout", "stderr"):
            encoded = result[name].encode("utf-8")
            self.assertLessEqual(len(encoded), 8192)
            self.assertEqual(encoded.decode("utf-8"), result[name])
            self.assertTrue(result[name + "_truncated"])

    def test_template_output_stays_in_opened_directory_after_path_exchange(self):
        selected = self.root / "selected"
        selected.mkdir()
        outside = self.root / "outside"
        outside.mkdir()
        moved = self.root / "original-selected"
        actual_open = cli.open_directory

        def exchange_after_open(path, **kwargs):
            descriptor = actual_open(path, **kwargs)
            if path == selected:
                selected.rename(moved)
                selected.symlink_to(outside, target_is_directory=True)
            return descriptor

        args = argparse.Namespace(
            project=self.project, host="codex", output=selected / "config.json"
        )
        with patch.object(cli, "open_directory", side_effect=exchange_after_open):
            cli._write_template(args)
        self.assertFalse((outside / "config.json").exists())
        self.assertEqual(json.loads((moved / "config.json").read_text()), template())
        self.assertEqual((moved / "config.json").stat().st_mode & 0o777, 0o600)

    def test_restore_commands_forward_the_digest_that_was_confirmed(self):
        digest = "a" * 64
        for command in ("rollback", "recover"):
            with self.subTest(command=command):
                output = io.StringIO()
                with (
                    patch.object(
                        cli.promotion,
                        "preview_rollback",
                        return_value={"digest": digest, "diff": "reviewed diff"},
                    ),
                    patch.object(cli, "_confirm", return_value=digest) as confirm,
                    patch.object(
                        cli.promotion, command, return_value={"state": "fixture"}
                    ) as restore,
                    contextlib.redirect_stdout(output),
                ):
                    status = cli.main(
                        [
                            command,
                            "fixture-adoption",
                            "--state-dir",
                            str(self.root / "state"),
                            "--json",
                        ]
                    )
                self.assertEqual(status, 0)
                confirm.assert_called_once_with(f"{command} this adoption", digest, "reviewed diff")
                self.assertEqual(restore.call_args.kwargs, {"expected_digest": digest})

    def test_unexpected_cli_failure_remains_a_typed_failure_without_exception_content(self):
        output = io.StringIO()
        with (
            patch.object(cli, "_dispatch", side_effect=TypeError("private accidental details")),
            contextlib.redirect_stdout(output),
        ):
            status = cli.main(["--version", "--json"])
        self.assertEqual(status, 12)
        result = json.loads(output.getvalue())
        self.assertEqual(result["error"]["code"], "internal_error")
        self.assertNotIn("private accidental details", output.getvalue())

    def test_closed_stdout_is_handled_for_success_and_exception_results(self):
        class ClosedConsumer(io.StringIO):
            def write(self, text):
                raise BrokenPipeError("fixture: consumer closed the pipe")

        for arguments in (["--version", "--json"], ["unknown-command", "--json"]):
            with self.subTest(arguments=arguments):
                errors = io.StringIO()
                with (
                    contextlib.redirect_stdout(ClosedConsumer()),
                    contextlib.redirect_stderr(errors),
                ):
                    status = cli.main(arguments)
                self.assertEqual(status, 9)
                self.assertEqual(errors.getvalue().count("output consumer closed the stream"), 1)
                self.assertNotIn("Traceback", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
