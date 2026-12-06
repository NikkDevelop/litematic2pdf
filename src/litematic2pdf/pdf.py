"""PDF assembly: cover, layer pages, materials, chrome and bookmarks.

The module deliberately consumes the small :mod:`litematic2pdf.models`
document model instead of touching NBT or decoding textures.  Layer PNGs are
kept on disk and given to reportlab with ``lazy=2``, so a 200-layer guide does
not keep every bitmap in memory at once.
"""
from __future__ import annotations

import io
import math
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors as rl_colors
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Flowable,
    Image as RLImage,
    KeepInFrame,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.flowables import HRFlowable

from . import AUTHOR, COPYRIGHT, FOOTER_BRAND
from .blocks import pretty_name, resolve_color
from .fonts import find_font_path, register_fonts, script_font_path
from .layout import make_layout, pick_page
from .models import Document, LayerOutput, RegionOutput
from .protection import protect_pdf
from .render import RenderBlock, render_layer
from .textures import cover_crop
from .theme import (
    ACCENT, CARD, FAINT, MUTED, PAPER, PAPER_DEEP,
    RULE, color, esc, esc_lines, fmt_int, fmt_pct, make_styles,
    plural, shorten,
)


@dataclass(frozen=True)
class RegionPageStats:
    name: str
    layer_pages: int
    first_layer_page: int
    materials_pages: int
    first_materials_page: int


@dataclass
class BuildStats:
    total_pages: int
    layer_pages: int
    materials_pages: int
    page_size: tuple[float, float]
    output_path: str
    file_size: int = 0
    locked: bool = False
    regions: list[RegionPageStats] = field(default_factory=list)


ICON_PX = 48


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb[:3])


def _rule(width="100%", thickness=0.7, colour=RULE):
    return HRFlowable(width=width, thickness=thickness,
                      color=color(colour), spaceBefore=0, spaceAfter=0)


def _arrow_rule(space_before=1.5 * mm, space_after=2.5 * mm):
    t = Table([[""]], colWidths=[38 * mm], rowHeights=[0.9 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), color(ACCENT)),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))
    return [Spacer(1, space_before), t, Spacer(1, space_after)]


class Bookmark(Flowable):
    """Invisible flowable that creates a PDF outline entry at its position."""

    def __init__(self, title: str, level: int = 0):
        super().__init__()
        self.title = title
        self.level = level

    def wrap(self, avail_w, avail_h):
        return 0, 0

    def draw(self):
        key = "bm-%d" % id(self)
        self.canv.bookmarkPage(key)
        try:
            self.canv.addOutlineEntry(self.title, key, self.level, False)
        except Exception:
            pass


class IconStore:
    """Write small texture PNGs once and reuse them by filename."""

    def __init__(self, textures, directory, size=ICON_PX):
        self.textures = textures
        self.directory = Path(directory)
        self.size = size
        self._paths: dict[tuple[str, str], Optional[str]] = {}
        # Different block names often share one texture (stairs -> planks,
        # stained variants -> base block).  Reuse the same PNG in that case.
        self._image_paths: dict[int, str] = {}

    @property
    def enabled(self):
        return bool(self.textures is not None and getattr(self.textures, "count", 0))

    def _key(self, base, view):
        return (str(base), view)

    def path(self, base, view="top"):
        key = self._key(base, view)
        if key in self._paths:
            return self._paths[key]
        image = None
        if self.enabled:
            try:
                image = (self.textures.get_side(base) if view == "side"
                         else self.textures.get(base))
            except Exception:
                image = None
        if image is None:
            self._paths[key] = None
            return None
        existing = self._image_paths.get(id(image))
        if existing is not None:
            self._paths[key] = existing
            return existing
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(base))[:60] or "block"
        out = self.directory / f"icon_{len(self._image_paths):03d}_{safe}_{view}.png"
        try:
            tile = image.resize((self.size, self.size), Image.NEAREST)
            tile.save(out, format="PNG", compress_level=6)
        except Exception:
            self._paths[key] = None
            return None
        self._image_paths[id(image)] = str(out)
        self._paths[key] = str(out)
        return self._paths[key]

    def same_sides(self, base):
        """True when the side and top views have identical artwork."""
        if not self.enabled:
            return True
        try:
            top = self.textures.get(base)
            side = self.textures.get_side(base)
        except Exception:
            return False
        if top is None or side is None:
            return True
        if top is side:
            return True
        if top.size != side.size:
            return False
        try:
            return top.tobytes() == side.tobytes()
        except Exception:
            return False

    def image(self, base, view="top", size_mm=4.5):
        path = self.path(base, view)
        if path:
            return RLImage(path, width=size_mm * mm, height=size_mm * mm,
                           lazy=2)
        rgb = resolve_color(base)
        if rgb is None:
            return Spacer(size_mm * mm, size_mm * mm)
        t = Table([[""]], colWidths=[size_mm * mm], rowHeights=[size_mm * mm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), rl_colors.HexColor(_hex(rgb))),
            ("BOX", (0, 0), (-1, -1), 0.35, color(RULE)),
        ]))
        return t


def _paper_image(page_w: int, page_h: int) -> Image.Image:
    """A very subtle warm paper gradient (no visible banding at print size)."""
    top = rl_colors.HexColor(PAPER)
    bottom = rl_colors.HexColor(PAPER_DEEP)
    grad = Image.new("RGB", (1, page_h))
    px = grad.load()
    for y in range(page_h):
        f = y / max(1, page_h - 1)
        px[0, y] = (int((top.red + (bottom.red - top.red) * f) * 255),
                    int((top.green + (bottom.green - top.green) * f) * 255),
                    int((top.blue + (bottom.blue - top.blue) * f) * 255))
    return grad.resize((page_w, page_h))


def _watermark_layer(page_w: int, page_h: int, text: str,
                     script_path: Optional[str]) -> Optional[Image.Image]:
    text = str(text or "").strip()
    if not text:
        return None
    regular = find_font_path()
    path = script_path or regular
    if not path:
        return None
    size = max(22, int(page_w * 0.042))
    try:
        font = ImageFont.truetype(path, size)
    except Exception:
        return None
    diag = int(math.hypot(page_w, page_h)) + 160
    layer = Image.new("RGBA", (diag, diag), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    try:
        text_w = int(draw.textlength(text, font=font))
    except Exception:
        text_w = size * max(1, len(text))
    step_x = max(text_w + 90, int(page_w * 0.30))
    step_y = max(int(page_h * 0.23), 70)
    cols = diag // step_x + 3
    rows = diag // step_y + 2
    fill = (82, 58, 36, 17)
    for row in range(rows):
        off = step_x // 2 if row % 2 else 0
        for col in range(cols):
            draw.text((col * step_x + off, row * step_y), text,
                      font=font, fill=fill)
    layer = layer.rotate(24, resample=Image.BICUBIC, expand=False)
    left = (diag - page_w) // 2
    top = (diag - page_h) // 2
    return layer.crop((left, top, left + page_w, top + page_h))


def _page_background(page_w: float, page_h: float, background,
                     watermark: Optional[str], script_path: Optional[str]):
    w, h = max(1, int(page_w)), max(1, int(page_h))
    paper = _paper_image(w, h)
    if background is not None:
        photo = cover_crop(background.convert("RGB"), w, h)
        # Keep the photograph atmospheric rather than letting it fight the
        # diagrams.  78% paper is enough to read 7 pt text.
        paper = Image.blend(photo, paper, 0.78)
    if watermark:
        layer = _watermark_layer(w, h, watermark, script_path)
        if layer is not None:
            paper = Image.alpha_composite(paper.convert("RGBA"), layer).convert("RGB")
    return paper


def _make_legend_preview(textures):
    samples = (
        ("spruce_stairs", "stairs:north:straight:bottom", "Stair N"),
        ("spruce_stairs", "stairs:east:straight:bottom", "Stair E"),
        ("oak_slab", "slab_bottom", "Slab low"),
        ("oak_slab", "slab_top", "Slab high"),
        ("oak_fence", "fence:1111", "Fence"),
        ("glass", "full", "Glass"),
        ("water", "full", "Water"),
    )
    palette = []
    for base, shape, _caption in samples:
        top = textures.get(base) if textures and getattr(textures, "count", 0) else None
        side = textures.get_side(base) if textures and getattr(textures, "count", 0) else None
        rgb = resolve_color(base) or (160, 160, 160)
        palette.append(RenderBlock(top=top, side=side, rgb=rgb, shape=shape,
                                   base=base))
    from .models import LayerSlice
    layer = LayerSlice(
        axis="y", layer_index=0, layer_coord=0,
        width=len(samples), height=1, rows=[list(range(len(samples)))],
        counts=Counter(), block_count=len(samples),
        orientation="Top view · north up · east right",
    )
    rendered = render_layer(layer, palette, scale=58, grid=False,
                            max_px=4096, max_pixels=8_000_000)
    return rendered.image, [s[2] for s in samples]


def _fit_description(text, styles, width, max_h):
    if not text.strip():
        return None
    for size in (10.0, 9.5, 9.0, 8.5, 8.0, 7.5):
        style = styles["cover_desc"].clone("desc-%s" % size)
        style.fontSize = size
        style.leading = size * 1.42
        p = Paragraph(esc_lines(text), style)
        _w, h = p.wrap(width, max_h)
        if h <= max_h:
            return p
    # Last resort: trim at a word boundary and mark the truncation honestly.
    words = text.split()
    while words:
        words.pop()
        candidate = " ".join(words).rstrip(" ,.;:") + "…"
        style = styles["cover_desc"].clone("desc-trim")
        style.fontSize = 7.5
        style.leading = 10.5
        p = Paragraph(esc_lines(candidate), style)
        _w, h = p.wrap(width, max_h)
        if h <= max_h:
            return p
    return None


def _stat_card(label, value, width, styles):
    t = Table([
        [Paragraph(value, styles["stat_number"])],
        [Paragraph(label.upper(), styles["stat_label"])],
    ], colWidths=[width], rowHeights=[None, None])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), color(CARD)),
        ("BOX", (0, 0), (-1, -1), 0.5, color(RULE)),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.2 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (0, 0), 2.2 * mm),
        ("BOTTOMPADDING", (0, 0), (0, 0), 0),
        ("TOPPADDING", (0, 1), (0, 1), 0),
        ("BOTTOMPADDING", (0, 1), (0, 1), 2.2 * mm),
    ]))
    return t


MAT_ICON_MM = 8.5
MAT_PAD_LEFT_MM = 2.0
MAT_ICON_GAP_MM = 0.8


def _material_card(store: IconStore, base, count, total, width, styles,
                   row_height=None):
    """One material tile.

    ``width`` is the *outer* width of the card.  Column widths are derived
    from it so the two texture cells and the text cell never overlap or push
    the card past the table column.  When rows are laid out, the caller
    measures the natural height and rebuilds the row at that exact height, so
    short and tall names share a tidy baseline without stretched white space.
    """
    same = store.same_sides(base)
    icon_a = store.image(base, "side", MAT_ICON_MM)
    icon_b = None if same else store.image(base, "top", MAT_ICON_MM)
    icon_col_a = (MAT_PAD_LEFT_MM + MAT_ICON_MM + 0.2) * mm
    icon_col_b = (MAT_ICON_GAP_MM + MAT_ICON_MM) * mm
    text_col = max(8 * mm, width - icon_col_a - icon_col_b)
    name = Paragraph(esc(pretty_name(base)), styles["mat_name"])
    pct = fmt_pct(100.0 * count / total) if total else "0%"
    meta = Paragraph(f"{plural(count, 'block')} · {pct}", styles["mat_meta"])
    text = Table([[name], [meta]], colWidths=[text_col],
                 rowHeights=[None, None])
    text.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 1.2 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0.8 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    cells = [[icon_a, "" if same else icon_b, text]]
    card = Table(cells, colWidths=[icon_col_a, icon_col_b, text_col],
                 rowHeights=[row_height] if row_height else None)
    style = [
        ("BACKGROUND", (0, 0), (-1, -1), color(CARD)),
        ("BOX", (0, 0), (-1, -1), 0.4, color(RULE)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (1, 0), "CENTER"),
        ("LEFTPADDING", (0, 0), (0, 0), MAT_PAD_LEFT_MM * mm),
        ("RIGHTPADDING", (0, 0), (0, 0), 0.2 * mm),
        ("LEFTPADDING", (1, 0), (1, 0), MAT_ICON_GAP_MM * mm),
        ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("LEFTPADDING", (2, 0), (2, 0), 0),
        ("RIGHTPADDING", (2, 0), (2, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6 * mm),
    ]
    if same:
        style += [
            ("SPAN", (0, 0), (1, 0)),
            ("LEFTPADDING", (0, 0), (1, 0), 0),
            ("RIGHTPADDING", (0, 0), (1, 0), 0),
        ]
    card.setStyle(TableStyle(style))
    return card


def _material_rows(items, cols, cell_w, pad, total, store, styles):
    """Lay material cards out in rows of equal height.

    Each row is measured at its natural height and then rebuilt with that
    fixed height.  This avoids both stretched rows (one-line next to
    three-line names) and clipped cards on long block names.
    """
    rows = []
    card_w = cell_w - pad
    for start in range(0, len(items), cols):
        chunk = items[start:start + cols]
        cards = [_material_card(store, name, count, total, card_w, styles)
                 for name, count in chunk]
        height = max((card.wrap(card_w, 10_000 * mm)[1] for card in cards),
                     default=0) + 0.2 * mm
        cards = [_material_card(store, name, count, total, card_w, styles,
                                row_height=height)
                 for name, count in chunk]
        while len(cards) < cols:
            cards.append(Spacer(card_w, height))
        rows.append((cards, height))
    return rows


def _cover_material_strip(regions, store, layout, styles):
    merged = Counter()
    for region in regions:
        merged.update(region.materials)
    limit = 4 if layout.portrait else 8
    items = sorted(merged.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    if not items:
        return []
    total = sum(region.blocks for region in regions) or sum(merged.values())
    cols = 2 if layout.portrait else 4
    gap = 2.5 * mm
    card_w = (layout.content_w - gap * (cols - 1)) / cols
    rows = _material_rows(items, cols, card_w, 2 * mm, total, store, styles)
    t = Table([row for row, _height in rows], colWidths=[card_w] * cols)
    t.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 1 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0.7 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0.7 * mm),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return [
        Paragraph("Main materials", styles["h3"]),
        Paragraph("By quantity across all regions. Percentages use the total block count.",
                  styles["caption"]),
        Spacer(1, 1.5 * mm), t,
    ]


def _legend_block(store, layout, styles, legend_w):
    try:
        image, captions = _make_legend_preview(store.textures)
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        img_w = legend_w
        img_h = img_w * image.height / max(1, image.width)
        preview = RLImage(io.BytesIO(buf.getvalue()), width=img_w, height=img_h)
        cap_cols = len(captions)
        cap_w = legend_w / cap_cols
        cap_style = styles["legend"].clone("legend_caption")
        cap_style.alignment = 1
        cap = Table([[Paragraph(c, cap_style) for c in captions]],
                    colWidths=[cap_w] * cap_cols)
        cap.setStyle(TableStyle([
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 1.2 * mm),
        ]))
        return [
            Paragraph("How to read the layers", styles["h3"]),
            Spacer(1, 1.2 * mm), preview, cap,
            Paragraph("Stairs: the red arrow is the facing direction and the dark "
                      "quadrant is the lower step. Slabs use a half-cell symbol "
                      "(low/high half). The ruler shows schematic world coordinates.",
                      styles["legend"]),
        ]
    except Exception:
        return []


def _notes_block(styles):
    bullets = [
        "One page = one layer. Layers are ordered bottom-up for horizontal "
        "slices, north-to-south for Z elevations and west-to-east for X elevations.",
        "Ruler numbers are world coordinates from the schematic, not local "
        "page numbers. Negative region origins are preserved.",
        "The sidebar lists every block type in that layer, with side and top "
        "textures and exact counts.",
        "Materials pages at the end summarise totals, percentages and texture "
        "references for the whole region.",
    ]
    items = [Paragraph("How to use this guide", styles["h3"]), Spacer(1, 1.5 * mm)]
    for text in bullets:
        items.append(Paragraph(esc(text), styles["body_small"], bulletText="•"))
        items.append(Spacer(1, 1.4 * mm))
    return items


def build_cover(document: Document, layout, styles, store, font):
    meta = document.meta
    regions = document.regions
    total_layers = sum(len(r.layers) for r in regions)
    total_blocks = sum(r.blocks for r in regions)
    all_types = set()
    for region in regions:
        all_types.update(region.materials)
    stats = [
        ("Regions", fmt_int(len(regions))),
        ("Layers", fmt_int(total_layers)),
        ("Blocks", fmt_int(total_blocks)),
        ("Types", fmt_int(len(all_types))),
    ]
    story = [Spacer(1, 2 * mm)]
    story.append(Paragraph("SAKE · 2D BUILD GUIDE", styles["kicker"]))
    story.append(Spacer(1, 1.2 * mm))
    story.append(Paragraph(esc(meta.title), styles["cover_title"]))
    story.append(Paragraph("A layer-by-layer Minecraft construction plan",
                           styles["cover_sub"]))
    story.extend(_arrow_rule())

    desc_w = layout.content_w * 0.78
    desc = _fit_description(meta.description, styles, desc_w, 24 * mm)
    if desc is None and not meta.description.strip():
        desc = Paragraph(
            "Build the model one layer at a time. Every layer page shows the "
            "blocks to place, their exact world coordinates, and a complete "
            "material sidebar. Print it, open it on a tablet, and tick off "
            "each layer as you go.",
            styles["cover_desc"])
    if desc is not None:
        # Paragraph.wrap() above only measured the text.  Inside a frame a
        # bare Paragraph re-wraps at the full frame width, which would turn
        # the introduction into 150-character lines.  The table pins the
        # measure to the readable column width used for measurement.
        desc_box = Table([[desc]], colWidths=[desc_w])
        desc_box.hAlign = "LEFT"
        desc_box.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(desc_box)
        story.append(Spacer(1, 5 * mm))

    gap = 3 * mm
    card_w = (layout.content_w - gap * 3) / 4
    cards = [_stat_card(label, value, card_w - 2 * mm, styles)
             for label, value in stats]
    stat_table = Table([cards], colWidths=[card_w] * 4,
                       rowHeights=[21 * mm])
    stat_table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 1 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(stat_table)
    story.append(Spacer(1, 2 * mm))

    story.append(Paragraph(esc(COPYRIGHT), styles["caption"]))
    story.append(Spacer(1, 4 * mm))

    story.extend(_cover_material_strip(regions, store, layout, styles))
    story.append(Spacer(1, 4 * mm))

    legend_w = layout.content_w * 0.62
    notes_w = layout.content_w - legend_w - 6 * mm
    legend = _legend_block(store, layout, styles, legend_w)
    notes = _notes_block(styles)
    bottom = Table([[legend, "", notes]],
                   colWidths=[legend_w, 6 * mm, notes_w])
    bottom.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(bottom)
    return story


def _layer_heading(region: RegionOutput, layer: LayerOutput, total: int,
                   sequence: int, layout, styles):
    left_kicker = Paragraph(
        f"LAYER {sequence:02d} / {total:02d}", styles["kicker"])
    left_title = Paragraph(esc(layer.label), styles["layer_title"])
    filled = "filled layers" if region.empty_layers else "layers"
    sub = (f"{sequence} of {total} {filled} · {region.order_note} · "
           f"{plural(layer.block_count, 'block')}")
    left_sub = Paragraph(esc(sub), styles["layer_sub"])

    right_kicker = Paragraph("REGION", styles["kicker"])
    right_name = Paragraph(esc(shorten(region.name, 38)), styles["sidebar_head"])
    b = region.bounds
    right_meta = Paragraph(
        f"{b.size_x}×{b.size_y}×{b.size_z} · {region.orientation}",
        styles["caption"])

    t = Table([
        [left_kicker, right_kicker],
        [left_title, right_name],
        [left_sub, right_meta],
    ], colWidths=[layout.content_w * 0.63, layout.content_w * 0.37])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return [t, Spacer(1, 2 * mm), _rule(), Spacer(1, 2.5 * mm)]


def _sidebar_items(layer, store, styles, width, max_rows):
    items = layer.top_blocks()
    shown = items[:max_rows]
    rows: list[list] = []
    icon_a_col = 4.4 * mm
    icon_b_col = (0.7 + 4.4) * mm
    text_col = max(12 * mm, width - icon_a_col - icon_b_col)
    for name, count in shown:
        same = store.same_sides(name)
        icon_a = store.image(name, "side", 4.4)
        icon_b = (Spacer(4.4 * mm, 4.4 * mm) if same
                  else store.image(name, "top", 4.4))
        name_w = max(8 * mm, text_col - 1.2 * mm - 8 * mm)
        text = Table([[
            Paragraph(esc(pretty_name(name)), styles["sidebar_item"]),
            Paragraph(f"{fmt_int(count)}×", styles["sidebar_count"]),
        ]], colWidths=[name_w, 8 * mm])
        text.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        item = Table([[icon_a, icon_b, text]],
                     colWidths=[icon_a_col, icon_b_col, text_col],
                     rowHeights=[8.6 * mm])
        item.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (1, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (0, 0), 0),
            ("RIGHTPADDING", (0, 0), (0, 0), 0),
            ("LEFTPADDING", (1, 0), (1, 0), 0.7 * mm),
            ("RIGHTPADDING", (1, 0), (1, 0), 0),
            ("LEFTPADDING", (2, 0), (2, 0), 1.2 * mm),
            ("RIGHTPADDING", (2, 0), (2, 0), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0.35 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0.35 * mm),
            ("LINEBELOW", (0, 0), (-1, -1), 0.3, color(RULE)),
        ]))
        rows.append([item])
    overflow = len(items) - len(shown)
    if overflow > 0:
        rows.append([Paragraph(
            f"… and {overflow} more type{'s' if overflow != 1 else ''} — see Materials",
            styles["caption"])])
    return rows, len(items)


def _sidebar_table(layer, store, styles, width, max_rows):
    rows, total_types = _sidebar_items(layer, store, styles, width, max_rows)
    header = [
        [Paragraph("Blocks in this layer", styles["sidebar_head"])],
        [Paragraph(f"{plural(layer.block_count, 'block')} · "
                   f"{plural(total_types, 'type')}", styles["caption"])],
        [Spacer(1, 1.5 * mm)],
    ]
    if not rows:
        rows = [[Paragraph("No blocks in this layer.", styles["caption"])]]
    table_rows = header + rows
    t = Table(table_rows, colWidths=[width])
    t.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def _layer_caption(region, layer, show_coords=True):
    b = region.bounds
    axis = region.axis
    if axis == "y":
        extent = f"X {b.min_x}…{b.max_x}  ·  Z {b.min_z}…{b.max_z}"
    elif axis == "z":
        extent = f"X {b.min_x}…{b.max_x}  ·  Y {b.min_y}…{b.max_y}"
    else:
        extent = f"Z {b.min_z}…{b.max_z}  ·  Y {b.min_y}…{b.max_y}"
    ruler = "ruler = world coordinates" if show_coords else "one cell = one block"
    return f"{region.orientation}  ·  {extent}  ·  {ruler}"


def _grid_block(image, caption, disp_w, layout, styles):
    """Center the drawing *and* its caption in the grid column.

    A plain list of flowables inside a ReportLab table cell is left-aligned:
    ``Image.hAlign`` is ignored there.  Narrow elevation slices then sit at
    the left edge with a large empty band before the sidebar.  A three-column
    wrapper with explicit spacer widths keeps the block visually centered on
    every paper size, while the caption stays under the drawing.
    """
    block_w = min(layout.grid_area_w, max(disp_w, 90 * mm))
    side = max(0.0, (block_w - disp_w) / 2)
    para = Paragraph(esc(caption), styles["caption"])
    zero = [
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    if side > 0.5:
        inner = Table([["", image, ""], [para, "", ""]],
                      colWidths=[side, disp_w, side])
        inner.setStyle(TableStyle(zero + [
            ("SPAN", (0, 1), (-1, 1)),
            ("ALIGN", (0, 1), (-1, 1), "LEFT"),
        ]))
    else:
        inner = Table([[image], [para]], colWidths=[disp_w])
        inner.setStyle(TableStyle(zero))
    outer_side = max(0.0, (layout.grid_area_w - block_w) / 2)
    if outer_side <= 0.5:
        return inner
    wrapper = Table([["", inner, ""]],
                    colWidths=[outer_side, block_w,
                               layout.grid_area_w - block_w - outer_side])
    wrapper.setStyle(TableStyle(zero))
    return wrapper


def build_layer_page(region, layer, total, sequence, layout, styles, store,
                     show_coords=True, show_grid=True):
    story = []
    story.extend(_layer_heading(region, layer, total, sequence, layout, styles))
    caption = _layer_caption(region, layer, show_coords)
    iw, ih = layer.pixel_size
    avail_h = layout.grid_area_h - layout.caption_h - 2 * mm
    k = max(0.001, min(layout.grid_area_w / max(1, iw),
                       avail_h / max(1, ih),
                       12 * mm / max(1, layer.cell_px)))
    disp_w, disp_h = iw * k, ih * k
    image = RLImage(layer.png_path, width=disp_w, height=disp_h, lazy=2)
    grid = _grid_block(image, caption, disp_w, layout, styles)

    if layout.portrait:
        story.append(grid)
        story.append(Spacer(1, 3 * mm))
        story.extend(_portrait_sidebar(layer, store, styles, layout,
                                       region.axis, show_coords=show_coords,
                                       show_grid=show_grid))
        return story

    row_h = 8.6 * mm
    header_h = 12 * mm
    note_h = 12 * mm
    max_rows = max(1, int((layout.grid_area_h - header_h - note_h) // row_h))
    sidebar = _sidebar_table(layer, store, styles, layout.sidebar_w, max_rows)
    note = _sidebar_note(layer, styles, region.axis, show_coords, show_grid)
    sidebar_box = [sidebar, Spacer(1, 2 * mm), note]
    outer = Table([[grid, "", sidebar_box]],
                  colWidths=[layout.grid_area_w, layout.gap, layout.sidebar_w])
    outer.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story.append(outer)
    return story


def _sidebar_note(layer, styles, axis, show_coords=True, show_grid=True):
    ruler = ("the ruler labels are world coordinates" if show_coords
             else "one cell is one block")
    if show_grid:
        note = "The grid marks blocks; " + ruler + "."
    else:
        note = ruler[0].upper() + ruler[1:] + "."
    if axis == "y" and any(name.endswith("_stairs") for name in layer.counts):
        note = "Red arrows show stair facing. " + note
    return Paragraph(note, styles["caption"])


def _portrait_sidebar(layer, store, styles, layout, axis, show_coords=True,
                      show_grid=True):
    """Two compact columns below the grid on portrait pages."""
    items = layer.top_blocks()
    total_types = len(items)
    if not items:
        return [
            Paragraph("Blocks in this layer", styles["sidebar_head"]),
            Paragraph("No blocks in this layer.", styles["caption"]),
            Spacer(1, 1 * mm),
            _sidebar_note(layer, styles, axis, show_coords, show_grid),
        ]
    row_h = 7.4 * mm
    header_h = 12 * mm
    max_rows_per_col = max(1, int((layout.sidebar_below_h - header_h) // row_h))
    max_total = max_rows_per_col * 2
    shown = items[:max_total]
    cols = [[], []]
    item_w = max(20 * mm, layout.content_w / 2 - 2 * mm)
    icon_a_col = 3.8 * mm
    icon_b_col = (0.5 + 3.8) * mm
    text_col = max(12 * mm, item_w - icon_a_col - icon_b_col)
    for idx, (name, count) in enumerate(shown):
        col = idx // max_rows_per_col
        if col > 1:
            break
        same = store.same_sides(name)
        icon_a = store.image(name, "side", 3.8)
        icon_b = (Spacer(3.8 * mm, 3.8 * mm) if same
                  else store.image(name, "top", 3.8))
        name_w = max(8 * mm, text_col - 1 * mm - 8 * mm)
        text = Table([[
            Paragraph(esc(pretty_name(name)), styles["sidebar_item"]),
            Paragraph(f"{fmt_int(count)}×", styles["sidebar_count"]),
        ]], colWidths=[name_w, 8 * mm])
        text.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        item = Table([[icon_a, icon_b, text]],
                     colWidths=[icon_a_col, icon_b_col, text_col],
                     rowHeights=[row_h])
        item.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (1, 0), "CENTER"),
            ("LEFTPADDING", (0, 0), (0, 0), 0),
            ("RIGHTPADDING", (0, 0), (0, 0), 0),
            ("LEFTPADDING", (1, 0), (1, 0), 0.5 * mm),
            ("RIGHTPADDING", (1, 0), (1, 0), 0),
            ("LEFTPADDING", (2, 0), (2, 0), 1 * mm),
            ("RIGHTPADDING", (2, 0), (2, 0), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0.3 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0.3 * mm),
            ("LINEBELOW", (0, 0), (-1, -1), 0.3, color(RULE)),
        ]))
        cols[col].append(item)
    left = Table([[x] for x in (cols[0] or [Spacer(1, 1)])],
                 colWidths=[item_w])
    right = Table([[x] for x in (cols[1] or [Spacer(1, 1)])],
                  colWidths=[item_w])
    for table in (left, right):
        table.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
        ]))
    overflow = total_types - len(shown)
    head = [Paragraph("Blocks in this layer", styles["sidebar_head"]),
            Paragraph(f"{plural(layer.block_count, 'block')} · "
                      f"{plural(total_types, 'type')}", styles["caption"]),
            Spacer(1, 1.2 * mm)]
    body = Table([[left, right]], colWidths=[layout.content_w / 2,
                                             layout.content_w / 2])
    body.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
    ]))
    result = head + [body]
    if overflow > 0:
        result.append(Paragraph(
            f"… and {overflow} more type{'s' if overflow != 1 else ''} — see Materials",
            styles["caption"]))
    result.append(Spacer(1, 1 * mm))
    result.append(_sidebar_note(layer, styles, axis, show_coords, show_grid))
    return result


def _materials_heading(region, page_index, page_total, layout, styles):
    kicker = ("MATERIALS" if page_total <= 1 else
              f"MATERIALS · {fmt_int(page_index)} / {fmt_int(page_total)}")
    left = [
        Paragraph(kicker, styles["kicker"]),
        Paragraph("Materials" if page_index == 1 else "Materials (continued)",
                  styles["h2"]),
        Paragraph(f"{esc(region.name)} · {plural(len(region.materials), 'type')} · "
                  f"{plural(region.blocks, 'block')}", styles["layer_sub"]),
    ]
    right = [
        Paragraph("REGION TOTAL", styles["kicker"]),
        Paragraph(plural(region.blocks, "block"), styles["sidebar_head"]),
        Paragraph("Sorted by quantity · share of region", styles["caption"]),
    ]
    t = Table([[left[0], right[0]], [left[1], right[1]], [left[2], right[2]]],
              colWidths=[layout.content_w * 0.63, layout.content_w * 0.37])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    return [t, Spacer(1, 2 * mm), _rule(), Spacer(1, 2.5 * mm)]


def _paginate_material_rows(rows, available, gap=0.7 * mm):
    """Split measured material rows into balanced pages.

    Returns a list of pages, each a list of table rows.  Greedy packing is
    used first; if it produces several pages, rows are redistributed so page
    counts differ by at most one grid row (10/10/9/9 rather than 11/11/11/5).
    Balanced chunks that would not fit fall back to the greedy result.
    """
    def paginate(limit):
        pages = []
        current = []
        used = 0.0
        for row, height in rows:
            need = height + gap
            if current and used + need > limit:
                pages.append(current)
                current = []
                used = 0.0
            current.append(row)
            used += need
        if current:
            pages.append(current)
        return pages

    pages = paginate(available)
    if len(pages) > 1:
        count = len(pages)
        base, extra = divmod(len(rows), count)
        sizes = [base + 1] * extra + [base] * (count - extra)
        balanced = []
        cursor = 0
        for size in sizes:
            chunk = rows[cursor:cursor + size]
            if not chunk:
                break
            need = sum(height + gap for _row, height in chunk)
            if need > available:
                balanced = []
                break
            balanced.append([row for row, _height in chunk])
            cursor += size
        if balanced and cursor == len(rows):
            pages = balanced
    return pages


def _materials_pages(region, layout, styles, store):
    items = sorted(region.materials.items(), key=lambda kv: (-kv[1], kv[0]))
    if not items:
        return [], 0
    cols = layout.materials_columns()
    gap = 2 * mm
    card_w = (layout.content_w - gap * (cols - 1)) / cols
    total = region.blocks or sum(region.materials.values())
    rows = _material_rows(items, cols, card_w, 1.4 * mm, total, store, styles)
    # Heading is ~20 mm and the explanatory footer ~9 mm; keep a visible
    # safety margin so a calculated page can never spill onto a second one.
    available = layout.content_h - 24 * mm - 11 * mm - 4 * mm
    pages = _paginate_material_rows(rows, available)

    result = []
    for page_no, page_rows in enumerate(pages, 1):
        story = _materials_heading(region, page_no, len(pages), layout, styles)
        t = Table(page_rows, colWidths=[card_w] * cols)
        t.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0.7 * mm),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0.7 * mm),
            ("TOPPADDING", (0, 0), (-1, -1), 0.35 * mm),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0.35 * mm),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(t)
        story.append(Spacer(1, 2 * mm))
        note = ("Icons show side and top textures; one icon means the texture "
                "is the same on every face.")
        largest = items[0]
        if page_no == 1:
            note += (f"  Largest item: {pretty_name(largest[0])} "
                     f"({plural(largest[1], 'block')}).")
        story.append(Paragraph(esc(note), styles["caption"]))
        result.append(story)
    return result, len(result)


def _page_label(meta, regions):
    return meta.title or "Minecraft build"


def build_pdf(out_path, document: Document, font: Optional[str] = None,
              textures=None, lock: bool = True) -> BuildStats:
    if font is None:
        font = register_fonts()
    styles = make_styles(font)
    regions = document.regions
    if not regions:
        raise ValueError("document has no regions")

    max_w = max(region.bounds.plane_size(region.axis)[0] for region in regions)
    max_h = max(region.bounds.plane_size(region.axis)[1] for region in regions)
    page_size = pick_page(max_w, max_h, document.page_mode)
    layout = make_layout(page_size)

    # Assign layer page numbers (cover is page 1).  Materials pages are
    # appended after all layer pages.
    page_cursor = 2
    for region in regions:
        region.page_start = page_cursor
        page_cursor += len(region.layers)

    with tempfile.TemporaryDirectory(prefix="litematic2pdf-pdf-") as tmp:
        tmp_path = Path(tmp)
        store = IconStore(textures, tmp_path)
        script_path = script_font_path()
        # The background is raster, so render it at 2× page size.  At 72 dpi a
        # photo would visibly soften behind 7 pt text; 144 dpi keeps it crisp
        # while costing only a few hundred kilobytes.
        bg = _page_background(round(layout.page_w * 2),
                              round(layout.page_h * 2),
                              document.background,
                              document.watermark, script_path)
        bg_path = tmp_path / "page-bg.jpg"
        bg.save(bg_path, format="JPEG", quality=88, optimize=True)
        bg_reader = ImageReader(str(bg_path))
        brand = FOOTER_BRAND
        title_for_header = shorten(_page_label(document.meta, regions), 78)

        def draw_footer(canvas_obj, total_pages):
            page = canvas_obj.getPageNumber()
            y = 6.8 * mm
            canvas_obj.saveState()
            canvas_obj.setStrokeColor(color(RULE))
            canvas_obj.setLineWidth(0.4)
            canvas_obj.line(layout.margin, y + 3.2 * mm,
                            layout.page_w - layout.margin, y + 3.2 * mm)
            canvas_obj.setFont(font, 6.7)
            canvas_obj.setFillColor(color(MUTED))
            canvas_obj.drawString(layout.margin, y, brand)
            canvas_obj.drawRightString(layout.page_w - layout.margin, y,
                                       f"{page} / {total_pages}")
            canvas_obj.setFont(font, 6.2)
            canvas_obj.setFillColor(color(FAINT))
            canvas_obj.drawCentredString(layout.page_w / 2, y, COPYRIGHT)
            canvas_obj.restoreState()

        def draw_bg(canvas_obj, doc):
            canvas_obj.saveState()
            canvas_obj.drawImage(bg_reader, 0, 0, layout.page_w, layout.page_h)
            if canvas_obj.getPageNumber() > 1:
                canvas_obj.setFont(font, 7.0)
                canvas_obj.setFillColor(color(MUTED))
                canvas_obj.drawString(layout.margin,
                                      layout.page_h - 9.2 * mm,
                                      title_for_header)
                canvas_obj.drawRightString(layout.page_w - layout.margin,
                                           layout.page_h - 9.2 * mm,
                                           "Layer-by-layer build guide")
                canvas_obj.setStrokeColor(color(RULE))
                canvas_obj.setLineWidth(0.35)
                canvas_obj.line(layout.margin, layout.page_h - 10.7 * mm,
                                layout.page_w - layout.margin,
                                layout.page_h - 10.7 * mm)
            canvas_obj.restoreState()
            draw_footer(canvas_obj, planned_pages)

        def fitted(content):
            # A single layer/material page must never spill onto an extra
            # page: the page count and outline depend on one flowable = one
            # page.  Shrinking by a few percent is preferable to a stray
            # blank page or clipped sidebar.  Normal pages are untouched.
            return KeepInFrame(layout.content_w, layout.content_h, content,
                               mode="shrink", hAlign="LEFT", vAlign="TOP")

        story = [
            Bookmark("Cover", 0),
            fitted(build_cover(document, layout, styles, store, font)),
            PageBreak(),
        ]

        layer_pages = 0
        page_started = False
        for region in regions:
            if not region.layers:
                continue
            if page_started:
                story.append(PageBreak())
            story.append(Bookmark(f"Region — {shorten(region.name, 40)}", 0))
            total = len(region.layers)
            for sequence, layer in enumerate(region.layers, 1):
                if sequence > 1:
                    story.append(PageBreak())
                story.append(Bookmark(
                    f"Layer {layer.label} — {shorten(region.name, 34)}", 1))
                story.append(fitted(build_layer_page(
                    region, layer, total, sequence, layout, styles, store,
                    show_coords=document.show_coords,
                    show_grid=document.show_grid)))
                layer_pages += 1
                page_started = True

        materials_pages = 0
        materials_started = False
        materials_cursor = 2 + layer_pages
        region_stats: list[RegionPageStats] = [
            RegionPageStats(
                name=region.name,
                layer_pages=len(region.layers),
                first_layer_page=region.page_start if region.layers else 0,
                materials_pages=0,
                first_materials_page=0,
            )
            for region in regions
        ]
        for stat_index, region in enumerate(regions):
            pages, count = _materials_pages(region, layout, styles, store)
            if not count:
                continue
            if not materials_started:
                if page_started:
                    story.append(PageBreak())
                story.append(Bookmark("Materials", 0))
            for page_no, page_story in enumerate(pages, 1):
                if materials_started:
                    story.append(PageBreak())
                story.append(Bookmark(
                    f"Materials — {shorten(region.name, 34)} "
                    f"({page_no}/{count})", 1))
                story.append(fitted(page_story))
                materials_pages += 1
                materials_started = True
                page_started = True
            previous = region_stats[stat_index]
            region_stats[stat_index] = RegionPageStats(
                name=previous.name,
                layer_pages=previous.layer_pages,
                first_layer_page=previous.first_layer_page,
                materials_pages=count,
                first_materials_page=materials_cursor,
            )
            materials_cursor += count

        planned_pages = 1 + layer_pages + materials_pages
        doc = SimpleDocTemplate(
            str(out_path), pagesize=page_size,
            leftMargin=layout.margin, rightMargin=layout.margin,
            topMargin=layout.margin, bottomMargin=layout.margin,
            title=f"{_page_label(document.meta, regions)} — Layer-by-layer Build Guide",
            author=AUTHOR,
            subject=COPYRIGHT,
            creator=f"{AUTHOR} / litematic2pdf",
            keywords="Minecraft, Litematica, schematic, build guide, PDF",
        )
        doc.build(story, onFirstPage=draw_bg, onLaterPages=draw_bg)
        locked = protect_pdf(
            out_path, enabled=lock, title=_page_label(document.meta, regions))
        size = Path(out_path).stat().st_size if Path(out_path).exists() else 0
        total_pages = int(getattr(doc, "page", 0) or planned_pages)
        return BuildStats(total_pages=total_pages, layer_pages=layer_pages,
                          materials_pages=materials_pages, page_size=page_size,
                          output_path=str(out_path), file_size=size,
                          locked=locked, regions=region_stats)

