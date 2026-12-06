"""Raster rendering of one slice: block textures, shapes, grid and ruler.

The renderer is deliberately independent of reportlab.  It returns an RGBA
image with a transparent plot area, so the PDF page background (beige paper,
optional photo, subtle watermark) shows through air cells without duplicating
the background in every layer PNG.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from .blocks import resolve_color, shape_parts
from .errors import LitematicError
from .fonts import find_font_path
from .models import LayerSlice, RegionData
from .textures import cover_crop


@dataclass(frozen=True)
class RenderBlock:
    """Everything the rasterizer needs for one palette entry."""

    top: Optional[Image.Image]
    side: Optional[Image.Image]
    rgb: tuple[int, int, int]
    shape: str
    base: str = ""

    @property
    def has_texture(self) -> bool:
        return self.top is not None or self.side is not None


RenderPalette = list[Optional[RenderBlock]]


@dataclass
class RenderedLayer:
    image: Image.Image
    block_count: int
    cell_px: int


def build_palette(region: RegionData, textures=None) -> RenderPalette:
    """Convert a :class:`RegionData` palette to render entries.

    ``textures`` is a :class:`~litematic2pdf.textures.TextureSet` or ``None``.
    Air entries stay ``None`` so the hot loop can skip them cheaply.
    """
    use_textures = bool(textures is not None and getattr(textures, "count", 0))
    out: RenderPalette = []
    for entry in region.palette:
        if entry is None:
            out.append(None)
            continue
        top = textures.get(entry.base) if use_textures else None
        side = textures.get_side(entry.base) if use_textures else None
        if top is None and side is not None:
            top = side
        if side is None and top is not None:
            side = top
        rgb = resolve_color(entry.base) or (160, 160, 160)
        out.append(RenderBlock(top=top, side=side, rgb=rgb,
                               shape=entry.shape, base=entry.base))
    return out


def cap_cell_scale(width: int, height: int, requested: int,
                   max_px: int = 8192, max_pixels: int = 32_000_000) -> int:
    """Largest integer pixels-per-cell that respects both caps.

    The old implementation multiplied by ``min(1, max_px/max_dim)``, which
    capped only the *requested* scale and could still produce an oversized
    image when ``scale`` was already large.  Both the side and the total area
    are capped here.  The result is never below one pixel per cell; a plane
    that cannot fit at 1 px/cell is rejected with a clear error instead of
    silently exhausting memory.
    """
    if width <= 0 or height <= 0:
        raise ValueError("layer width and height must be positive")
    if width * height > max_pixels:
        raise LitematicError(
            f"слой {width}×{height} = {width * height:,} клеток: даже при "
            f"1 px/блок нужна площадь {width * height:,} px², а лимит "
            f"--max-pixels={max_pixels:,}. Уменьшите регион, смените ось "
            "или увеличьте лимит."
        )
    if max_px < max(width, height):
        raise LitematicError(
            f"слой {width}×{height} не помещается в --max-size {max_px} px "
            "даже при 1 px/блок. Увеличьте --max-size или уменьшите регион."
        )
    requested = max(1, int(requested))
    side_cap = max(1, max_px // max(width, height))
    area_cap = max(1, math.isqrt(max_pixels // (width * height)))
    return max(1, min(requested, side_cap, area_cap))


def _tile(texture: Image.Image, s: int) -> Image.Image:
    if texture.size == (s, s):
        return texture
    return texture.resize((s, s), Image.NEAREST)


def _shade(tile: Image.Image, factor: float) -> Image.Image:
    return ImageEnhance.Brightness(tile).enhance(factor)


def _draw_stair_arrow(draw: ImageDraw.ImageDraw, facing: str,
                      left: int, top: int, s: int) -> None:
    dx, dy = {
        "north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)
    }.get(facing, (0, -1))
    mx, my = left + s / 2.0, top + s / 2.0
    a = s * 0.23
    tip = (mx + dx * a, my + dy * a)
    tail = (mx - dx * a, my - dy * a)
    width = max(1, s // 13)
    # A pale halo keeps the arrow readable on dark and busy textures, but
    # stays narrower than a whole plank so the schematic texture remains
    # visible.  The arrow is a direction cue, not the dominant graphic.
    draw.line([tail, tip], fill=(255, 250, 240, 185), width=width + 2)
    draw.line([tail, tip], fill=(181, 42, 38, 235), width=width)
    hl = s * 0.16
    px, py = -dy, dx
    for side in (1, -1):
        end = (tip[0] - dx * hl + px * hl * 0.62 * side,
               tip[1] - dy * hl + py * hl * 0.62 * side)
        draw.line([tip, end], fill=(255, 250, 240, 185), width=width + 2)
        draw.line([tip, end], fill=(181, 42, 38, 235), width=width)


def render_layer(layer: LayerSlice, palette: RenderPalette, scale: int = 24,
                 grid: bool = True, max_px: int = 8192,
                 max_pixels: int = 32_000_000, view: str | None = None,
                 background: Image.Image | None = None) -> RenderedLayer:
    """Render one :class:`LayerSlice` to an RGBA image.

    ``view`` defaults to ``"top"`` for horizontal slices and ``"side"`` for
    elevations.  Textures are cropped to the sub-shapes returned by
    ``blocks.shape_parts``; no full-image shading layer is allocated.
    """
    width, height = layer.width, layer.height
    s = cap_cell_scale(width, height, scale, max_px=max_px,
                       max_pixels=max_pixels)
    view = view or ("top" if layer.axis == "y" else "side")
    w_px, h_px = width * s, height * s

    if background is not None:
        img = cover_crop(background.convert("RGB"), w_px, h_px).convert("RGBA")
        veil = Image.new("RGBA", (w_px, h_px), (255, 255, 255, 76))
        img = Image.alpha_composite(img, veil)
    else:
        img = Image.new("RGBA", (w_px, h_px), (0, 0, 0, 0))

    tile_cache: dict[tuple[int, int], Image.Image] = {}
    dark_cache: dict[tuple[int, int], Image.Image] = {}
    count = 0
    stairs: list[tuple[str, int, int]] = []

    for row_idx, row in enumerate(layer.rows):
        cy = row_idx * s
        for col_idx, pi in enumerate(row):
            entry = palette[pi]
            if entry is None:
                continue
            count += 1
            cx = col_idx * s
            parts = shape_parts(entry.shape, s, view=view, axis=layer.axis)
            texture = entry.side if view == "side" else entry.top
            if texture is None:
                texture = entry.side or entry.top
            if texture is not None:
                key = (id(texture), s)
                tile = tile_cache.get(key)
                if tile is None:
                    tile = _tile(texture, s)
                    tile_cache[key] = tile
                dark = dark_cache.get(key)
                if dark is None:
                    dark = _shade(tile, 0.58)
                    dark_cache[key] = dark
                for rx, ry, rw, rh, is_dark in parts:
                    if rw <= 0 or rh <= 0:
                        continue
                    source = dark if is_dark else tile
                    part = source.crop((rx, ry, rx + rw, ry + rh))
                    img.alpha_composite(part, (cx + rx, cy + ry))
            else:
                for rx, ry, rw, rh, is_dark in parts:
                    if rw <= 0 or rh <= 0:
                        continue
                    rgb = entry.rgb
                    if is_dark:
                        rgb = tuple(int(v * 0.52) for v in rgb)
                    draw = ImageDraw.Draw(img)
                    draw.rectangle((cx + rx, cy + ry,
                                    cx + rx + rw - 1, cy + ry + rh - 1),
                                   fill=(*rgb, 255))
            if entry.shape.startswith("stairs:"):
                stairs.append((entry.shape.split(":")[1], cx, cy))

    if grid and s >= 3:
        overlay = Image.new("RGBA", (w_px, h_px), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(overlay)
        line_w = max(1, s // 28)
        for gx in range(s, w_px, s):
            gdraw.line([(gx, 0), (gx, h_px)], fill=(0, 0, 0, 40), width=line_w)
        for gy in range(s, h_px, s):
            gdraw.line([(0, gy), (w_px, gy)], fill=(0, 0, 0, 40), width=line_w)
        gdraw.rectangle([0, 0, w_px - 1, h_px - 1],
                        outline=(0, 0, 0, 115), width=max(1, s // 40))
        img = Image.alpha_composite(img, overlay)

    if view == "top" and stairs and s >= 10:
        adraw = ImageDraw.Draw(img)
        for facing, cx, cy in stairs:
            _draw_stair_arrow(adraw, facing, cx, cy, s)

    return RenderedLayer(image=img, block_count=count, cell_px=s)


def _label_font(font_path: str | None, size: int):
    if font_path:
        try:
            return ImageFont.truetype(font_path, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10
        return ImageFont.load_default()


def _nice_stride(cell_px: int, min_label_px: int) -> int:
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000):
        if step * cell_px >= min_label_px:
            return step
    return 5000


def _ticks(start: int, count: int, stride: int,
           min_gap: int = 1) -> list[tuple[int, int]]:
    """Return (cell offset, world coordinate) labels at round coordinates."""
    positions = []
    for offset in range(count):
        world = start + offset
        if world % stride == 0:
            positions.append((offset, world))
    # always include the ends when the round ticks are missing or sparse
    if not positions or positions[0][0] > 0:
        positions.insert(0, (0, start))
    if positions[-1][0] < count - 1:
        positions.append((count - 1, start + count - 1))
    kept: list[tuple[int, int]] = []
    for offset, world in positions:
        if kept and offset - kept[-1][0] < min_gap:
            continue
        kept.append((offset, world))
    return kept


def _ticks_desc(top: int, count: int, stride: int,
                min_gap: int = 1) -> list[tuple[int, int]]:
    """Like :func:`_ticks` but values decrease down the image (elevations)."""
    positions = []
    for offset in range(count):
        world = top - offset
        if world % stride == 0:
            positions.append((offset, world))
    if not positions or positions[0][0] > 0:
        positions.insert(0, (0, top))
    if positions[-1][0] < count - 1:
        positions.append((count - 1, top - count + 1))
    kept: list[tuple[int, int]] = []
    for offset, world in positions:
        if kept and offset - kept[-1][0] < min_gap:
            continue
        kept.append((offset, world))
    return kept


def annotate_coordinates(image: Image.Image, layer: LayerSlice,
                          cell_px: int, display_width_pt: float = 600.0,
                          label_pt: float = 7.5,
                          font_path: str | None = None) -> Image.Image:
    """Add a real world-coordinate ruler around a rendered plot.

    Labels are the schematic's world coordinates (never local 1-based cell
    numbers), and they live in reserved margins so they cannot cover blocks.
    ``display_width_pt`` is the width the image will occupy in the PDF; the
    font size is derived from it, keeping labels at roughly ``label_pt`` on
    paper regardless of raster resolution.
    """
    width, height = layer.width, layer.height
    w_px, h_px = width * cell_px, height * cell_px
    target_px = max(6, int(round(label_pt * w_px / max(1.0, display_width_pt))))
    font_px = max(6, min(30, target_px))
    font = _label_font(font_path or find_font_path(), font_px)

    h_name, v_name = layer.axis_names
    h_start = layer.horizontal_start
    v_top = layer.vertical_top
    vertical_up = layer.axis != "y"
    h_values = [h_start, h_start + width - 1]
    v_values = ([v_top, v_top - height + 1] if vertical_up
                else [v_top, v_top + height - 1])

    max_text = max([len(str(v)) for v in h_values + v_values] + [1])
    text_w = max(1, int(font.getlength("9" * max_text)))
    left = max(20, text_w + 9)
    bottom = font_px + 10
    right = max(text_w // 2 + 6, 8)
    top = font_px + 9

    canvas = Image.new("RGBA", (w_px + left + right, h_px + top + bottom),
                       (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    band = (251, 248, 240, 232)
    plot_x, plot_y = left, top
    draw.rectangle((0, plot_y, left - 1, plot_y + h_px - 1), fill=band)
    draw.rectangle((plot_x, plot_y + h_px, plot_x + w_px - 1,
                    plot_y + h_px + bottom - 1), fill=band)
    draw.rectangle((0, 0, canvas.width - 1, plot_y - 1), fill=band)
    draw.rectangle((0, plot_y + h_px, left - 1, plot_y + h_px + bottom - 1),
                   fill=band)
    canvas.alpha_composite(image, (plot_x, plot_y))

    ink = (58, 50, 41, 255)
    muted = (117, 103, 84, 255)
    rule = (151, 132, 104, 220)
    draw.rectangle((plot_x, plot_y, plot_x + w_px - 1,
                    plot_y + h_px - 1), outline=rule, width=1)
    draw.line((left - 1, plot_y, left - 1, plot_y + h_px), fill=rule)
    draw.line((plot_x, plot_y + h_px, plot_x + w_px, plot_y + h_px), fill=rule)

    # horizontal ruler
    h_stride = _nice_stride(cell_px, text_w + 8)
    h_gap = max(1, int(math.ceil((text_w + 8) / max(1, cell_px))))
    for offset, world in _ticks(h_start, width, h_stride, h_gap):
        cx = plot_x + offset * cell_px + cell_px / 2.0
        draw.line((plot_x + offset * cell_px, plot_y + h_px,
                   plot_x + offset * cell_px, plot_y + h_px + 4), fill=rule)
        draw.text((cx, plot_y + h_px + 5), str(world), font=font,
                  fill=ink, anchor="ma")

    # vertical ruler
    v_stride = _nice_stride(cell_px, font_px + 7)
    v_gap = max(1, int(math.ceil((font_px + 7) / max(1, cell_px))))
    vertical = (_ticks_desc(v_top, height, v_stride, v_gap) if vertical_up
                else _ticks(v_top, height, v_stride, v_gap))
    for offset, world in vertical:
        cy = plot_y + offset * cell_px + cell_px / 2.0
        draw.line((plot_x - 4, plot_y + offset * cell_px,
                   plot_x, plot_y + offset * cell_px), fill=rule)
        draw.text((plot_x - 6, cy), str(world), font=font,
                  fill=ink, anchor="rm")
    draw.text((4, 2), f"{v_name} {'↑' if vertical_up else '↓'}",
              font=font, fill=muted, anchor="la")
    draw.text((canvas.width - 4, 2), f"{h_name} →",
              font=font, fill=muted, anchor="ra")
    return canvas
