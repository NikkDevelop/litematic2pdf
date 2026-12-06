"""Core data model shared by the parser, slicer and renderer.

Keeping the world-space geometry in one place is important: the layer
renderer, the coordinate ruler and the PDF captions all have to agree about
which schematic cell is shown where.  A single :class:`Bounds` object is the
source of truth for that mapping.

Coordinate convention
---------------------
Minecraft/Litematica stores block states in ``y``-major order::

    index = x + z * size_x + y * size_x * size_z

The image is always built top-to-bottom.  For horizontal layers (``axis=y``)
row 0 is the *north* edge (minimum Z).  For vertical slices (``axis=x/z``)
row 0 is the highest Y, because walls are normally viewed/printed with the
ground at the bottom.
"""
from __future__ import annotations

import array
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .blocks import AIR_NAMES, block_shape


Axis = str
VALID_AXES = ("y", "x", "z")


def normalize_axis(axis: str) -> str:
    axis = str(axis).lower()
    if axis not in VALID_AXES:
        raise ValueError(f"unknown slice axis {axis!r}; expected one of {VALID_AXES}")
    return axis


@dataclass(frozen=True)
class Bounds:
    """Inclusive world-space bounding box of a schematic region."""

    min_x: int
    min_y: int
    min_z: int
    size_x: int
    size_y: int
    size_z: int

    @classmethod
    def from_litematica(cls, position: Sequence[int], size: Sequence[int]) -> "Bounds":
        """Build bounds from Litematica's signed Position/Size pair.

        Litematica writes a negative size when the player selected the box
        from the maximum corner back towards the minimum corner.  In that
        case the minimum corner is ``position + size + 1`` (not
        ``position + size``): the ``+1`` is an inclusive-coordinate detail
        that is easy to miss and shifts every block by one.
        """
        if len(position) != 3 or len(size) != 3:
            raise ValueError("position and size must each contain exactly three values")
        px, py, pz = (int(v) for v in position)
        raw = tuple(int(v) for v in size)
        mins = [pos + (value + 1 if value < 0 else 0)
                for pos, value in zip((px, py, pz), raw)]
        sizes = [abs(value) for value in raw]
        return cls(mins[0], mins[1], mins[2], sizes[0], sizes[1], sizes[2])

    @property
    def max_x(self) -> int:
        return self.min_x + self.size_x - 1

    @property
    def max_y(self) -> int:
        return self.min_y + self.size_y - 1

    @property
    def max_z(self) -> int:
        return self.min_z + self.size_z - 1

    @property
    def volume(self) -> int:
        return self.size_x * self.size_y * self.size_z

    @property
    def size(self) -> tuple[int, int, int]:
        return (self.size_x, self.size_y, self.size_z)

    @property
    def min_corner(self) -> tuple[int, int, int]:
        return (self.min_x, self.min_y, self.min_z)

    @property
    def max_corner(self) -> tuple[int, int, int]:
        return (self.max_x, self.max_y, self.max_z)

    def layer_coord(self, axis: Axis, layer: int) -> int:
        axis = normalize_axis(axis)
        if axis == "y":
            return self.min_y + layer
        if axis == "z":
            return self.min_z + layer
        return self.min_x + layer

    def plane_size(self, axis: Axis) -> tuple[int, int]:
        """Return (width, height) in cells for a slice plane."""
        axis = normalize_axis(axis)
        if axis == "y":
            return self.size_x, self.size_z
        if axis == "z":
            return self.size_x, self.size_y
        return self.size_z, self.size_y

    def layer_count(self, axis: Axis) -> int:
        axis = normalize_axis(axis)
        return {"y": self.size_y, "z": self.size_z, "x": self.size_x}[axis]

    def world_cell(self, axis: Axis, layer: int, col: int, row: int) -> tuple[int, int, int]:
        """Map an image cell (col, row) to its world coordinate.

        ``row`` is measured from the top of the image.  Horizontal layers
        use north-up; elevations use high-Y-up.  The result is the actual
        schematic coordinate, including a possibly negative region origin.
        """
        axis = normalize_axis(axis)
        if axis == "y":
            return (self.min_x + col, self.min_y + layer, self.min_z + row)
        if axis == "z":
            return (self.min_x + col, self.max_y - row, self.min_z + layer)
        return (self.min_x + layer, self.max_y - row, self.min_z + col)

    def axis_names(self, axis: Axis) -> tuple[str, str]:
        """(horizontal, vertical) world-axis names for a slice view."""
        axis = normalize_axis(axis)
        if axis == "y":
            return "X", "Z"
        if axis == "z":
            return "X", "Y"
        return "Z", "Y"

    def orientation_note(self, axis: Axis) -> str:
        axis = normalize_axis(axis)
        if axis == "y":
            return "Top view · north up · east right"
        if axis == "z":
            return "Elevation along Z · +Y up · +X right"
        return "Elevation along X · +Y up · +Z right"


@dataclass(frozen=True)
class BlockState:
    """One palette entry: a block id plus the state properties we use."""

    name: str                 # full id, e.g. minecraft:spruce_stairs
    base: str                 # id without namespace, e.g. spruce_stairs
    props: dict[str, str]
    shape: str = "full"       # render geometry, see blocks.block_shape

    @property
    def is_air(self) -> bool:
        return self.base in AIR_NAMES

    @property
    def display_name(self) -> str:
        from .blocks import pretty_name
        return pretty_name(self.base)


@dataclass
class RegionData:
    """Decoded region in internal (y-major) order."""

    name: str
    bounds: Bounds
    palette: list[Optional[BlockState]]
    indices: array.array

    @property
    def volume(self) -> int:
        return self.bounds.volume

    @property
    def non_air_blocks(self) -> int:
        """Number of placed (non-air) blocks in the region."""
        palette = self.palette
        return sum(1 for index in self.indices if palette[index] is not None)

    def block_at(self, x: int, y: int, z: int) -> Optional[BlockState]:
        """Return the palette entry at a *local* 0-based coordinate."""
        b = self.bounds
        if not (0 <= x < b.size_x and 0 <= y < b.size_y and 0 <= z < b.size_z):
            return None
        index = x + z * b.size_x + y * b.size_x * b.size_z
        return self.palette[self.indices[index]]

    def material_shapes(self) -> dict[str, str]:
        """Representative render shape for each base block name."""
        out: dict[str, str] = {}
        for entry in self.palette:
            if entry is None:
                continue
            out.setdefault(entry.base, entry.shape)
        return out


@dataclass
class LayerSlice:
    """One rendered slice: palette indices arranged top-to-bottom."""

    axis: str
    layer_index: int
    layer_coord: int
    width: int
    height: int
    rows: list[list[int]]
    counts: Counter
    block_count: int
    region_name: str = ""
    orientation: str = ""
    bounds: Optional[Bounds] = None

    def flat_indices(self) -> Iterable[int]:
        for row in self.rows:
            yield from row

    @property
    def horizontal_start(self) -> int:
        """World coordinate of the first image column."""
        if self.bounds is None:
            return 0
        return self.bounds.min_z if self.axis == "x" else self.bounds.min_x

    @property
    def vertical_top(self) -> int:
        """World coordinate of the first image row."""
        if self.bounds is None:
            return 0
        if self.axis == "y":
            return self.bounds.min_z
        return self.bounds.max_y

    @property
    def axis_names(self) -> tuple[str, str]:
        return self.bounds.axis_names(self.axis) if self.bounds else ("X", "Z")


def slice_region(region: RegionData, axis: Axis) -> Iterable[LayerSlice]:
    """Yield every slice of a region in build order.

    ``axis='y'`` is bottom-up, ``axis='z'`` is north-to-south and
    ``axis='x'`` is west-to-east.  The image row order is independent of the
    build order; see :meth:`Bounds.world_cell`.
    """
    axis = normalize_axis(axis)
    b = region.bounds
    width, height = b.plane_size(axis)
    sx, sy, sz = b.size
    indices = region.indices
    palette = region.palette

    def counts_for(rows: list[list[int]]) -> tuple[Counter, int]:
        counts: Counter = Counter()
        total = 0
        for row in rows:
            for pi in row:
                entry = palette[pi]
                if entry is not None:
                    counts[entry.base] += 1
                    total += 1
        return counts, total

    for layer in range(b.layer_count(axis)):
        rows: list[list[int]] = []
        if axis == "y":
            base = layer * sx * sz
            for z in range(sz):
                start = base + z * sx
                rows.append(list(indices[start:start + sx]))
        elif axis == "z":
            for y in range(sy - 1, -1, -1):
                start = layer * sx + y * sx * sz
                rows.append(list(indices[start:start + sx]))
        else:  # axis == "x"
            for y in range(sy - 1, -1, -1):
                start = layer + y * sx * sz
                rows.append([indices[start + z * sx] for z in range(sz)])

        counts, total = counts_for(rows)
        yield LayerSlice(
            axis=axis,
            layer_index=layer,
            layer_coord=b.layer_coord(axis, layer),
            width=width,
            height=height,
            rows=rows,
            counts=counts,
            block_count=total,
            region_name=region.name,
            orientation=b.orientation_note(axis),
            bounds=b,
        )


@dataclass
class LayerOutput:
    """One layer ready for the PDF (PNG on disk, counts, label metadata)."""

    index: int                       # 0-based layer index
    coord: int                       # world coordinate (Y/Z/X)
    label: str
    png_path: str
    pixel_size: tuple[int, int]
    block_count: int
    counts: Counter
    cell_px: int

    @property
    def block_types(self) -> int:
        return len(self.counts)

    def top_blocks(self, limit: int | None = None) -> list[tuple[str, int]]:
        items = self.counts.most_common()
        return items if limit is None else items[:limit]


@dataclass
class RegionOutput:
    """A decoded region plus its rendered layers."""

    name: str
    bounds: Bounds
    axis: str
    layers: list[LayerOutput]
    materials: Counter
    blocks: int
    page_start: int = 0              # first layer page (1-based, PDF page)
    empty_layers: int = 0            # all-air slices skipped by the CLI

    @property
    def orientation(self) -> str:
        return self.bounds.orientation_note(self.axis)

    @property
    def order_note(self) -> str:
        return {"y": "bottom-up", "z": "north to south",
                "x": "west to east"}.get(self.axis, "")


@dataclass
class DocumentMeta:
    title: str
    description: str = ""
    author: str = ""
    created: str = ""
    source_file: str = ""
    total_blocks: int = 0
    generated: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class Document:
    """Everything the PDF builder needs; no NBT or PIL decoding required."""

    meta: DocumentMeta
    regions: list[RegionOutput]
    watermark: Optional[str] = None
    page_mode: str = "auto"
    show_coords: bool = True
    show_grid: bool = True
    background: Optional[object] = None   # PIL image or None; typed loosely


def palette_from_raw(raw_palette: Sequence[object]) -> list[Optional[BlockState]]:
    """Convert nbtlib/string palette entries into :class:`BlockState` objects."""
    out: list[Optional[BlockState]] = []
    for entry in raw_palette:
        if isinstance(entry, str):
            name, props = str(entry), {}
        else:
            name = str(entry.get("Name", ""))
            raw_props = entry.get("Properties")
            props = ({str(k): str(v) for k, v in raw_props.items()}
                     if isinstance(raw_props, dict) else {})
        base = name.split(":")[-1]
        if not base or base in AIR_NAMES:
            out.append(None)
        else:
            out.append(BlockState(name=name, base=base, props=props,
                                  shape=block_shape(base, props)))
    return out
