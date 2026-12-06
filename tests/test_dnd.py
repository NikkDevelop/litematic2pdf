"""Drag and drop helpers: Tcl list parsing and choosing the dropped file.

No window is created here, so these run on a headless machine.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litematic2pdf.dnd import parse_drop_list, pick_schematic  # noqa: E402


class ParseDropListTests(unittest.TestCase):
    def test_single_plain_path(self):
        self.assertEqual(parse_drop_list("C:/a/House.litematic"),
                         ["C:/a/House.litematic"])

    def test_braced_path_with_spaces(self):
        self.assertEqual(parse_drop_list("{C:/My Saves/House 2.litematic}"),
                         ["C:/My Saves/House 2.litematic"])

    def test_several_braced_paths(self):
        data = "{C:/a/One.litematic} {C:/b/Two Three.litematic}"
        self.assertEqual(parse_drop_list(data),
                         ["C:/a/One.litematic", "C:/b/Two Three.litematic"])

    def test_backslash_escaped_space(self):
        self.assertEqual(parse_drop_list(r"C:/a/My\ Saves/X.litematic"),
                         ["C:/a/My Saves/X.litematic"])

    def test_nested_braces_and_windows_backslashes(self):
        self.assertEqual(parse_drop_list(r"{C:\Users\me\Новая папка (4)\a.litematic}"),
                         [r"C:\Users\me\Новая папка (4)\a.litematic"])

    def test_empty_and_blank(self):
        self.assertEqual(parse_drop_list(""), [])
        self.assertEqual(parse_drop_list("   "), [])

    def test_tcl_splitting_matches_what_tk_produces(self):
        """Use a real Tk interpreter, as the GUI does, on realistic names."""
        try:
            import tkinter as tk
        except Exception:
            self.skipTest("no tkinter")
        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.addCleanup(root.destroy)
        cases = [
            ["C:/a/House.litematic"],
            ["C:/My Saves/House 2.litematic"],
            [r"C:\Users\me\Новая папка (4)\a.litematic"],
            ["C:/a/One.litematic", "C:/b/Two Three.litematic"],
            ["C:/a/House {1}.litematic"],
        ]
        for paths in cases:
            root.tk.call("set", "::raw", paths)  # a real Tcl list, as %D is
            raw = str(root.tk.eval("set ::raw"))
            self.assertEqual(parse_drop_list(raw, root.tk), paths)


class PickSchematicTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _make(self, name):
        path = self.dir / name
        path.write_bytes(b"x")
        return path

    def test_prefers_litematic_over_other_files(self):
        note_file = self._make("readme.txt")
        schema = self._make("House.litematic")
        chosen, note = pick_schematic([str(note_file), str(schema)])
        self.assertEqual(chosen, schema)
        self.assertEqual(note, "")

    def test_uppercase_extension_is_accepted(self):
        schema = self._make("House.LITEMATIC")
        chosen, note = pick_schematic([str(schema)])
        self.assertEqual(chosen, schema)
        self.assertEqual(note, "")

    def test_wrong_extension_explains_itself(self):
        chosen, note = pick_schematic([str(self._make("photo.png"))])
        self.assertIsNone(chosen)
        self.assertIn(".litematic", note)
        self.assertIn("photo.png", note)

    def test_empty_drop(self):
        chosen, note = pick_schematic([])
        self.assertIsNone(chosen)
        self.assertIn(".litematic", note)

    def test_missing_file(self):
        chosen, note = pick_schematic([str(self.dir / "gone.litematic")])
        self.assertIsNone(chosen)
        self.assertIn("не найден", note)

    def test_several_schematics_report_which_one_is_used(self):
        first = self._make("First.litematic")
        second = self._make("Second.litematic")
        chosen, note = pick_schematic([str(first), str(second)])
        self.assertEqual(chosen, first)
        self.assertIn("2", note)
        self.assertIn("First.litematic", note)


if __name__ == "__main__":
    unittest.main()
