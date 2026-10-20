"""make check's documented-route parser: every shell block counts, wherever it stands.

Pairing code fences in order once let a ```text block shift the pairs, so the shell
blocks after it, and the commands in them, went unchecked.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_skill  # noqa: E402


class ShellBlockTests(unittest.TestCase):
    def test_a_text_block_does_not_hide_the_shell_block_after_it(self):
        text = "```text\nharness diagram\n```\n\nProse.\n\n```bash\nharness doctor --json\n```\n"
        self.assertEqual(validate_skill.shell_blocks(text), ["harness doctor --json\n"])

    def test_shell_languages_and_plain_fences_count_others_do_not(self):
        text = "".join(
            f"```{language}\n{language or 'plain'}\n```\n"
            for language in ("bash", "sh", "console", "", "json", "python", "text")
        )
        self.assertEqual(
            validate_skill.shell_blocks(text), ["bash\n", "sh\n", "console\n", "plain\n"]
        )

    def test_every_readme_with_a_diagram_still_has_its_commands_checked(self):
        # The clean source copy the tests run in holds only the English project README;
        # make check covers README.DE.md and README.TR.md in the checkout.
        for name in (
            "README.md",
            "plugins/harness/README.md",
            "plugins/harness/README.DE.md",
            "plugins/harness/README.TR.md",
        ):
            with self.subTest(name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertIn("```text\n", text)
                blocks = validate_skill.shell_blocks(text)
                self.assertTrue(any(validate_skill._COMMAND.search(block) for block in blocks))


if __name__ == "__main__":
    unittest.main()
