"""Visual language for the guide: colours, type scale and small helpers."""
from __future__ import annotations

from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib import colors as rl_colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm

# Warm technical-documentation palette.  Deliberately low-saturation so the
# Minecraft textures remain the brightest thing on the page.
PAPER = "#f7f1e5"
PAPER_DEEP = "#efe5d2"
INK = "#332c24"
MUTED = "#786b5a"
FAINT = "#a3937d"
ACCENT = "#8a5a2f"
ACCENT_DARK = "#5f3d21"
RULE = "#cdbb9d"
CARD = "#fcf8ef"
CARD_ALT = "#f4ead8"
WHITE = "#ffffff"


def color(value):
    if isinstance(value, rl_colors.Color):
        return value
    return rl_colors.HexColor(value)


def alpha(value, a):
    c = color(value)
    return rl_colors.Color(c.red, c.green, c.blue, alpha=a)


def fmt_int(value) -> str:
    """Thousands separated by a normal space (safe in every TTF/PDF font)."""
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


def fmt_pct(value: float) -> str:
    if value <= 0:
        return "0%"
    if value < 0.1:
        return "<0.1%"
    if value >= 99.95:
        return "100%"
    return f"{value:.1f}%"


def plural(value, singular: str, plural_form: str | None = None) -> str:
    """'1 block', '2 blocks' — with thousands separators."""
    count = int(value)
    word = singular if count == 1 else (plural_form or singular + "s")
    return f"{fmt_int(count)} {word}"


def esc(text) -> str:
    """Escape user text for reportlab Paragraph markup."""
    return _xml_escape(str(text or ""))


def esc_lines(text) -> str:
    return "<br/>".join(esc(part) for part in str(text or "").splitlines())


def shorten(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:max(1, limit - 1)].rsplit(" ", 1)[0]
    return cut + "…"


def make_styles(font: str) -> dict[str, ParagraphStyle]:
    """Return every paragraph style used by the document."""
    bold = font
    return {
        "kicker": ParagraphStyle(
            "kicker", fontName=bold, fontSize=7.5, leading=9.5,
            textColor=color(ACCENT), charSpace=1.25),
        "cover_title": ParagraphStyle(
            "cover_title", fontName=bold, fontSize=30, leading=34,
            textColor=color(INK), spaceAfter=2 * mm),
        "cover_sub": ParagraphStyle(
            "cover_sub", fontName=font, fontSize=13, leading=17,
            textColor=color(MUTED)),
        "cover_desc": ParagraphStyle(
            "cover_desc", fontName=font, fontSize=10, leading=14.5,
            textColor=color(INK)),
        "h2": ParagraphStyle(
            "h2", fontName=bold, fontSize=18, leading=22,
            textColor=color(INK), spaceAfter=2 * mm),
        "h3": ParagraphStyle(
            "h3", fontName=bold, fontSize=11, leading=14,
            textColor=color(INK)),
        "body": ParagraphStyle(
            "body", fontName=font, fontSize=9.2, leading=13,
            textColor=color(INK)),
        "body_small": ParagraphStyle(
            "body_small", fontName=font, fontSize=8.2, leading=11,
            textColor=color(MUTED)),
        "caption": ParagraphStyle(
            "caption", fontName=font, fontSize=7.4, leading=9.6,
            textColor=color(MUTED)),
        "layer_title": ParagraphStyle(
            "layer_title", fontName=bold, fontSize=23, leading=27,
            textColor=color(INK)),
        "layer_sub": ParagraphStyle(
            "layer_sub", fontName=font, fontSize=9.4, leading=12,
            textColor=color(MUTED)),
        "sidebar_head": ParagraphStyle(
            "sidebar_head", fontName=bold, fontSize=8.4, leading=10.5,
            textColor=color(INK)),
        "sidebar_item": ParagraphStyle(
            "sidebar_item", fontName=font, fontSize=7.0, leading=8.8,
            textColor=color(INK)),
        "sidebar_count": ParagraphStyle(
            "sidebar_count", fontName=bold, fontSize=7.0, leading=8.8,
            textColor=color(ACCENT_DARK), alignment=2),
        "stat_number": ParagraphStyle(
            "stat_number", fontName=bold, fontSize=19, leading=21,
            textColor=color(ACCENT_DARK)),
        "stat_label": ParagraphStyle(
            "stat_label", fontName=font, fontSize=6.8, leading=8.6,
            textColor=color(MUTED), charSpace=0.55),
        "mat_name": ParagraphStyle(
            "mat_name", fontName=bold, fontSize=7.6, leading=9.2,
            textColor=color(INK)),
        "mat_meta": ParagraphStyle(
            "mat_meta", fontName=font, fontSize=6.8, leading=8.4,
            textColor=color(MUTED)),
        "legend": ParagraphStyle(
            "legend", fontName=font, fontSize=7.2, leading=9.2,
            textColor=color(MUTED)),
        "badge": ParagraphStyle(
            "badge", fontName=bold, fontSize=7.2, leading=8.8,
            textColor=color(ACCENT_DARK), alignment=1),
    }
