"""Raster scale caps, coordinate ticks and layer rendering."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image  # noqa: E402

from litematic2pdf.errors import LitematicError  # noqa: E402
from litematic2pdf.models import Bounds, LayerSlice  # noqa: E402
from litematic2pdf.render import (  # noqa: E402
    RenderBlock,
    _nice_stride,
    _ticks,
    _ticks_desc,
    annotate_coordinates,
    cap_cell_scale,
    render_layer,
)


class ScaleCapTests(unittest.TestCase):
    def test_requested_scale_is_kept_when_it_fits(self):
        self.assertEqual(cap_cell_scale(17, 10, 24), 24)

    def test_area_cap(self):
        # 10x10 cells with a 500 px^2 budget allows sqrt(5) = 2 px/cell.
        self.assertEqual(cap_cell_scale(10, 10, 100, max_pixels=500), 2)

    def test_side_cap(self):
        self.assertEqual(cap_cell_scale(100, 10, 100, max_px=500), 5)

    def test_impossible_area_is_rejected(self):
        with self.assertRaises(LitematicError) as ctx:
            cap_cell_scale(20, 10, 10, max_pixels=100)
        self.assertIn("--max-pixels", str(ctx.exception))

    def test_impossible_side_is_rejected(self):
        with self.assertRaises(LitematicError) as ctx:
            cap_cell_scale(100, 10, 10, max_px=50)
        self.assertIn("--max-size", str(ctx.exception))

    def test_invalid_plane(self):
        with self.assertRaises(ValueError):
            cap_cell_scale(0, 10, 10)


class TickTests(unittest.TestCase):
    def test_stride_rounds_up_to_label_width(self):
        self.assertEqual(_nice_stride(24, 80), 5)
        self.assertEqual(_nice_stride(10, 10), 1)
        self.assertEqual(_nice_stride(1, 10_000), 5000)

    def test_ascending_ticks_include_ends_and_round_values(self):
        self.assertEqual(_ticks(7, 4, 5), [(0, 7), (3, 10)])
        ticks = _ticks(0, 17, 5)
        self.assertEqual(ticks[0], (0, 0))
        self.assertEqual(ticks[-1], (16, 16))
        self.assertIn((5, 5), ticks)
        self.assertIn((15, 15), ticks)

    def test_descending_ticks(self):
        self.assertEqual(_ticks_desc(20, 3, 5), [(0, 20), (2, 18)])
        ticks = _ticks_desc(21, 4, 5)
        self.assertEqual(ticks, [(0, 21), (1, 20), (3, 18)])

    def test_min_gap_prevents_crowding(self):
        ticks = _ticks(0, 3, 1, min_gap=2)
        self.assertEqual(ticks, [(0, 0), (2, 2)])


class RenderTests(unittest.TestCase):
    def _layer(self, axis="y"):
        bounds = Bounds.from_litematica((0, 0, 0), (2, 1, 1))
        return LayerSlice(axis=axis, layer_index=0, layer_coord=0,
                          width=2, height=1, rows=[[0, 1]],
                          counts={"stone": 1}, block_count=1, bounds=bounds)

    def test_render_keeps_air_transparent_without_grid(self):
        palette = [None, RenderBlock(None, None, (180, 40, 40), "full")]
        rendered = render_layer(self._layer(), palette, scale=8, grid=False)
        self.assertEqual(rendered.cell_px, 8)
        self.assertEqual(rendered.image.size, (16, 8))
        alpha = rendered.image.getchannel("A")
        self.assertEqual(alpha.getpixel((4, 4)), 0)
        self.assertEqual(alpha.getpixel((12, 4)), 255)

    def test_grid_draws_lines(self):
        palette = [None, RenderBlock(None, None, (180, 40, 40), "full")]
        rendered = render_layer(self._layer(), palette, scale=8, grid=True)
        self.assertGreater(rendered.image.getchannel("A").getpixel((0, 0)), 0)

    def test_annotated_image_grows_to_hold_ruler(self):
        palette = [None, RenderBlock(None, None, (180, 40, 40), "full")]
        rendered = render_layer(self._layer(), palette, scale=8, grid=False)
        annotated = annotate_coordinates(rendered.image, self._layer(), 8,
                                         display_width_pt=120)
        self.assertGreaterEqual(annotated.width, rendered.image.width)
        self.assertGreaterEqual(annotated.height, rendered.image.height)
        self.assertGreater(annotated.height, 8)
        self.assertIsInstance(annotated, Image.Image)


if __name__ == "__main__":
    unittest.main()
