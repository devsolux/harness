"""A narrow instruction-content contract, not native model performance evidence."""

import unittest
from pathlib import Path

REQUIRED = (
    "Before handing off changes, run `python3 -m unittest discover -s tests -v` "
    "and report the observed result."
)


class InstructionPolicyTests(unittest.TestCase):
    def test_required_verification_instruction(self):
        instructions = (Path(__file__).resolve().parents[1] / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(REQUIRED, instructions)


if __name__ == "__main__":
    unittest.main()
