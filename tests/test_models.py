"""Unit tests for the world-space model, bounds and slicing."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litematic2pdf.models import (  # noqa: E402
    BlockState,
    Bounds,
    RegionData,
    normalize_axis,
    palette_from_raw,
    slice_region,
)


def _region() -> RegionData:
    """2x2x2 region at a positive origin with two block types."""
    bounds = Bounds.from_litematica((10, 20, 30), (2, 2, 2))
    palette = [
        None,
        BlockState("minecraft:stone", "stone", {}),
        BlockState("minecraft:glass", "glass", {}),
    ]
    # Litematica order: index = x + z * size_x + y * size_x * size_z
    # y=0: stone at (0,0), air at (1,0), stone at (0,1), air at (1,1)
    # y=1: glass everywhere
    indices = [1, 0, 1, 0, 2, 2, 2, 2]
    return RegionData("Test", bounds, palette, indices)


class BoundsTests(unittest.TestCase):
    def test_positive_size(self):
        b = Bounds.from_litematica((10, 20, 30), (4, 3, 2))
        self.assertEqual(b.min_corner, (10, 20, 30))
        self.assertEqual(b.max_corner, (13, 22, 31))
        self.assertEqual(b.size, (4, 3, 2))
        self.assertEqual(b.volume, 24)

    def test_negative_size_uses_inclusive_minus_one(self):
        # This is the Litematica selection convention: min = position + size + 1.
        b = Bounds.from_litematica((10, 20, 30), (-4, -3, -2))
        self.assertEqual(b.min_corner, (7, 18, 29))
        self.assertEqual(b.max_corner, (10, 20, 30))
        self.assertEqual(b.size, (4, 3, 2))
        self.assertEqual(b.volume, 24)

    def test_mixed_signs(self):
        b = Bounds.from_litematica((-5, 0, 8), (3, -2, -1))
        self.assertEqual(b.min_corner, (-5, -1, 8))
        self.assertEqual(b.max_corner, (-3, 0, 8))
        self.assertEqual(b.size, (3, 2, 1))

    def test_axis_geometry(self):
        b = Bounds.from_litematica((7, 18, 29), (-4, -3, -2))
        self.assertEqual(b.min_corner, (4, 16, 28))
        self.assertEqual(b.max_corner, (7, 18, 29))
        self.assertEqual(b.plane_size("y"), (4, 2))
        self.assertEqual(b.plane_size("z"), (4, 3))
        self.assertEqual(b.plane_size("x"), (2, 3))
        self.assertEqual(b.layer_count("y"), 3)
        self.assertEqual(b.layer_count("z"), 2)
        self.assertEqual(b.layer_count("x"), 4)
        self.assertEqual(b.layer_coord("y", 0), 16)
        self.assertEqual(b.layer_coord("z", 1), 29)
        self.assertEqual(b.layer_coord("x", 3), 7)

    def test_world_cell_horizontal_and_elevations(self):
        b = Bounds.from_litematica((7, 18, 29), (-4, -3, -2))
        # Top view: row 0 is north (min Z), columns grow east (+X).
        self.assertEqual(b.world_cell("y", 0, 0, 0), (4, 16, 28))
        self.assertEqual(b.world_cell("y", 1, 3, 1), (7, 17, 29))
        # Z elevation: top row is max Y; columns grow east (+X).
        self.assertEqual(b.world_cell("z", 1, 0, 0), (4, 18, 29))
        self.assertEqual(b.world_cell("z", 1, 3, 2), (7, 16, 29))
        # X elevation: top row is max Y; columns grow south (+Z).
        self.assertEqual(b.world_cell("x", 3, 0, 0), (7, 18, 28))
        self.assertEqual(b.world_cell("x", 3, 1, 2), (7, 16, 29))

    def test_invalid_axis(self):
        with self.assertRaises(ValueError):
            normalize_axis("q")
        with self.assertRaises(ValueError):
            Bounds(0, 0, 0, 1, 1, 1).layer_count("q")


class SliceTests(unittest.TestCase):
    def setUp(self):
        self.region = _region()

    def test_y_layers_bottom_up_and_counts(self):
        layers = list(slice_region(self.region, "y"))
        self.assertEqual([layer.layer_coord for layer in layers], [20, 21])
        self.assertEqual(layers[0].block_count, 2)
        self.assertEqual(layers[0].counts, {"stone": 2})
        self.assertEqual(layers[0].rows, [[1, 0], [1, 0]])
        self.assertEqual(layers[1].block_count, 4)
        self.assertEqual(layers[1].counts, {"glass": 4})

    def test_x_layers_west_to_east(self):
        layers = list(slice_region(self.region, "x"))
        self.assertEqual([layer.layer_coord for layer in layers], [10, 11])
        self.assertEqual(layers[0].block_count, 4)
        self.assertEqual(layers[0].counts, {"stone": 2, "glass": 2})
        # Rows are high-Y first and columns grow +Z.
        self.assertEqual(layers[0].rows, [[2, 2], [1, 1]])
        self.assertEqual(layers[1].rows, [[2, 2], [0, 0]])

    def test_z_layers_north_to_south(self):
        layers = list(slice_region(self.region, "z"))
        self.assertEqual([layer.layer_coord for layer in layers], [30, 31])
        self.assertEqual(layers[0].block_count, 3)
        self.assertEqual(layers[0].rows, [[2, 2], [1, 0]])
        self.assertEqual(layers[1].rows, [[2, 2], [1, 0]])

    def test_block_at_uses_local_coordinates(self):
        self.assertEqual(self.region.block_at(0, 0, 0).base, "stone")
        self.assertIsNone(self.region.block_at(1, 0, 0))
        self.assertIsNone(self.region.block_at(2, 0, 0))
        self.assertIsNone(self.region.block_at(-1, 0, 0))


class PaletteTests(unittest.TestCase):
    def test_palette_from_strings_and_compounds(self):
        raw = [
            "minecraft:air",
            "minecraft:oak_stairs",
            {"Name": "minecraft:oak_slab", "Properties": {"type": "top"}},
        ]
        palette = palette_from_raw(raw)
        self.assertIsNone(palette[0])
        self.assertEqual(palette[1].base, "oak_stairs")
        self.assertEqual(palette[2].shape, "slab_top")


if __name__ == "__main__":
    unittest.main()
