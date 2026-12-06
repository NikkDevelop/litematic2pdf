"""Page geometry shared by the CLI, raster annotations and PDF builder.

Keeping these numbers in one module is important: the coordinate-ruler font
size is derived from the width the grid will occupy on paper, and the PDF must
use exactly the same fit calculation.
"""
from __future__ import annotations

from dataclasses import dataclass

from reportlab.lib.pagesizes import A2, A3, A4, landscape, portrait
from reportlab.lib.units import mm

PAGE_SIZES = {"a4": A4, "a3": A3, "a2": A2}


def pick_page(max_w_blocks: int, max_h_blocks: int, mode: str = "auto"):
    """Choose paper size/orientation from the largest slice plane."""
    big = max(max_w_blocks, max_h_blocks)
    if mode == "auto":
        base = A4 if big <= 64 else (A3 if big <= 140 else A2)
    else:
        base = PAGE_SIZES[mode]
    return landscape(base) if max_w_blocks >= max_h_blocks else portrait(base)


def page_margin(page_w: float, page_h: float) -> float:
    big = max(page_w, page_h)
    if big >= 1500:          # A2
        return 18 * mm
    if big >= 1100:          # A3
        return 16 * mm
    return 14 * mm


@dataclass(frozen=True)
class PageLayout:
    page_w: float
    page_h: float
    margin: float
    content_w: float
    content_h: float
    portrait: bool
    sidebar_w: float
    gap: float
    grid_area_w: float
    grid_area_h: float
    heading_h: float
    caption_h: float
    sidebar_below_h: float

    @property
    def page_size(self) -> tuple[float, float]:
        return self.page_w, self.page_h

    @property
    def content_left(self) -> float:
        return self.margin

    @property
    def content_bottom(self) -> float:
        return self.margin

    @property
    def content_top(self) -> float:
        return self.page_h - self.margin

    def materials_columns(self) -> int:
        if self.portrait:
            return 2
        return max(3, min(5, int(self.content_w // (62 * mm))))


def make_layout(page_size) -> PageLayout:
    page_w, page_h = page_size
    portrait_mode = page_h > page_w
    margin = page_margin(page_w, page_h)
    content_w = page_w - 2 * margin
    content_h = page_h - 2 * margin
    gap = 6 * mm
    heading_h = 27 * mm
    caption_h = 8 * mm
    if portrait_mode:
        sidebar_w = content_w
        grid_area_w = content_w
        sidebar_below_h = min(72 * mm, max(54 * mm, content_h * 0.24))
        grid_area_h = content_h - heading_h - caption_h - sidebar_below_h
    else:
        sidebar_w = min(82 * mm, max(48 * mm, content_w * 0.235))
        grid_area_w = content_w - sidebar_w - gap
        sidebar_below_h = 0
        grid_area_h = content_h - heading_h - caption_h
    return PageLayout(
        page_w=page_w, page_h=page_h, margin=margin,
        content_w=content_w, content_h=content_h, portrait=portrait_mode,
        sidebar_w=sidebar_w, gap=gap,
        grid_area_w=max(1.0, grid_area_w), grid_area_h=max(1.0, grid_area_h),
        heading_h=heading_h, caption_h=caption_h,
        sidebar_below_h=sidebar_below_h,
    )
