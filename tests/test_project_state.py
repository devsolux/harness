"""Behavioral regressions for private state, scope, and evidence identity."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project.errors import HarnessError
from harness.project.run_config import (
    MAX_BASELINE_HARNESS_BYTES,
    MAX_FILE_BYTES,
    MAX_HARNESS_BYTES,
    RunConfig,
    template,
)
from harness.project.state import (
    MAX_SAMPLE_OUTPUT_BYTES,
    StateStore,
    canonical_json,
    digest,
    evaluate_evidence,
    open_directory,
    read_file_at,
    snapshot_project,
    valid_relpath,
)


class ProjectStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "AGENTS.md").write_text("Use the approved checks.\n")
        (self.project / "src").mkdir()
        (self.project / "src" / "main.py").write_text("print('fixture')\n")
        self.store = StateStore(self.root / "state")
        configuration = {
            **template(),
            "editable_paths": ["AGENTS.md"],
            "input_paths": ["src/main.py"],
            "validation_commands": [["python", "check.py"]],
        }
        self.config = RunConfig.parse(configuration)
        self.task = "Validate the approved instruction change."
        self.identity = self.config.identity(
            self.project,
            self.task,
            snapshot_project(self.project, ["src/main.py", "AGENTS.md"], files_only=True),
        )
        self.baseline = {"AGENTS.md": (self.project / "AGENTS.md").read_text()}
        self.evidence = {
            "baseline": [self.check_row(["python", "check.py"], 1)],
            "candidate": [self.check_row(["python", "check.py"], 0)],
            "baseline_run_complete": True,
            "candidate_run_complete": True,
            "provenance": {"kind": "deterministic_checks", "native_host_verified": False},
        }

    def make_run(self):
        return self.store.create_run(self.identity, self.baseline)

    def check_row(self, argv, returncode):
        return {
            "argv": argv,
            "returncode": returncode,
            "timed_out": False,
            "samples": [
                {"returncode": returncode, "timed_out": False, "error": ""}
                for _ in range(self.config.validation_repetitions)
            ],
        }

    def approve_skill(self):
        skill = ".agents/skills/review/SKILL.md"
        self.config = RunConfig.parse(
            {**self.config.to_dict(), "editable_paths": ["AGENTS.md", skill]}
        )
        self.identity = self.config.identity(
            self.project,
            self.task,
            snapshot_project(
                self.project,
                [*self.config.input_paths, *self.config.editable_paths],
                files_only=True,
            ),
        )
        return skill

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(HarnessError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_run_manifest_roundtrip_and_private_permissions(self):
        run_id = self.make_run()
        manifest = self.store.load_run(run_id)
        self.assertEqual(manifest["identity"], self.identity)
        self.assertEqual(manifest["baseline"], self.baseline)
        self.assertIn("src/main.py", manifest["snapshot"])
        self.assertEqual(self.store.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            (self.store.run_path(run_id) / "manifest.json").stat().st_mode & 0o777, 0o400
        )
        self.assertEqual((self.store.root / ".integrity-key").stat().st_mode & 0o777, 0o600)
        self.assertFalse(hasattr(self.store, "resume"))
        self.assertEqual(self.store.candidate_ids(run_id), [])

    def test_ids_cannot_escape_their_project_namespace(self):
        for value in ("../outside", "/tmp/run", "r-" + "0" * 16 + "-../bad", "", None):
            with self.subTest(value=value):
                self.assert_error("invalid_request", self.store.run_path, value)
                self.assert_error("invalid_request", self.store.adoption_path, value)
        run_id = self.make_run()
        for value in ("../candidate", "candidate/file", "candidate.json", "", None):
            self.assert_error("invalid_request", self.store.candidate_path, run_id, value)

    def test_relative_paths_are_rejected_instead_of_normalized(self):
        for value in (
            "../escape",
            "a/../b",
            "/absolute",
            "a//b",
            "./a",
            "a/./b",
            "a\\b",
            "a:b",
            " file",
            "file\n",
            "a/",
            ".git/config",
            "a\0b",
            None,
        ):
            with self.subTest(value=value):
                self.assert_error("invalid_request", valid_relpath, value)
        self.assertEqual(
            valid_relpath(".agents/skills/review/SKILL.md"), ".agents/skills/review/SKILL.md"
        )

    def test_directory_membership_and_file_modes_are_part_of_snapshot(self):
        before = snapshot_project(self.project, ["src", "missing.md"])
        (self.project / "src" / "other.py").write_text("# added\n")
        after = snapshot_project(self.project, ["src", "missing.md"])
        self.assertNotEqual(before["src"]["sha256"], after["src"]["sha256"])
        self.assertFalse(before["missing.md"]["exists"])
        (self.project / "src" / "main.py").chmod(0o600)
        changed = snapshot_project(self.project, ["src"])
        self.assertNotEqual(after["src/main.py"]["mode"], changed["src/main.py"]["mode"])

    def test_exact_file_scope_never_lists_a_directory_or_reads_its_children(self):
        hidden = self.project / "declared-file"
        hidden.mkdir()
        (hidden / ".env").write_text("PRIVATE_FIXTURE=not-authorized\n")
        with patch(
            "harness.project.state.os.listdir",
            side_effect=AssertionError("Directory was traversed"),
        ):
            self.assert_error(
                "integrity_error",
                snapshot_project,
                self.project,
                ["declared-file"],
                files_only=True,
            )
        run_id = self.make_run()
        self.assertEqual(set(self.store.load_run(run_id)["snapshot"]), {"src/main.py", "AGENTS.md"})

    def test_read_limit_is_enforced_before_reading_an_oversized_file(self):
        descriptor = open_directory(self.project)
        try:
            with patch(
                "harness.project.state.os.read",
                side_effect=AssertionError("Oversized file was read"),
            ):
                self.assert_error("integrity_error", read_file_at, descriptor, "AGENTS.md", limit=4)
        finally:
            os.close(descriptor)

    def test_product_snapshot_rejects_an_oversized_file_before_reading_content(self):
        with (self.project / "oversized.py").open("wb") as handle:
            handle.truncate(MAX_FILE_BYTES + 1)
        with patch(
            "harness.project.state.os.read",
            side_effect=AssertionError("Oversized source file was read"),
        ):
            self.assert_error(
                "integrity_error",
                snapshot_project,
                self.project,
                ["oversized.py"],
                files_only=True,
            )

    def test_product_snapshot_bounds_total_reads_and_allows_empty_files_at_the_limit(self):
        (self.project / "a.txt").write_bytes(b"abc")
        (self.project / "b.txt").write_bytes(b"def")
        (self.project / "c.txt").write_bytes(b"")
        second_inode = (self.project / "b.txt").stat().st_ino
        read = os.read

        def reject_excess_read(descriptor, count):
            if os.fstat(descriptor).st_ino == second_inode:
                self.fail("Source bytes exceeding the aggregate limit were read")
            return read(descriptor, count)

        with (
            patch("harness.project.run_config.MAX_SOURCE_BYTES", 5),
            patch("harness.project.state.os.read", side_effect=reject_excess_read),
        ):
            self.assert_error(
                "integrity_error",
                snapshot_project,
                self.project,
                ["a.txt", "b.txt"],
                files_only=True,
            )
        with patch("harness.project.run_config.MAX_SOURCE_BYTES", 6):
            snapshot = snapshot_project(self.project, ["a.txt", "b.txt", "c.txt"], files_only=True)
        self.assertTrue(snapshot["c.txt"]["exists"])

    def test_symlink_and_hardlink_inputs_fail_closed(self):
        outside = self.root / "outside.txt"
        outside.write_text("outside project\n")
        (self.project / "src" / "linked.txt").symlink_to(outside)
        self.assert_error("integrity_error", snapshot_project, self.project, ["src"])
        (self.project / "src" / "linked.txt").unlink()
        os.link(outside, self.project / "src" / "linked.txt")
        self.assert_error("integrity_error", snapshot_project, self.project, ["src"])

    def test_symlink_parent_cannot_be_followed(self):
        (self.project / "linked").symlink_to(self.root, target_is_directory=True)
        self.assert_error("integrity_error", snapshot_project, self.project, ["linked/outside.txt"])

    def test_state_must_be_private_and_external(self):
        self.assert_error(
            "invalid_request",
            StateStore(self.project / "state").create_run,
            self.identity,
            self.baseline,
        )
        unsafe = self.root / "unsafe-state"
        unsafe.mkdir(mode=0o755)
        self.assert_error(
            "integrity_error", StateStore(unsafe).create_run, self.identity, self.baseline
        )
        self.assertEqual(unsafe.stat().st_mode & 0o777, 0o755)
        target = self.root / "target-state"
        target.mkdir(mode=0o700)
        alias = self.root / "state-link"
        alias.symlink_to(target, target_is_directory=True)
        self.assert_error(
            "integrity_error", StateStore(alias).create_run, self.identity, self.baseline
        )

    def test_baseline_and_optional_snapshot_must_match_project(self):
        self.assert_error(
            "stale_state", self.store.create_run, self.identity, {"AGENTS.md": "wrong\n"}
        )
        captured = snapshot_project(self.project, ["src/main.py", "AGENTS.md"], files_only=True)
        (self.project / "src/main.py").write_text("# edited\n")
        self.assert_error(
            "stale_state", self.store.create_run, self.identity, self.baseline, captured
        )

    def test_unknown_identity_schema_and_executable_surfaces_are_rejected(self):
        for field, value in (("schema_version", 99), ("runtime_version", "0.1.0")):
            invalid = {**self.identity, field: value}
            self.assert_error("integrity_error", self.store.create_run, invalid, self.baseline)
        invalid = {**self.identity, "editable_paths": ["scripts/run.py"]}
        self.assert_error("invalid_request", self.store.create_run, invalid, {})
        (self.project / "AGENTS.md").chmod(0o755)
        self.assert_error("stale_state", self.store.create_run, self.identity, self.baseline)

    def test_fresh_identity_requires_every_canonical_field_and_rejects_unknown_fields(self):
        for field in self.identity:
            with self.subTest(missing=field):
                invalid = copy.deepcopy(self.identity)
                del invalid[field]
                self.assert_error("integrity_error", self.store.create_run, invalid, self.baseline)
                self.assert_error("integrity_error", evaluate_evidence, invalid, self.evidence)
        self.assert_error(
            "integrity_error",
            self.store.create_run,
            {**self.identity, "unknown_field": "allowed"},
            self.baseline,
        )

    def test_identity_uses_the_public_configuration_bounds_and_execution_policy(self):
        for field, value in (
            ("k", 5),
            ("budget", {"max_wall_seconds": 30, "max_model_calls": 0}),
            ("validation_repetitions", 1),
            ("input_paths", []),
            ("input_paths", [".env"]),
            ("validation_commands", [["check", str(i)] for i in range(21)]),
        ):
            with self.subTest(field=field, value=value):
                self.assert_error(
                    "invalid_request",
                    self.store.create_run,
                    {**self.identity, field: value},
                    self.baseline,
                )
        for field, value in (
            ("plugin_version", "0.1.0"),
            ("runtime_source_sha256", "missing-source-binding"),
            ("project_revision", "missing-project-binding"),
            ("engine_version", "2"),
            ("input_scope", "directories"),
            ("sandbox_policy", "offline-checks"),
            ("model_execution", "enabled"),
            ("experience_snapshot", "shared-experience"),
            ("task_id", "task-" + "0" * 16),
            ("task", "Changed without rebinding its task ID."),
        ):
            with self.subTest(field=field):
                self.assert_error(
                    "integrity_error",
                    self.store.create_run,
                    {**self.identity, field: value},
                    self.baseline,
                )

    def test_snapshot_revision_is_verified_on_create_and_load(self):
        invalid = {**self.identity, "project_revision": "0" * 64}
        self.assert_error("integrity_error", self.store.create_run, invalid, self.baseline)
        run_id = self.make_run()
        manifest = self.store.load_run(run_id)
        manifest["snapshot"]["src/main.py"]["sha256"] = "0" * 64
        # A test-only re-seal isolates structural validation from HMAC verification.
        self.store._write_record(
            self.store.run_path(run_id) / "manifest.json", manifest, replace=True
        )
        self.assert_error("integrity_error", self.store.load_run, run_id)

    def test_unicode_input_paths_use_the_same_snapshot_revision_as_configuration(self):
        relative = "src/na\u00efve.py"
        (self.project / "src/main.py").rename(self.project / relative)
        config = RunConfig.parse({**self.config.to_dict(), "input_paths": [relative]})
        snapshot = snapshot_project(self.project, [relative, "AGENTS.md"], files_only=True)
        identity = config.identity(self.project, self.task, snapshot)
        run_id = self.store.create_run(identity, self.baseline, snapshot)
        self.assertEqual(self.store.load_run(run_id)["snapshot"], snapshot)

    def test_product_runs_reject_missing_inputs_and_never_expand_declared_directories(self):
        config = RunConfig.parse({**self.config.to_dict(), "input_paths": ["src/missing.py"]})
        snapshot = snapshot_project(self.project, ["src/missing.py", "AGENTS.md"], files_only=True)
        identity = config.identity(self.project, self.task, snapshot)
        self.assert_error("integrity_error", self.store.create_run, identity, self.baseline)
        identity = {**self.identity, "input_paths": ["src"]}
        with patch(
            "harness.project.state.os.listdir",
            side_effect=AssertionError("Product input directory was traversed"),
        ):
            self.assert_error("integrity_error", self.store.create_run, identity, self.baseline)

    def test_manifest_tampering_is_detected(self):
        run_id = self.make_run()
        path = self.store.run_path(run_id) / "manifest.json"
        record = json.loads(path.read_text())
        record["payload"]["identity"]["task"] = "Replace someone else's project"
        path.chmod(0o600)
        path.write_text(json.dumps(record))
        path.chmod(0o400)
        self.assert_error("integrity_error", self.store.load_run, run_id)

    def test_duplicate_json_keys_are_rejected(self):
        run_id = self.make_run()
        path = self.store.run_path(run_id) / "manifest.json"
        content = path.read_text().replace(
            '"schema_version":1', '"schema_version":1,"schema_version":1', 1
        )
        path.chmod(0o600)
        path.write_text(content)
        path.chmod(0o400)
        self.assert_error("integrity_error", self.store.load_run, run_id)

    def test_candidate_and_evidence_are_immutable_and_verified(self):
        run_id = self.make_run()
        candidate = self.store.record_candidate(
            run_id, "candidate", {"AGENTS.md": "Run the checks twice.\n"}, self.evidence
        )
        self.assertTrue(candidate["validation"]["eligible"])
        self.assertEqual(self.store.candidate_ids(run_id), ["candidate"])
        self.assert_error(
            "conflict",
            self.store.record_candidate,
            run_id,
            "candidate",
            self.baseline,
            self.evidence,
        )
        evidence = self.store.candidate_path(run_id, "candidate") / "evidence.json"
        evidence.chmod(0o600)
        evidence.write_text("{}")
        evidence.chmod(0o400)
        self.assert_error("integrity_error", self.store.load_candidate, run_id, "candidate")

    def test_candidate_recording_enforces_shared_size_structure_and_executable_surface_rules(self):
        skill = self.approve_skill()
        run_id = self.make_run()
        for label, tree in (
            ("empty", {}),
            ("oversized", {"AGENTS.md": "x" * (MAX_HARNESS_BYTES + 1)}),
            ("script", {"AGENTS.md": "Run checks.\n", "scripts/run.py": "print('unsafe')\n"}),
            ("malformed", {"AGENTS.md": "Use review.\n", skill: "Missing skill metadata.\n"}),
            (
                "untriggered",
                {
                    "AGENTS.md": "Run checks.\n",
                    skill: "---\nname: review\ndescription: Check changes.\n---\nDo the work.\n",
                },
            ),
        ):
            with self.subTest(label=label):
                self.assert_error(
                    "candidate_rejected",
                    self.store.record_candidate,
                    run_id,
                    label,
                    tree,
                    self.evidence,
                )
        self.assertEqual(self.store.candidate_ids(run_id), [])

    def test_candidate_total_limit_applies_across_files_and_is_rechecked_on_load(self):
        skill = self.approve_skill()
        run_id = self.make_run()
        instruction = "Use review.\n"
        header = "---\nname: review\ndescription: Check changes.\n---\n"
        body = "x" * (MAX_HARNESS_BYTES - len(instruction.encode()) - len(header.encode()))
        tree = {"AGENTS.md": instruction, skill: header + body}
        self.store.record_candidate(run_id, "bounded", tree, self.evidence)
        self.assertTrue(self.store.load_candidate(run_id, "bounded")["validation"]["eligible"])
        self.assert_error(
            "candidate_rejected",
            self.store.record_candidate,
            run_id,
            "overflow",
            {**tree, skill: tree[skill] + "x"},
            self.evidence,
        )
        directory = self.store.candidate_path(run_id, "bounded")
        metadata = self.store._read_record(directory / "candidate.json")
        tree[skill] = "Missing required skill metadata.\n"
        metadata["tree_digest"] = digest(tree)
        # Re-seal only in this disposable fixture to exercise structural load checks.
        self.store._write_bytes(directory / "tree.json", canonical_json(tree) + b"\n", replace=True)
        self.store._write_record(directory / "candidate.json", metadata, replace=True)
        self.assert_error("candidate_rejected", self.store.load_candidate, run_id, "bounded")

    def test_baseline_can_be_empty_but_its_total_instruction_bytes_are_bounded(self):
        skill = self.approve_skill()
        self.assert_error(
            "candidate_rejected",
            self.store.create_run,
            self.identity,
            {"AGENTS.md": "x" * MAX_BASELINE_HARNESS_BYTES, skill: "x"},
        )
        (self.project / "AGENTS.md").unlink()
        self.identity = self.config.identity(
            self.project,
            self.task,
            snapshot_project(
                self.project,
                [*self.config.input_paths, *self.config.editable_paths],
                files_only=True,
            ),
        )
        run_id = self.store.create_run(self.identity, {})
        self.assertEqual(self.store.load_run(run_id)["baseline"], {})

    def test_artifact_content_and_paths_are_bound_to_evidence(self):
        run_id = self.make_run()
        artifact_digest = self.store.write_artifact(
            run_id, "observed/checks.json", b'{"observed":true}\n'
        )
        evidence = {**self.evidence, "artifacts": {"observed/checks.json": artifact_digest}}
        self.store.record_candidate(
            run_id, "candidate", {"AGENTS.md": "Run the checks twice.\n"}, evidence
        )
        self.assert_error(
            "conflict", self.store.write_artifact, run_id, "observed/checks.json", b"replacement"
        )
        self.assert_error(
            "invalid_request", self.store.write_artifact, run_id, "../outside", b"bad"
        )
        self.assert_error(
            "invalid_request", self.store.write_artifact, run_id, "manifest.json", b"bad"
        )
        artifact = self.store.run_path(run_id) / "observed/checks.json"
        artifact.chmod(0o600)
        artifact.write_bytes(b"tampered")
        artifact.chmod(0o400)
        self.assert_error("integrity_error", self.store.load_candidate, run_id, "candidate")

    def test_selected_and_self_reported_eligibility_do_not_grant_adoption(self):
        run_id = self.make_run()
        evidence = copy.deepcopy(self.evidence)
        evidence.update(eligible=True, comparison="improved", reason="The model approves this.")
        evidence["baseline"][0] = self.check_row(["python", "check.py"], 0)
        candidate = self.store.record_candidate(
            run_id, "selected", {"AGENTS.md": "Changed.\n"}, evidence
        )
        self.assertFalse(candidate["validation"]["eligible"])
        self.assertEqual(candidate["validation"]["comparison"], "unchanged")
        no_changes = self.store.record_candidate(run_id, "same", self.baseline, self.evidence)
        self.assertFalse(no_changes["validation"]["eligible"])

    def test_missing_mismatched_or_incomplete_evidence_fails_closed(self):
        for mutate in (
            lambda item: item["candidate"].clear(),
            lambda item: item["candidate"][0].update(argv=["different", "command"]),
            lambda item: item["candidate"][0].update(returncode=True),
            lambda item: item.update(candidate_run_complete="true"),
            lambda item: item.update(baseline_run_complete="true"),
            lambda item: item.pop("baseline_run_complete"),
            lambda item: item.pop("candidate_run_complete"),
            lambda item: item["candidate"][0].pop("samples"),
            lambda item: item["baseline"][0]["samples"].pop(),
        ):
            evidence = copy.deepcopy(self.evidence)
            mutate(evidence)
            self.assert_error("candidate_rejected", evaluate_evidence, self.identity, evidence)
        evidence = {**self.evidence, "candidate_run_complete": False, "eligible": True}
        self.assertEqual(evaluate_evidence(self.identity, evidence)["comparison"], "indeterminate")
        evidence = {**self.evidence, "baseline_run_complete": False, "eligible": True}
        self.assertEqual(evaluate_evidence(self.identity, evidence)["comparison"], "indeterminate")

    def test_regression_cannot_be_hidden_by_another_improved_check(self):
        identity = {**self.identity, "validation_commands": [["first"], ["second"]]}
        evidence = {
            "baseline": [
                self.check_row(["first"], 0),
                self.check_row(["second"], 1),
            ],
            "candidate": [
                self.check_row(["first"], 1),
                self.check_row(["second"], 0),
            ],
            "baseline_run_complete": True,
            "candidate_run_complete": True,
        }
        self.assertEqual(evaluate_evidence(identity, evidence)["comparison"], "regressed")

    def test_repeated_samples_are_required_consistent_and_not_variable(self):
        identity = self.identity
        missing = copy.deepcopy(self.evidence)
        del missing["candidate"][0]["samples"]
        self.assert_error("candidate_rejected", evaluate_evidence, identity, missing)
        evidence = copy.deepcopy(self.evidence)
        self.assertTrue(evaluate_evidence(identity, evidence)["eligible"])
        evidence["baseline"][0]["samples"][1]["returncode"] = 0
        self.assertEqual(evaluate_evidence(identity, evidence)["comparison"], "indeterminate")
        evidence["candidate"][0]["samples"][0]["returncode"] = 1
        self.assert_error("candidate_rejected", evaluate_evidence, identity, evidence)

    def test_a_later_interrupted_sample_cannot_be_masked_by_an_earlier_failure(self):
        identity = {**self.identity, "validation_repetitions": 2}
        evidence = copy.deepcopy(self.evidence)
        evidence["baseline"][0]["samples"] = [
            {"returncode": 1, "timed_out": False},
            {"returncode": -9, "timed_out": False},
        ]
        evidence["candidate"][0]["samples"] = [
            {"returncode": 0, "timed_out": False},
            {"returncode": 0, "timed_out": False},
        ]
        result = evaluate_evidence(identity, evidence)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["comparison"], "indeterminate")

    def excerpt_evidence(self):
        evidence = copy.deepcopy(self.evidence)
        for label in ("baseline", "candidate"):
            row = evidence[label][0]
            row["samples"] = [
                {
                    "returncode": row["returncode"],
                    "timed_out": False,
                    "stdout": "Retained output.\n",
                    "stderr": "",
                    "output_excerpt_limit_bytes": MAX_SAMPLE_OUTPUT_BYTES,
                    "stdout_truncated": True,
                    "stderr_truncated": False,
                }
                for _ in range(self.config.validation_repetitions)
            ]
        return evidence

    def test_display_excerpt_truncation_does_not_change_observed_exit_evidence(self):
        evidence = self.excerpt_evidence()
        result = evaluate_evidence(self.identity, evidence)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["comparison"], "improved")
        evidence["candidate"][0]["error"] = "output_limit"
        evidence["candidate"][0]["samples"][0]["error"] = "output_limit"
        result = evaluate_evidence(self.identity, evidence)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["comparison"], "indeterminate")

    def test_output_excerpt_metadata_is_complete_and_strictly_typed(self):
        mutations = (
            lambda sample: sample.pop("stdout_truncated"),
            lambda sample: sample.pop("output_excerpt_limit_bytes"),
            lambda sample: sample.update(output_excerpt_limit_bytes=32768),
            lambda sample: sample.update(output_excerpt_limit_bytes=16384.0),
            lambda sample: sample.update(output_excerpt_limit_bytes=True),
            lambda sample: sample.update(stdout_truncated=1),
            lambda sample: sample.update(stderr_truncated="false"),
            lambda sample: sample.update(stdout=None),
            lambda sample: sample.pop("stderr"),
        )
        for mutate in mutations:
            evidence = self.excerpt_evidence()
            mutate(evidence["candidate"][0]["samples"][0])
            self.assert_error("candidate_rejected", evaluate_evidence, self.identity, evidence)

    def test_output_excerpt_limit_counts_utf8_bytes_for_each_stream(self):
        for stream in ("stdout", "stderr"):
            with self.subTest(stream=stream):
                evidence = self.excerpt_evidence()
                sample = evidence["candidate"][0]["samples"][0]
                sample[stream] = "\U0001f642" * 2048
                self.assertTrue(evaluate_evidence(self.identity, evidence)["eligible"])
                sample[stream] += "\U0001f642"
                self.assert_error("candidate_rejected", evaluate_evidence, self.identity, evidence)
                sample[stream] = "\ud800"
                self.assert_error("candidate_rejected", evaluate_evidence, self.identity, evidence)

    def test_concurrent_harness_transactions_do_not_share_a_lock(self):
        self.make_run()
        project_id = self.store.project_id(self.project)
        with self.store.lock_project(project_id):
            with self.assertRaises(HarnessError) as caught:
                with self.store.lock_project(project_id):
                    self.fail("Second lock unexpectedly succeeded")
            self.assertEqual(caught.exception.code, "conflict")


if __name__ == "__main__":
    unittest.main()
