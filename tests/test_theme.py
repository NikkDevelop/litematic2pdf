"""Formatting, escaping and pluralisation helpers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from litematic2pdf.theme import (  # noqa: E402
    esc,
    esc_lines,
    fmt_int,
    fmt_pct,
    plural,
    shorten,
)


class FormattingTests(unittest.TestCase):
    def test_thousands_separator_is_a_normal_space(self):
        self.assertEqual(fmt_int(0), "0")
        self.assertEqual(fmt_int(1234), "1 234")
        self.assertEqual(fmt_int(1234567), "1 234 567")
        self.assertEqual(fmt_int("bad"), "bad")

    def test_percentages(self):
        self.assertEqual(fmt_pct(0), "0%")
        self.assertEqual(fmt_pct(0.04), "<0.1%")
        self.assertEqual(fmt_pct(50), "50.0%")
        self.assertEqual(fmt_pct(99.96), "100%")

    def test_plural(self):
        self.assertEqual(plural(1, "block"), "1 block")
        self.assertEqual(plural(2, "block"), "2 blocks")
        self.assertEqual(plural(1, "type"), "1 type")
        self.assertEqual(plural(1234, "block"), "1 234 blocks")

    def test_shorten(self):
        self.assertEqual(shorten("short", 20), "short")
        self.assertEqual(shorten("a very long title", 10), "a very…")


class EscapeTests(unittest.TestCase):
    def test_paragraph_markup_is_escaped(self):
        self.assertEqual(esc("a & <b>"), "a &amp; &lt;b&gt;")
        self.assertEqual(esc(None), "")

    def test_multiline_text(self):
        self.assertEqual(esc_lines("a<b\nc&d"), "a&lt;b<br/>c&amp;d")


if __name__ == "__main__":
    unittest.main()
