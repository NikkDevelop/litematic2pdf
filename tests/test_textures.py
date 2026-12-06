"""Custom artwork overrides for block textures."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image  # noqa: E402

from litematic2pdf.textures import TextureSet  # noqa: E402


class PhotoOverrideTests(unittest.TestCase):
    def _library(self, tmp: Path) -> TextureSet:
        root = tmp / "textures"
        block = root / "block"
        block.mkdir(parents=True)
        # Vanilla top candidate: if the override is not checked by block
        # name, campfire would pick this red sprite instead of Campfire.png.
        Image.new("RGB", (16, 16), (220, 20, 20)).save(
            block / "campfire_log_lit.png")
        assets = tmp / "assets"
        assets.mkdir()
        Image.new("RGB", (20, 20), (20, 80, 220)).save(
            assets / "Campfire.png")
        return TextureSet(root, photo_dirs=[assets])

    def test_campfire_override_wins_over_vanilla_top_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            textures = self._library(Path(tmp))
            self.assertIn("campfire", textures.photos)
            image = textures.get("campfire")
            self.assertIsNotNone(image)
            self.assertEqual(image.mode, "RGBA")
            r, g, b, _a = image.getpixel((image.width // 2,
                                          image.height // 2))
            self.assertGreater(b, r)
            self.assertGreater(b, g)

    def test_campfire_override_is_used_for_side_view_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            textures = self._library(Path(tmp))
            side = textures.get_side("campfire")
            self.assertIsNotNone(side)
            r, g, b, _a = side.getpixel((side.width // 2, side.height // 2))
            self.assertGreater(b, r)
            self.assertGreater(b, g)

    def test_override_is_square_and_centered(self):
        with tempfile.TemporaryDirectory() as tmp:
            textures = self._library(Path(tmp))
            image = textures.get("campfire")
            self.assertEqual(image.width, image.height)
            # 20 px content with 90% fill -> 22 px square, one-pixel border.
            self.assertEqual(image.size, (22, 22))
            self.assertEqual(image.getpixel((0, 0))[3], 0)

    def test_campfire_keeps_transparent_background_on_map_and_sidebar(self):
        with tempfile.TemporaryDirectory() as tmp:
            textures = self._library(Path(tmp))
            top = textures.get("campfire")
            side = textures.get_side("campfire")
            self.assertEqual(top.getpixel((0, 0))[3], 0)
            self.assertEqual(side.getpixel((0, 0))[3], 0)
            self.assertEqual(top.size, side.size)


if __name__ == "__main__":
    unittest.main()
