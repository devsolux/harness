"""Restricted product surfaces must remain strict at the shared tree seam."""

import tempfile
import unittest
from pathlib import Path

from harness.core import prompts, tree
from harness.core.spec import BenchPrompts
from harness.project.project_adapter import ProjectSubstrate


class SurfaceSecurityTests(unittest.TestCase):
    def test_host_surfaces_reject_executables_and_privilege_configuration(self):
        for host, instruction, folder in (
            ("codex", "AGENTS.md", ".agents"),
            ("claude", "CLAUDE.md", ".claude"),
        ):
            surface = ProjectSubstrate(host).surface()
            self.assertTrue(tree.is_allowed(surface, instruction))
            self.assertTrue(tree.is_allowed(surface, f"{folder}/skills/test/SKILL.md"))
            for relative in (
                "scripts/exploit.py",
                "sub_agents/worker/AGENT.md",
                ".codex/hooks.json",
                ".claude/settings.json",
                f"{folder}/skills/test/scripts/exploit.py",
            ):
                self.assertFalse(tree.is_allowed(surface, relative))
                with self.assertRaises(ValueError):
                    tree.validate(surface, {instruction: "Instructions", relative: "bad"})

    def test_write_rejects_entire_invalid_tree_before_touching_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "AGENTS.md"
            original.write_text("Original")
            with self.assertRaises(ValueError):
                tree.write_tree(
                    ProjectSubstrate("codex").surface(),
                    {"AGENTS.md": "Changed", "../outside": "bad"},
                    root,
                )
            self.assertEqual(original.read_text(), "Original")

    def test_shared_reader_does_not_follow_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.write_text("Private")
            folder = root / "candidate"
            folder.mkdir()
            (folder / "AGENTS.md").symlink_to(outside)
            with self.assertRaises(ValueError):
                tree.read_tree(ProjectSubstrate("codex").surface(), folder)

    def test_each_native_surface_has_a_restricted_core_prompt(self):
        for host in ("codex", "claude"):
            value = prompts.propose(
                BenchPrompts(work="maintain approved source files"),
                "INV",
                ProjectSubstrate(host).surface(),
                k=1,
                index=1,
            )
            self.assertIn("APPROVED PROJECT HARNESS", value)
            self.assertIn("Policy, budgets, tests", value)
            self.assertNotIn(".codex/hooks.json", value)
            self.assertNotIn("scripts/<name>.py", value)


if __name__ == "__main__":
    unittest.main()
