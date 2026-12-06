"""Decoding of Litematica ``.litematic`` NBT files.

The parser is deliberately conservative: structural problems are reported
with the region name and enough context to locate the bad data.  Decoding is
separated from colour/texture lookup so the same region model can be used by
the renderer, the PDF layer and diagnostic tools.

Litematica stores block states in y-major order::

    index = x + z * size_x + y * size_x * size_z

For a region selected from its maximum corner, ``Size`` is negative and the
minimum corner is ``Position + Size + 1`` (inclusive coordinates).  Keeping
that formula in :class:`~litematic2pdf.models.Bounds` avoids the classic
off-by-one shift on negative selections.
"""
from __future__ import annotations

import array
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import nbtlib

from .errors import LitematicError
from .models import Bounds, RegionData, palette_from_raw


def load_litematic(path):
    """Load an NBT root from a .litematic file (gzip or uncompressed)."""
    path = Path(path)
    if not path.exists():
        raise LitematicError(f"файл не найден: {path}")
    if not path.is_file():
        raise LitematicError(f"это не файл: {path}")
    if path.stat().st_size == 0:
        raise LitematicError(f"{path.name}: пустой файл")

    # Litematica always writes gzip, but some converters/tools write plain
    # NBT.  Sniff the magic instead of trying both decoders and reporting a
    # misleading "not gzip" error for a truncated compressed file.
    with path.open("rb") as fh:
        magic = fh.read(2)
    gzipped = magic == b"\x1f\x8b"
    try:
        root = nbtlib.File.load(str(path), gzipped=gzipped)
    except Exception as exc:
        kind = "сжатый gzip" if gzipped else "несжатый"
        raise LitematicError(
            f"{path.name}: не читается как NBT ({kind}): {exc}. "
            "Убедитесь, что это файл .litematic из мода Litematica."
        ) from None
    if "Regions" not in root:
        raise LitematicError(
            f"{path.name}: это NBT-файл, но без раздела Regions. "
            "Похоже, это .schem/.schematic, а не .litematic. "
            "Сконвертируйте схему через Litematica в .litematic."
        )
    return root


def tag_vector3(tag):
    """Size/Position can be an IntArray or a Compound ``{x,y,z}``."""
    if isinstance(tag, nbtlib.tag.Compound):
        try:
            return [int(tag["x"]), int(tag["y"]), int(tag["z"])]
        except KeyError as exc:
            raise ValueError(f"в векторе нет компонента {exc}") from None
    try:
        values = [int(v) for v in tag]
    except TypeError:
        raise ValueError(f"ожидался вектор из 3 чисел, получено {tag!r}") from None
    if len(values) != 3:
        raise ValueError(f"ожидалось 3 числа, найдено {len(values)}")
    return values


def region_tag(root, region_name):
    regions = root.get("Regions")
    if not regions or region_name not in regions:
        available = ", ".join(str(n) for n in (regions or {}))
        raise LitematicError(
            f"регион '{region_name}' не найден; доступные: {available or 'нет'}"
        )
    return regions[region_name]


@dataclass(frozen=True)
class RegionInfo:
    """Cheap metadata for --list-regions / validation, without decoding blocks."""

    name: str
    bounds: Bounds
    palette_size: int
    long_count: int

    @property
    def volume(self) -> int:
        return self.bounds.volume

    def summary(self) -> str:
        b = self.bounds
        return (f"{b.size_x}x{b.size_y}x{b.size_z} "
                f"({b.min_x}..{b.max_x}, {b.min_y}..{b.max_y}, "
                f"{b.min_z}..{b.max_z})")


def read_region_info(root, region_name) -> RegionInfo:
    region = region_tag(root, region_name)
    for tag in ("Size", "BlockStatePalette"):
        if tag not in region:
            raise LitematicError(
                f"регион '{region_name}': нет тега {tag} — файл повреждён"
            )
    try:
        size = tag_vector3(region["Size"])
        pos = tag_vector3(region.get("Position", [0, 0, 0]))
    except (KeyError, ValueError, TypeError) as exc:
        raise LitematicError(
            f"регион '{region_name}': битые Size/Position ({exc})"
        ) from None
    bounds = Bounds.from_litematica(pos, size)
    if bounds.volume <= 0:
        raise LitematicError(f"регион '{region_name}': нулевой размер {size}")
    return RegionInfo(
        name=region_name,
        bounds=bounds,
        palette_size=len(region["BlockStatePalette"]),
        long_count=len(region["BlockStates"]) if "BlockStates" in region else 0,
    )


def list_regions(root) -> list[RegionInfo]:
    """Return metadata for every region in file order."""
    return [read_region_info(root, name) for name in root.get("Regions", {})]


def parse_region(root, region_name, max_volume: Optional[int] = None) -> Optional[RegionData]:
    """Decode one region.

    Returns ``None`` for harmless empty/degenerate regions, raises
    :class:`LitematicError` for corrupt structures.  ``max_volume`` is
    checked *before* the block array is decoded, so a corrupt or huge
    schematic cannot allocate gigabytes just to be rejected afterwards.
    """
    info = read_region_info(root, region_name)
    bounds = info.bounds
    total = bounds.volume
    if max_volume is not None and total > max_volume:
        raise LitematicError(
            f"регион '{region_name}': объём {total:,} блоков превышает лимит "
            f"{max_volume:,}. Уменьшите выделение в Litematica или используйте "
            f"--force (потребуется много времени и памяти)"
        )

    region = region_tag(root, region_name)
    raw_palette = list(region["BlockStatePalette"])
    palette = palette_from_raw(raw_palette)
    if not palette or all(entry is None for entry in palette):
        return None

    if "BlockStates" not in region or len(region["BlockStates"]) == 0:
        raise LitematicError(
            f"регион '{region_name}': нет BlockStates — файл повреждён"
        )
    longs = region["BlockStates"]
    bits = max(2, (len(palette) - 1).bit_length())
    mask = (1 << bits) - 1
    needed = (total * bits + 63) // 64
    if len(longs) < needed:
        raise LitematicError(
            f"регион '{region_name}': BlockStates короче, чем нужно "
            f"({len(longs)} < {needed}) — файл обрезан или повреждён"
        )

    last = len(palette) - 1
    # 4 bytes per block is enough for any palette a .litematic can hold.
    # NBT longs are signed; masking each word to 64 bits before shifting is
    # essential, otherwise the high bit turns into a negative Python int.
    word_mask = 0xFFFFFFFFFFFFFFFF
    indices = array.array("I")
    append = indices.append
    for i in range(total):
        start = i * bits
        li = start >> 6
        off = start & 63
        value = (int(longs[li]) & word_mask) >> off
        if off + bits > 64:
            value |= (int(longs[li + 1]) & word_mask) << (64 - off)
        value &= mask
        if value > last:
            raise LitematicError(
                f"регион '{region_name}': индекс блока {value} вне палитры "
                f"(0..{last}) — файл повреждён"
            )
        append(value)

    return RegionData(name=region_name, bounds=bounds, palette=palette,
                      indices=indices)


def layer_plan(axis, sx, sy, sz):
    """Compatibility helper: return (width, height, count, index_func).

    New code should use :class:`~litematic2pdf.models.Bounds` and
    :func:`litematic2pdf.models.slice_region`; this function is kept for
    small scripts and tests that only need the flat index formula.
    """
    if axis == "y":
        def idx(x, y, l):
            return x + y * sx + l * sx * sz
        return sx, sz, sy, idx
    if axis == "z":
        def idx(x, y, l):
            return x + l * sx + y * sx * sz
        return sx, sy, sz, idx
    def idx(x, y, l):
        return l + x * sx + y * sx * sz
    return sz, sy, sx, idx
