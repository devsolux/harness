"""Adoption and recovery must preserve user work across real filesystem failures."""

import copy
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.project import promotion
from harness.project.errors import HarnessError
from harness.project.run_config import RunConfig, template
from harness.project.state import StateStore, snapshot_project


class ProjectPromotionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "src").mkdir()
        (self.project / "src/main.py").write_text("print('original source')\n")
        self.skill = ".agents/skills/review/SKILL.md"
        (self.project / self.skill).parent.mkdir(parents=True)
        self.original = {
            "AGENTS.md": "Original instructions.\nUse the review skill.\n",
            self.skill: (
                "---\nname: review\ndescription: Review approved changes.\n---\n"
                "Original review skill.\n"
            ),
        }
        self.proposed = {
            "AGENTS.md": "Run the approved checks twice.\nUse the review skill.\n",
            self.skill: (
                "---\nname: review\ndescription: Review approved changes.\n---\n"
                "Review observed failures.\n"
            ),
        }
        for path, content in self.original.items():
            (self.project / path).write_text(content)
        (self.project / "AGENTS.md").chmod(0o600)
        self.store = StateStore(self.root / "state")
        self.configuration = {
            **template(),
            "editable_paths": ["AGENTS.md", self.skill],
            "input_paths": ["src/main.py"],
            "validation_commands": [["python", "check.py"]],
        }
        self.evidence = {
            "baseline": [self.check_row(1)],
            "candidate": [self.check_row(0)],
            "baseline_run_complete": True,
            "candidate_run_complete": True,
            "provenance": {"kind": "deterministic_checks", "native_host_verified": False},
        }

    def make_run(self, *, tree=None, evidence=None):
        config = RunConfig.parse(self.configuration)
        self.identity = config.identity(
            self.project,
            "Validate the approved instruction change.",
            snapshot_project(
                self.project, [*config.input_paths, *config.editable_paths], files_only=True
            ),
        )
        run_id = self.store.create_run(self.identity, self.original)
        self.store.record_candidate(
            run_id,
            "candidate",
            tree if tree is not None else self.proposed,
            evidence if evidence is not None else self.evidence,
        )
        return run_id, promotion.preview(self.store, run_id, "candidate")

    def check_row(self, returncode):
        return {
            "argv": ["python", "check.py"],
            "returncode": returncode,
            "timed_out": False,
            "samples": [
                {"returncode": returncode, "timed_out": False, "error": ""}
                for _ in range(self.configuration["validation_repetitions"])
            ],
        }

    def assert_files(self, expected):
        for path, content in expected.items():
            self.assertEqual((self.project / path).read_text(), content, path)

    def assert_error(self, code, function, *args, **kwargs):
        with self.assertRaises(HarnessError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def adopt(self, run_id, review):
        return promotion.adopt(self.store, run_id, "candidate", review["digest"])

    def test_eligible_diff_adoption_and_exact_rollback(self):
        run_id, review = self.make_run()
        self.assertTrue(review["eligible"])
        self.assertEqual(len(review["digest"]), 64)
        self.assertIn("-Original instructions.", review["diff"])
        self.assertIn("+Run the approved checks twice.", review["diff"])
        self.assert_files(self.original)
        result = self.adopt(run_id, review)
        self.assertEqual(result["state"], "adopted")
        self.assert_files(self.proposed)
        self.assertEqual((self.project / "AGENTS.md").stat().st_mode & 0o777, 0o600)
        (self.project / "src/main.py").write_text("# unrelated edit after adoption\n")
        restore = promotion.preview_rollback(self.store, result["adoption_id"])
        self.assertIn("+Original instructions.", restore["diff"])
        rolled_back = promotion.rollback(
            self.store, result["adoption_id"], expected_digest=restore["digest"]
        )
        self.assertEqual(rolled_back["state"], "rolled_back")
        self.assert_files(self.original)
        self.assertEqual(
            (self.project / "src/main.py").read_text(), "# unrelated edit after adoption\n"
        )
        self.assertEqual(
            promotion.rollback(self.store, result["adoption_id"])["state"], "rolled_back"
        )

    def test_oversized_unstructured_originals_are_preserved_in_backups_and_rollback(self):
        original = "Original skill prose without candidate metadata.\n" + "x" * (65 * 1024)
        self.original[self.skill] = original
        (self.project / self.skill).write_text(original)
        run_id, review = self.make_run()
        self.assertEqual(self.store.load_run(run_id)["baseline"][self.skill], original)
        result = self.adopt(run_id, review)
        self.assert_files(self.proposed)
        restore = promotion.preview_rollback(self.store, result["adoption_id"])
        restored = promotion.rollback(
            self.store, result["adoption_id"], expected_digest=restore["digest"]
        )
        self.assertEqual(restored["state"], "rolled_back")
        self.assert_files(self.original)

    def test_selection_and_generic_confirmation_never_authorize_adoption(self):
        run_id, review = self.make_run()
        for approval in ("yes", "--yes", "approve", "", "0" * 64, None):
            with self.subTest(approval=approval):
                self.assert_error(
                    "user_declined", promotion.adopt, self.store, run_id, "candidate", approval
                )
        self.assert_files(self.original)
        evidence = copy.deepcopy(self.evidence)
        evidence["baseline"][0] = self.check_row(0)
        self.store.record_candidate(
            run_id, "selected", self.proposed, {**evidence, "eligible": True}
        )
        selected = promotion.preview(self.store, run_id, "selected")
        self.assertFalse(selected["eligible"])
        self.assert_error(
            "candidate_rejected",
            promotion.adopt,
            self.store,
            run_id,
            "selected",
            selected["digest"],
        )

    def test_approval_is_bound_to_one_exact_candidate(self):
        run_id, review = self.make_run()
        changed = {**self.proposed, "AGENTS.md": "A different candidate.\nUse the review skill.\n"}
        self.store.record_candidate(run_id, "other", changed, self.evidence)
        other = promotion.preview(self.store, run_id, "other")
        self.assertNotEqual(review["digest"], other["digest"])
        self.assert_error(
            "user_declined", promotion.adopt, self.store, run_id, "other", review["digest"]
        )
        self.assert_files(self.original)

    def test_runtime_source_change_requires_fresh_evaluation_but_preserves_inspection(self):
        run_id, review = self.make_run()
        with patch("harness.project.run_config.runtime_source_digest", return_value="0" * 64):
            self.assertEqual(self.store.load_run(run_id)["identity"], self.identity)
            self.assertTrue(
                self.store.load_candidate(run_id, "candidate")["validation"]["eligible"]
            )
            stale_review = promotion.preview(self.store, run_id, "candidate")
            self.assertFalse(stale_review["fresh"])
            self.assertFalse(stale_review["eligible"])
            self.assertIn("runtime code changed", stale_review["reason"])
            error = self.assert_error("stale_state", self.adopt, run_id, review)
            self.assertIn("runtime code changed", str(error))
        self.assert_files(self.original)

    def test_runtime_source_change_does_not_revoke_a_retained_restore_transaction(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        with patch("harness.project.run_config.runtime_source_digest", return_value="0" * 64):
            restore = promotion.preview_rollback(self.store, result["adoption_id"])
            restored = promotion.rollback(
                self.store, result["adoption_id"], expected_digest=restore["digest"]
            )
        self.assertEqual(restored["state"], "rolled_back")
        self.assert_files(self.original)

    def test_all_approved_files_must_remain_fresh_without_reading_unapproved_neighbors(self):
        run_id, review = self.make_run()
        added = self.project / "src/new.py"
        added.write_text("# new source\n")
        self.assertTrue(promotion.preview(self.store, run_id, "candidate")["fresh"])
        self.assert_files(self.original)
        (self.project / "src/main.py").write_text("# changed input\n")
        self.assert_error("stale_state", self.adopt, run_id, review)
        self.assertEqual(added.read_text(), "# new source\n")

    def test_original_mode_and_harness_symlink_conflicts_fail_closed(self):
        run_id, review = self.make_run()
        (self.project / "AGENTS.md").chmod(0o644)
        self.assert_error("stale_state", self.adopt, run_id, review)
        (self.project / "AGENTS.md").chmod(0o600)
        outside = self.root / "outside"
        outside.write_text("outside remains untouched\n")
        (self.project / "AGENTS.md").unlink()
        (self.project / "AGENTS.md").symlink_to(outside)
        self.assert_error("integrity_error", self.adopt, run_id, review)
        self.assertEqual(outside.read_text(), "outside remains untouched\n")

    def test_tampered_candidate_after_review_cannot_be_applied(self):
        run_id, review = self.make_run()
        path = self.store.candidate_path(run_id, "candidate") / "tree.json"
        path.chmod(0o600)
        path.write_text('{"AGENTS.md":"unreviewed"}')
        path.chmod(0o400)
        self.assert_error("integrity_error", self.adopt, run_id, review)
        self.assert_files(self.original)

    def test_new_directories_are_restored_without_removing_unrelated_work(self):
        new_skill = ".agents/skills/new-skill/SKILL.md"
        self.configuration["editable_paths"].append(new_skill)
        proposed = {
            **self.proposed,
            "AGENTS.md": self.proposed["AGENTS.md"] + "Use the new-skill skill.\n",
            new_skill: (
                "---\nname: new-skill\ndescription: Check approved changes.\n---\n"
                "A new approved skill.\n"
            ),
        }
        run_id, review = self.make_run(tree=proposed)
        result = self.adopt(run_id, review)
        self.assertEqual((self.project / new_skill).read_text(), proposed[new_skill])
        user_file = (self.project / new_skill).parent / "user-notes.txt"
        user_file.write_text("Keep my notes.\n")
        promotion.rollback(self.store, result["adoption_id"])
        self.assertFalse((self.project / new_skill).exists())
        self.assertEqual(user_file.read_text(), "Keep my notes.\n")
        self.assert_files(self.original)

    def test_new_parent_directories_are_removed_only_when_still_empty(self):
        (self.project / self.skill).unlink()
        (self.project / self.skill).parent.rmdir()
        (self.project / ".agents/skills").rmdir()
        (self.project / ".agents").rmdir()
        self.original.pop(self.skill)
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        self.assertTrue((self.project / self.skill).is_file())
        promotion.rollback(self.store, result["adoption_id"])
        self.assertFalse((self.project / ".agents").exists())
        self.assert_files(self.original)

    def test_deletion_is_backed_up_and_rollback_restores_it(self):
        tree = {"AGENTS.md": self.proposed["AGENTS.md"]}
        run_id, review = self.make_run(tree=tree)
        result = self.adopt(run_id, review)
        self.assertFalse((self.project / self.skill).exists())
        promotion.rollback(self.store, result["adoption_id"])
        self.assert_files(self.original)

    def test_missing_final_newline_remains_visible_in_review(self):
        tree = {**self.original, "AGENTS.md": self.original["AGENTS.md"].rstrip("\n")}
        _, review = self.make_run(tree=tree)
        self.assertIn("\\ No newline at end of file", review["diff"])
        self.assertEqual(len(review["changes"]), 1)

    def test_multi_file_io_failure_compensates_every_completed_write(self):
        run_id, review = self.make_run()
        write = promotion._write_expected

        def fail_second(*args, **kwargs):
            if args[4] == 1 and not kwargs.get("restoring"):
                raise OSError("Injected disk failure")
            return write(*args, **kwargs)

        with patch.object(promotion, "_write_expected", side_effect=fail_second):
            error = self.assert_error("execution_failed", self.adopt, run_id, review)
        self.assertEqual(error.details["state"], "failed_safe")
        self.assert_files(self.original)
        result = self.adopt(run_id, review)
        self.assertEqual(result["state"], "adopted")

    def test_failed_external_preparation_does_not_publish_a_live_transaction(self):
        run_id, review = self.make_run()
        write = self.store._write_bytes

        def fail_staging(path, *args, **kwargs):
            if path.parent.name == "staged":
                raise OSError("Injected preparation disk failure")
            return write(path, *args, **kwargs)

        with patch.object(self.store, "_write_bytes", side_effect=fail_staging):
            error = self.assert_error("execution_failed", self.adopt, run_id, review)
        self.assertEqual(error.details["state"], "failed_safe")
        self.assert_files(self.original)
        self.assertEqual(self.adopt(run_id, review)["state"], "adopted")

    def test_journal_failure_after_a_file_commit_restores_the_original(self):
        run_id, review = self.make_run()
        save = promotion._save_journal
        failed = False

        def fail_progress(store, transaction, journal):
            nonlocal failed
            if not failed and journal["state"] == "applying" and len(journal["applied"]) == 1:
                failed = True
                raise OSError("Injected journal fsync failure")
            return save(store, transaction, journal)

        with patch.object(promotion, "_save_journal", side_effect=fail_progress):
            error = self.assert_error("execution_failed", self.adopt, run_id, review)
        self.assertEqual(error.details["state"], "failed_safe")
        self.assert_files(self.original)

    def test_mid_transaction_source_edit_aborts_and_is_retained(self):
        run_id, review = self.make_run()
        write = promotion._write_expected

        def edit_source(*args, **kwargs):
            result = write(*args, **kwargs)
            if args[4] == 0 and not kwargs.get("restoring"):
                (self.project / "src/main.py").write_text("# user's concurrent source edit\n")
            return result

        with patch.object(promotion, "_write_expected", side_effect=edit_source):
            error = self.assert_error("stale_state", self.adopt, run_id, review)
        self.assertEqual(error.details["state"], "failed_safe")
        self.assert_files(self.original)
        self.assertEqual(
            (self.project / "src/main.py").read_text(), "# user's concurrent source edit\n"
        )

    def test_mid_transaction_instruction_edit_requires_conflict_resolution(self):
        run_id, review = self.make_run()
        write = promotion._write_expected
        second_path = review["changes"][1]["path"]

        def edit_second(*args, **kwargs):
            result = write(*args, **kwargs)
            if args[4] == 0 and not kwargs.get("restoring"):
                (self.project / second_path).write_text("User edit must survive.\n")
            return result

        with patch.object(promotion, "_write_expected", side_effect=edit_second):
            error = self.assert_error("stale_state", self.adopt, run_id, review)
        adoption_id = error.details["adoption_id"]
        self.assertEqual(error.details["state"], "recovery_required")
        self.assertEqual((self.project / second_path).read_text(), "User edit must survive.\n")
        first_path = review["changes"][0]["path"]
        self.assertEqual((self.project / first_path).read_text(), self.original[first_path])
        self.assert_error("conflict", promotion.recover, self.store, adoption_id)
        (self.project / second_path).write_text(self.original[second_path])
        self.assertEqual(promotion.recover(self.store, adoption_id)["state"], "failed_safe")

    def test_partial_failure_never_compensates_a_subsequently_edited_file(self):
        run_id, review = self.make_run()
        write = promotion._write_expected
        first_path = review["changes"][0]["path"]

        def modify_then_fail(*args, **kwargs):
            if args[4] == 1 and not kwargs.get("restoring"):
                (self.project / first_path).write_text("User replaced the adopted content.\n")
                raise OSError("Injected disk failure")
            return write(*args, **kwargs)

        with patch.object(promotion, "_write_expected", side_effect=modify_then_fail):
            error = self.assert_error("execution_failed", self.adopt, run_id, review)
        self.assertEqual(error.details["state"], "recovery_required")
        self.assertEqual(
            (self.project / first_path).read_text(), "User replaced the adopted content.\n"
        )

    def test_rollback_conflict_is_checked_before_any_restore(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        (self.project / "AGENTS.md").write_text("Later user instructions.\n")
        self.assert_error("conflict", promotion.rollback, self.store, result["adoption_id"])
        self.assertEqual((self.project / "AGENTS.md").read_text(), "Later user instructions.\n")
        self.assertEqual((self.project / self.skill).read_text(), self.proposed[self.skill])

    def test_restore_approval_expires_when_a_destination_changes(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        restore = promotion.preview_rollback(self.store, result["adoption_id"])
        (self.project / "AGENTS.md").write_text("User edit after review.\n")
        self.assert_error(
            "user_declined",
            promotion.rollback,
            self.store,
            result["adoption_id"],
            expected_digest=restore["digest"],
        )
        self.assertEqual((self.project / "AGENTS.md").read_text(), "User edit after review.\n")

    def test_rollback_authority_survives_corrupted_or_removed_experimental_evidence(self):
        for action in ("corrupt", "remove"):
            with self.subTest(action=action):
                run_id, review = self.make_run()
                result = self.adopt(run_id, review)
                path = self.store.candidate_path(run_id, "candidate") / "evidence.json"
                if action == "corrupt":
                    path.chmod(0o600)
                    path.write_text("corrupted experimental evidence")
                else:
                    path.unlink()
                restore = promotion.preview_rollback(self.store, result["adoption_id"])
                restored = promotion.rollback(
                    self.store, result["adoption_id"], expected_digest=restore["digest"]
                )
                self.assertEqual(restored["state"], "rolled_back")
                self.assert_files(self.original)

    def test_signed_receipt_and_backups_restore_after_run_evidence_is_deleted(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        # Only a disposable test run is removed; live-project content is preserved.
        shutil.rmtree(self.store.run_path(run_id))
        restore = promotion.preview_rollback(self.store, result["adoption_id"])
        restored = promotion.rollback(
            self.store, result["adoption_id"], expected_digest=restore["digest"]
        )
        self.assertEqual(restored["state"], "rolled_back")
        self.assert_files(self.original)

    def test_interrupted_adoption_is_recovered_from_journal_not_applied_list(self):
        run_id, review = self.make_run()
        write = promotion._write_expected

        def crash_after_write(*args, **kwargs):
            result = write(*args, **kwargs)
            if args[4] == 0 and not kwargs.get("restoring"):
                raise SystemExit("Simulated process death before progress was saved")
            return result

        with patch.object(promotion, "_write_expected", side_effect=crash_after_write):
            with self.assertRaises(SystemExit):
                self.adopt(run_id, review)
        adoptions = self.store.project_path(self.store.project_id(self.project)) / "adoptions"
        adoption_id = next(path.name for path in adoptions.iterdir() if path.name.startswith("a-"))
        self.assert_error("conflict", self.adopt, run_id, review)
        (self.store.candidate_path(run_id, "candidate") / "evidence.json").unlink()
        restore = promotion.preview_rollback(self.store, adoption_id)
        result = promotion.recover(self.store, adoption_id, expected_digest=restore["digest"])
        self.assertEqual(result["state"], "failed_safe")
        self.assert_files(self.original)

    def test_recovery_finishes_interrupted_new_file_link_commit(self):
        (self.project / self.skill).unlink()
        self.original.pop(self.skill)
        run_id, review = self.make_run()
        write = promotion._write_expected

        def crash_after_new_file(*args, **kwargs):
            result = write(*args, **kwargs)
            if args[4] == 0 and not kwargs.get("restoring"):
                transaction = args[1]
                target = self.project / self.skill
                temporary = target.with_name(f".harness-{transaction['adoption_id']}-0.tmp")
                os.link(target, temporary)
                raise SystemExit("Simulated death between link and temporary unlink")
            return result

        with patch.object(promotion, "_write_expected", side_effect=crash_after_new_file):
            with self.assertRaises(SystemExit):
                self.adopt(run_id, review)
        adoptions = self.store.project_path(self.store.project_id(self.project)) / "adoptions"
        adoption_id = next(path.name for path in adoptions.iterdir() if path.name.startswith("a-"))
        result = promotion.recover(self.store, adoption_id)
        self.assertEqual(result["state"], "failed_safe")
        self.assertFalse((self.project / self.skill).exists())
        self.assertEqual(list((self.project / self.skill).parent.glob(".harness-*.tmp")), [])

    def test_interrupted_rollback_retains_its_restore_intent_during_recovery(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        write = promotion._write_expected

        def fail_one_restore(*args, **kwargs):
            if args[4] == 0 and kwargs.get("restoring"):
                raise OSError("Injected restore failure")
            return write(*args, **kwargs)

        with patch.object(promotion, "_write_expected", side_effect=fail_one_restore):
            self.assert_error("conflict", promotion.rollback, self.store, result["adoption_id"])
        self.assertEqual(
            promotion.recover(self.store, result["adoption_id"])["state"], "rolled_back"
        )
        self.assert_files(self.original)

    def test_unknown_transaction_state_and_tampered_backups_are_rejected(self):
        run_id, review = self.make_run()
        result = self.adopt(run_id, review)
        directory = self.store.adoption_path(result["adoption_id"])
        journal = self.store._read_record(directory / "journal.json")
        journal["state"] = "automatic_approval"
        self.store._write_record(directory / "journal.json", journal, replace=True)
        self.assert_error("integrity_error", promotion.rollback, self.store, result["adoption_id"])
        journal["state"] = "adopted"
        self.store._write_record(directory / "journal.json", journal, replace=True)
        backup = directory / "backups/0.bin"
        backup.chmod(0o600)
        backup.write_bytes(b"tampered backup")
        backup.chmod(0o400)
        self.assert_error("integrity_error", promotion.rollback, self.store, result["adoption_id"])
        self.assert_files(self.proposed)


if __name__ == "__main__":
    unittest.main()
