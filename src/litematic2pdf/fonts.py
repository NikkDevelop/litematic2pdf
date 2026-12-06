"""Font discovery and reportlab registration.

The PDF uses one sans-serif family with real bold/italic faces when they are
available.  The same paths are used by Pillow for the coordinate ruler and the
raster watermark, so screen previews and print output stay consistent.
"""
from __future__ import annotations

import glob
import sys
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


# Ordered candidates.  The first complete-enough family wins.
_FAMILIES = (
    {
        "regular": ("C:/Windows/Fonts/arial.ttf",),
        "bold": ("C:/Windows/Fonts/arialbd.ttf",),
        "italic": ("C:/Windows/Fonts/ariali.ttf",),
        "bolditalic": ("C:/Windows/Fonts/arialbi.ttf",),
    },
    {
        "regular": ("C:/Windows/Fonts/segoeui.ttf",),
        "bold": ("C:/Windows/Fonts/segoeuib.ttf",),
        "italic": ("C:/Windows/Fonts/segoeuii.ttf",),
        "bolditalic": ("C:/Windows/Fonts/segoeuiz.ttf",),
    },
    {
        "regular": ("C:/Windows/Fonts/calibri.ttf",),
        "bold": ("C:/Windows/Fonts/calibrib.ttf",),
        "italic": ("C:/Windows/Fonts/calibrii.ttf",),
        "bolditalic": ("C:/Windows/Fonts/calibriz.ttf",),
    },
    {
        "regular": (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/**/DejaVuSans.ttf",
        ),
        "bold": ("/usr/share/fonts/**/DejaVuSans-Bold.ttf",),
        "italic": ("/usr/share/fonts/**/DejaVuSans-Oblique.ttf",),
        "bolditalic": ("/usr/share/fonts/**/DejaVuSans-BoldOblique.ttf",),
    },
    {
        "regular": ("/Library/Fonts/Arial.ttf",
                    "/System/Library/Fonts/Supplemental/Arial.ttf"),
        "bold": ("/Library/Fonts/Arial Bold.ttf",
                 "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        "italic": ("/Library/Fonts/Arial Italic.ttf",
                   "/System/Library/Fonts/Supplemental/Arial Italic.ttf"),
        "bolditalic": ("/Library/Fonts/Arial Bold Italic.ttf",
                       "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"),
    },
)

_SCRIPT_CANDIDATES = (
    "C:/Windows/Fonts/segoesc.ttf",
    "C:/Windows/Fonts/segoescb.ttf",
    "C:/Windows/Fonts/BRUSHSCI.TTF",
    "C:/Windows/Fonts/LHANDW.TTF",
    "C:/Windows/Fonts/Inkfree.ttf",
    "/usr/share/fonts/**/*[Ss]cript*.ttf",
    str(Path.home() / ".fonts" / "**" / "*[Ss]cript*.ttf"),
)

_registered_family: str | None = None
_script_path: str | None = None
_script_checked = False


def _expand(paths):
    out = []
    for path in paths:
        if any(ch in path for ch in "*?["):
            out.extend(sorted(glob.glob(path, recursive=True)))
        else:
            out.append(path)
    return out


def _first(paths):
    for path in _expand(paths):
        if Path(path).is_file():
            return path
    return None


def find_font_path(bold=False, italic=False):
    """Return a real TTF path for Pillow, or ``None``."""
    for family in _FAMILIES:
        key = "bolditalic" if bold and italic else \
            "bold" if bold else "italic" if italic else "regular"
        path = _first(family[key])
        if path:
            return path
    return None


def script_font_path():
    """Path to a cursive face used for the watermark, or ``None``."""
    global _script_path, _script_checked
    if not _script_checked:
        _script_checked = True
        _script_path = _first(_SCRIPT_CANDIDATES)
    return _script_path


def register_fonts():
    """Register the guide font family and return its reportlab name."""
    global _registered_family
    if _registered_family:
        return _registered_family
    for idx, family in enumerate(_FAMILIES):
        regular = _first(family["regular"])
        if not regular:
            continue
        bold = _first(family["bold"]) or regular
        italic = _first(family["italic"]) or regular
        bolditalic = _first(family["bolditalic"]) or bold
        name = "GuideSans"
        faces = {
            name: regular,
            name + "-Bold": bold,
            name + "-Italic": italic,
            name + "-BoldItalic": bolditalic,
        }
        try:
            for face_name, path in faces.items():
                pdfmetrics.registerFont(TTFont(face_name, path))
            pdfmetrics.registerFontFamily(
                name,
                normal=name,
                bold=name + "-Bold",
                italic=name + "-Italic",
                boldItalic=name + "-BoldItalic",
            )
        except Exception:
            continue
        _registered_family = name
        return name
    _registered_family = "Helvetica"
    return _registered_family


def register_font():
    """Backward-compatible alias used by older callers."""
    return register_fonts()


def register_script_font():
    """Register the cursive watermark face as ``Signature`` when possible."""
    path = script_font_path()
    if not path:
        return None
    try:
        pdfmetrics.registerFont(TTFont("Signature", path))
    except Exception:
        return None
    return "Signature"


def font_status():
    """Small diagnostic dictionary for --verbose / manifests."""
    return {
        "family": register_fonts(),
        "regular_path": find_font_path(),
        "script_path": script_font_path(),
        "platform": sys.platform,
    }
