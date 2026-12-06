"""Unit tests for NBT decoding and packed block-state bit extraction."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import nbtlib  # noqa: E402
from nbtlib import Compound, IntArray, List, LongArray, String  # noqa: E402

from litematic2pdf.errors import LitematicError  # noqa: E402
from litematic2pdf.schema import parse_region, read_region_info  # noqa: E402

PALETTE_NAMES = [
    "minecraft:air", "minecraft:stone", "minecraft:glass", "minecraft:dirt",
]


def _pack(values, bits):
    """Pack palette indices exactly like Litematica (little-endian in longs)."""
    words = [0] * ((len(values) * bits + 63) // 64)
    for i, value in enumerate(values):
        bit = i * bits
        word = bit >> 6
        off = bit & 63
        words[word] |= (value << off) & 0xFFFFFFFFFFFFFFFF
        if off + bits > 64:
            words[word + 1] |= value >> (64 - off)
    return [w - (1 << 64) if w >= (1 << 63) else w for w in words]


def _root(size=(32, 1, 1), position=(7, 18, 29), palette=None,
          values=None, bits=2, long_count=None):
    region = Compound()
    region["Position"] = IntArray(position)
    region["Size"] = IntArray(size)
    names = palette or PALETTE_NAMES
    region["BlockStatePalette"] = List[Compound](
        [Compound({"Name": String(name)}) for name in names])
    values = values if values is not None else [3] * 32
    packed = _pack(values, bits)
    if long_count is not None:
        packed = packed[:long_count]
    region["BlockStates"] = LongArray(packed)
    root = nbtlib.File()
    root["Regions"] = Compound({"R": region})
    return root


class RegionInfoTests(unittest.TestCase):
    def test_negative_size_bounds(self):
        root = _root(size=(-4, -3, -2), position=(10, 20, 30))
        info = read_region_info(root, "R")
        self.assertEqual(info.bounds.min_corner, (7, 18, 29))
        self.assertEqual(info.bounds.max_corner, (10, 20, 30))
        self.assertEqual(info.bounds.size, (4, 3, 2))
        self.assertEqual(info.volume, 24)

    def test_missing_palette_is_reported(self):
        root = _root()
        del root["Regions"]["R"]["BlockStatePalette"]
        with self.assertRaises(LitematicError):
            read_region_info(root, "R")


class ParseRegionTests(unittest.TestCase):
    def test_signed_64_bit_word_is_masked(self):
        # 32 blocks x 2 bits = exactly one long, all bits set = -1 when signed.
        # A naive shift without masking yields -1 / -2 for every index.
        root = _root(values=[3] * 32)
        region = parse_region(root, "R")
        self.assertEqual(list(region.indices), [3] * 32)
        self.assertEqual(region.non_air_blocks, 32)

    def test_index_crossing_long_boundary(self):
        # 14 values x 5 bits = 70 bits: index 12 starts at bit 60 and crosses
        # into the second long.  Palette has 32 entries so bits == 5.
        names = ["minecraft:air"] + [f"minecraft:b{i}" for i in range(1, 32)]
        values = [i % 32 for i in range(14)]
        values[12] = 21
        root = _root(size=(14, 1, 1), palette=names, values=values, bits=5)
        region = parse_region(root, "R")
        self.assertEqual(list(region.indices), values)

    def test_truncated_block_states_are_rejected(self):
        root = _root(size=(200, 1, 1), values=[1] * 200, long_count=6)
        with self.assertRaises(LitematicError):
            parse_region(root, "R")

    def test_palette_index_out_of_range_is_rejected(self):
        # Three palette entries still use two bits, so index 3 is invalid.
        root = _root(palette=PALETTE_NAMES[:3], values=[3] * 32)
        with self.assertRaises(LitematicError):
            parse_region(root, "R")

    def test_all_air_region_is_skipped(self):
        root = _root(palette=["minecraft:air"], values=[0] * 32,
                     bits=2)
        self.assertIsNone(parse_region(root, "R"))

    def test_volume_limit_is_checked_before_decoding(self):
        root = _root(size=(1000, 1000, 1), values=[1] * 10)
        with self.assertRaises(LitematicError) as ctx:
            parse_region(root, "R", max_volume=1000)
        self.assertIn("объём", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
