"""End-to-end CLI tests on the bundled and synthetic schematics.

The schema builder writes real gzip-compressed .litematic files, so these
tests exercise NBT decoding, slicing, raster rendering and PDF assembly in
the same way a user does.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import nbtlib  # noqa: E402
from nbtlib import Compound, Int, IntArray, List, LongArray, String  # noqa: E402

from litematic2pdf import COPYRIGHT  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "villager_house.litematic"
SRC = ROOT / "src"


def _pack(values, bits):
    words = [0] * ((len(values) * bits + 63) // 64)
    for i, value in enumerate(values):
        bit = i * bits
        word = bit >> 6
        off = bit & 63
        words[word] |= (value << off) & 0xFFFFFFFFFFFFFFFF
        if off + bits > 64:
            words[word + 1] |= value >> (64 - off)
    return [w - (1 << 64) if w >= (1 << 63) else w for w in words]


def _region(size, position, palette, values, bits=2):
    region = Compound()
    region["Position"] = IntArray(position)
    region["Size"] = IntArray(size)
    region["BlockStatePalette"] = List[Compound](
        [Compound({"Name": String(name)}) for name in palette])
    region["BlockStates"] = LongArray(_pack(values, bits))
    region["TileEntities"] = List[Compound]([])
    region["Entities"] = List[Compound]([])
    region["PendingBlockTicks"] = List[Compound]([])
    region["PendingFluidTicks"] = List[Compound]([])
    return region


def _write_litematic(path, regions, title="Audit Test"):
    root = nbtlib.File()
    root["Regions"] = Compound(regions)
    root["Version"] = Int(5)
    root["MinecraftDataVersion"] = Int(3465)
    root["Metadata"] = Compound({
        "Name": String(title),
        "Author": String("audit"),
        "Description": String("synthetic test schematic"),
        "TimeCreated": nbtlib.Long(1700000000000),
    })
    root.save(path, gzipped=True)


def _negative_schematic(path, name="Negative"):
    # 4x3x2 blocks, selected from the maximum corner: min becomes (7,18,29).
    palette = ["minecraft:air", "minecraft:stone",
               "minecraft:oak_stairs", "minecraft:glass"]
    values = [(i % 4) for i in range(4 * 3 * 2)]
    _write_litematic(path, {
        name: _region((-4, -3, -2), (10, 20, 30), palette, values),
    })


def _run_cli(args, timeout=180):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "litematic2pdf", *map(str, args)],
        cwd=ROOT, env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout)


class CliSampleTests(unittest.TestCase):
    @unittest.skipUnless(SAMPLE.exists(), "sample schematic is missing")
    def test_sample_builds_expected_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "sample.pdf"
            manifest = Path(tmp) / "sample.json"
            result = _run_cli([SAMPLE, "-o", pdf, "--manifest", manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(pdf.exists())
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(data["pages"]["total"], 11)
            self.assertEqual(data["pages"]["cover"], 1)
            self.assertEqual(data["pages"]["layers"], 9)
            self.assertEqual(data["pages"]["materials"], 1)
            self.assertEqual(data["document"]["total_blocks"], 546)
            region = data["regions"][0]
            self.assertEqual(region["bounds"]["min"], [0, 0, 0])
            self.assertEqual(region["bounds"]["max"], [16, 8, 9])
            self.assertEqual([layer["label"] for layer in region["layers"]],
                             [f"Y = {y}" for y in range(9)])
            self.assertEqual([layer["page"] for layer in region["layers"]],
                             list(range(2, 11)))
            self.assertTrue(data["settings"]["locked"])
            self.assertEqual(data["settings"]["copyright"], COPYRIGHT)

            from pypdf import PdfReader
            reader = PdfReader(str(pdf))
            self.assertTrue(reader.is_encrypted)
            self.assertTrue(reader.decrypt(""))
            self.assertEqual(reader.metadata.author, "Sake")
            text = reader.pages[0].extract_text()
            self.assertIn("Copyright", text)
            self.assertIn("Patreon: patreon.com/Sake0_o", text)
            self.assertNotIn("Schematic author", text)
            self.assertNotIn("Created:", text)
            self.assertNotIn("Unnamed", text)
            self.assertNotIn("schematic_author", data["document"])
            self.assertNotIn("created", data["document"])

    @unittest.skipUnless(SAMPLE.exists(), "sample schematic is missing")
    def test_no_grid_no_coords_is_reflected_in_pdf_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "plain.pdf"
            manifest = Path(tmp) / "plain.json"
            result = _run_cli([SAMPLE, "-o", pdf, "--no-grid", "--no-coords",
                               "--manifest", manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertFalse(data["settings"]["grid"])
            self.assertFalse(data["settings"]["coordinates"])
            try:
                from pypdf import PdfReader
            except ImportError:
                self.skipTest("pypdf is not installed")
            text = PdfReader(str(pdf)).pages[1].extract_text()
            self.assertIn("One cell is one block.", text)
            self.assertNotIn("The grid marks blocks", text)


class SyntheticCliTests(unittest.TestCase):
    def test_negative_origin_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "negative.litematic"
            _negative_schematic(src)
            pdf = Path(tmp) / "negative.pdf"
            manifest = Path(tmp) / "negative.json"
            result = _run_cli([src, "-o", pdf, "--manifest", manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            region = data["regions"][0]
            self.assertEqual(region["bounds"]["min"], [7, 18, 29])
            self.assertEqual(region["bounds"]["max"], [10, 20, 30])
            self.assertEqual([layer["label"] for layer in region["layers"]],
                             ["Y = 18", "Y = 19", "Y = 20"])
            self.assertEqual(data["pages"]["total"], 5)

    def test_no_lock_writes_editable_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "negative.litematic"
            _negative_schematic(src)
            pdf = Path(tmp) / "editable.pdf"
            result = _run_cli([src, "-o", pdf, "--no-lock"])
            self.assertEqual(result.returncode, 0, result.stderr)

            from pypdf import PdfReader
            reader = PdfReader(str(pdf))
            self.assertFalse(reader.is_encrypted)
            self.assertIn("Copyright", reader.pages[0].extract_text())

    def test_include_empty_does_not_crash_on_empty_slice(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "negative.litematic"
            _negative_schematic(src)

            skipped = Path(tmp) / "skipped.pdf"
            skipped_manifest = Path(tmp) / "skipped.json"
            result = _run_cli([src, "--axis", "x", "-o", skipped,
                               "--manifest", skipped_manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            skipped_data = json.loads(
                skipped_manifest.read_text(encoding="utf-8"))
            self.assertEqual(skipped_data["pages"]["layers"], 3)

            included = Path(tmp) / "included.pdf"
            included_manifest = Path(tmp) / "included.json"
            result = _run_cli([src, "--axis", "x", "--include-empty",
                               "-o", included, "--manifest", included_manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(included_manifest.read_text(encoding="utf-8"))
            self.assertEqual(data["pages"]["layers"], 4)
            self.assertEqual(data["pages"]["total"], 6)
            self.assertEqual(data["regions"][0]["layers"][0]["blocks"], 0)

    def test_region_selection_with_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            palette = ["minecraft:air", "minecraft:stone"]
            values = [1, 0, 1, 0, 1, 0, 1, 0]
            src = Path(tmp) / "multi.litematic"
            _write_litematic(src, {
                "Alpha": _region((2, 2, 2), (0, 0, 0), palette, values),
                "Beta Two": _region((2, 2, 2), (20, 5, -4), palette, values),
            })
            manifest = Path(tmp) / "beta.json"
            result = _run_cli([src, "--regions", "Beta Two",
                               "-o", Path(tmp) / "beta.pdf",
                               "--manifest", manifest])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(len(data["regions"]), 1)
            self.assertEqual(data["regions"][0]["name"], "Beta Two")
            self.assertEqual(data["regions"][0]["bounds"]["min"], [20, 5, -4])
            self.assertEqual(data["pages"]["layers"], 2)


if __name__ == "__main__":
    unittest.main()
