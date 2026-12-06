"""Paper selection and page geometry."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from reportlab.lib.pagesizes import A2, A3, A4, landscape, portrait  # noqa: E402

from litematic2pdf.layout import make_layout, pick_page  # noqa: E402


class PickPageTests(unittest.TestCase):
    def test_auto_a4_landscape(self):
        self.assertEqual(pick_page(17, 10, "auto"), landscape(A4))

    def test_auto_a4_portrait(self):
        self.assertEqual(pick_page(10, 17, "auto"), portrait(A4))

    def test_auto_switches_to_a3_and_a2(self):
        self.assertEqual(pick_page(120, 20, "auto"), landscape(A3))
        self.assertEqual(pick_page(200, 20, "auto"), landscape(A2))

    def test_explicit_size(self):
        self.assertEqual(pick_page(17, 10, "a3"), landscape(A3))
        self.assertEqual(pick_page(10, 17, "a2"), portrait(A2))

    def test_unknown_mode_is_rejected(self):
        with self.assertRaises(KeyError):
            pick_page(17, 10, "letter")


class LayoutTests(unittest.TestCase):
    def test_layout_has_positive_content_area(self):
        layout = make_layout(landscape(A4))
        self.assertGreater(layout.content_w, 0)
        self.assertGreater(layout.content_h, 0)
        self.assertGreater(layout.grid_area_w, 0)
        self.assertGreater(layout.sidebar_w, 0)
        self.assertFalse(layout.portrait)

    def test_portrait_layout(self):
        layout = make_layout(portrait(A4))
        self.assertTrue(layout.portrait)
        self.assertGreater(layout.sidebar_below_h, 0)


if __name__ == "__main__":
    unittest.main()
