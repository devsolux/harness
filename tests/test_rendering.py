"""Office deliverable rendering used by the research WorkBuddy adapter.

Optional dependencies (openpyxl, python-pptx; the ``render`` extra). The tests skip
when they are absent, except under HARNESS_REQUIRE_RENDERING=1 (``make
test-rendering``), where a missing dependency is a failure instead.
"""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from harness.benchmarks import wb_render

REQUIRED = os.environ.get("HARNESS_REQUIRE_RENDERING") == "1"
AVAILABLE = all(importlib.util.find_spec(name) for name in ("openpyxl", "pptx"))


class RenderingTests(unittest.TestCase):
    def setUp(self):
        if not AVAILABLE:
            if REQUIRED:
                self.fail("openpyxl and python-pptx are required for the rendering group")
            self.skipTest("rendering extras (openpyxl, python-pptx) are not installed")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_workbook_shows_formula_and_missing_cached_value(self):
        import openpyxl

        path = self.root / "totals.xlsx"
        book = openpyxl.Workbook()
        sheet = book.active
        assert sheet is not None
        sheet.title = "Ledger"
        sheet.append(["amount", 10])
        sheet.append(["total", "=SUM(B1:B1)"])
        book.save(path)
        text = wb_render._xlsx_text(path, "totals.xlsx")
        self.assertIn("## Sheet 1: Ledger", text)
        self.assertIn("R1: amount | 10", text)
        self.assertIn("formula:=SUM(B1:B1)", text)
        self.assertIn("no cached value", text)

    def test_deck_text_frames_and_empty_slides_are_reported(self):
        from pptx import Presentation
        from pptx.util import Inches

        path = self.root / "deck.pptx"
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        box.text_frame.text = "Quarterly reconciliation"
        deck.slides.add_slide(deck.slide_layouts[6])
        deck.save(path)
        text = wb_render._pptx_text(path, "deck.pptx")
        self.assertIn("Slides: 2", text)
        self.assertIn("Quarterly reconciliation", text)
        self.assertIn("(no text frames on this slide)", text)


if __name__ == "__main__":
    unittest.main()
