"""PDF layout: balanced materials and centered layer drawings."""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image as PilImage  # noqa: E402
from reportlab.lib.pagesizes import A4, landscape  # noqa: E402
from reportlab.lib.styles import ParagraphStyle  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.platypus import Image as RLImage  # noqa: E402

from litematic2pdf.layout import make_layout  # noqa: E402
from litematic2pdf.pdf import _grid_block, _paginate_material_rows  # noqa: E402

AVAILABLE = 143 * mm
ROW = 11.9 * mm
GAP = 0.7 * mm


class MaterialPaginationTests(unittest.TestCase):
    def _rows(self, count, height=ROW):
        return [(index, height) for index in range(count)]

    def test_single_page(self):
        rows = self._rows(5)
        pages = _paginate_material_rows(rows, AVAILABLE, gap=GAP)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0], [row for row, _height in rows])

    def test_last_page_is_not_left_almost_empty(self):
        rows = self._rows(38)
        pages = _paginate_material_rows(rows, AVAILABLE, gap=GAP)
        self.assertEqual(len(pages), 4)
        self.assertEqual([len(page) for page in pages], [10, 10, 9, 9])
        self.assertEqual(sum(len(page) for page in pages), len(rows))
        self.assertEqual([row for page in pages for row in page],
                         [row for row, _height in rows])

    def test_balanced_split_when_five_pages_are_needed(self):
        rows = self._rows(45)
        pages = _paginate_material_rows(rows, AVAILABLE, gap=GAP)
        self.assertEqual(len(pages), 5)
        self.assertEqual([len(page) for page in pages], [9, 9, 9, 9, 9])

    def test_tall_row_falls_back_to_greedy(self):
        rows = [("tall", 200 * mm)] + self._rows(20)
        pages = _paginate_material_rows(rows, AVAILABLE, gap=GAP)
        self.assertEqual(pages[0], ["tall"])
        self.assertEqual(sum(len(page) for page in pages), len(rows))


class GridBlockTests(unittest.TestCase):
    def _styles(self):
        return {"caption": ParagraphStyle("caption", fontName="Helvetica",
                                           fontSize=7)}

    def _image(self, width=100, height=60):
        buf = io.BytesIO()
        PilImage.new("RGB", (10, 10), "red").save(buf, format="PNG")
        buf.seek(0)
        return RLImage(buf, width=width, height=height)

    def test_narrow_drawing_is_centered_with_room_for_caption(self):
        layout = make_layout(landscape(A4))
        block = _grid_block(self._image(), "caption", 100, layout,
                            self._styles())
        # Wrapper is exactly as wide as the grid column, with equal side
        # spacers.  The middle column is at least 90 mm for the caption.
        self.assertAlmostEqual(sum(block._argW), layout.grid_area_w, places=4)
        self.assertAlmostEqual(block._argW[0], block._argW[2], places=4)
        self.assertGreaterEqual(block._argW[1], 90 * mm)

    def test_wide_drawing_uses_the_full_column(self):
        layout = make_layout(landscape(A4))
        block = _grid_block(self._image(layout.grid_area_w, 100), "caption",
                            layout.grid_area_w, layout, self._styles())
        self.assertAlmostEqual(sum(block._argW), layout.grid_area_w, places=4)
        self.assertAlmostEqual(block._argW[0], layout.grid_area_w, places=4)


if __name__ == "__main__":
    unittest.main()
