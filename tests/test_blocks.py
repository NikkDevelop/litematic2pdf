"""Block-state mapping tests: slabs, stairs, doors, trapdoors, fences."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litematic2pdf.blocks import (  # noqa: E402
    _stair_world_tall,
    block_shape,
    pretty_name,
)


class SlabTests(unittest.TestCase):
    def test_slab_types(self):
        self.assertEqual(block_shape("oak_slab", {"type": "bottom"}),
                         "slab_bottom")
        self.assertEqual(block_shape("oak_slab", {"type": "top"}), "slab_top")
        self.assertEqual(block_shape("oak_slab", {"type": "double"}), "full")
        self.assertEqual(block_shape("oak_slab", {}), "slab_bottom")


class StairTests(unittest.TestCase):
    def test_stair_state(self):
        shape = block_shape("oak_stairs", {
            "facing": "east", "half": "top", "shape": "outer_left"})
        self.assertEqual(shape, "stairs:east:outer_left:top")

    def test_invalid_facing_and_shape_fall_back_to_straight_north(self):
        shape = block_shape("oak_stairs", {
            "facing": "up", "half": "sideways", "shape": "diagonal"})
        self.assertEqual(shape, "stairs:north:straight:bottom")

    def test_world_tall_quadrants_rotate_with_facing(self):
        # Straight stairs are full height on the rising side.  Quadrants are
        # clockwise from NW; north-facing stairs rise towards north.
        self.assertEqual(_stair_world_tall("stairs:east:straight:bottom"),
                         {1, 2})
        self.assertEqual(_stair_world_tall("stairs:south:straight:bottom"),
                         {2, 3})
        self.assertEqual(_stair_world_tall("stairs:west:straight:bottom"),
                         {0, 3})
        self.assertEqual(_stair_world_tall("stairs:north:straight:bottom"),
                         {0, 1})

    def test_inner_and_outer_shapes(self):
        self.assertEqual(_stair_world_tall("stairs:east:inner_left:bottom"),
                         {0, 1, 2})
        self.assertEqual(_stair_world_tall("stairs:east:outer_right:bottom"),
                         {2})


class DoorTrapdoorTests(unittest.TestCase):
    def test_door_state_including_hinge_and_open(self):
        shape = block_shape("oak_door", {
            "half": "upper", "facing": "south", "open": "true",
            "hinge": "right"})
        self.assertEqual(shape, "door:upper:south:1:right")

    def test_trapdoor_state(self):
        shape = block_shape("oak_trapdoor", {
            "half": "top", "facing": "east", "open": "true"})
        self.assertEqual(shape, "trapdoor:top:east:1")

    def test_fence_connections(self):
        shape = block_shape("oak_fence", {
            "north": "true", "east": "false", "south": "true",
            "west": "false"})
        self.assertEqual(shape, "fence:1010")

    def test_fence_gate_state(self):
        shape = block_shape("oak_fence_gate", {
            "facing": "west", "open": "true"})
        self.assertEqual(shape, "gate:west:1")


class MiscShapeTests(unittest.TestCase):
    def test_lantern_is_a_full_cell_picture(self):
        self.assertEqual(block_shape("lantern", {}), "full")

    def test_wall_and_pane_connections(self):
        self.assertEqual(block_shape("cobblestone_wall", {
            "north": "true", "up": "true"}), "wall:1000:1")
        self.assertEqual(block_shape("glass_pane", {
            "north": "true", "south": "true"}), "pane:1010")

    def test_snow_layers_are_clamped(self):
        self.assertEqual(block_shape("snow", {"layers": "3"}), "snow:3")
        self.assertEqual(block_shape("snow", {"layers": "99"}), "snow:8")
        self.assertEqual(block_shape("snow", {"layers": "bad"}), "snow:1")

    def test_fluid_and_carpet(self):
        self.assertEqual(block_shape("water", {}), "fluid")
        self.assertEqual(block_shape("red_carpet", {}), "carpet")

    def test_pretty_names(self):
        self.assertEqual(pretty_name("oak_stairs"), "Oak Stairs")
        self.assertEqual(pretty_name("tnt"), "TNT")


if __name__ == "__main__":
    unittest.main()
