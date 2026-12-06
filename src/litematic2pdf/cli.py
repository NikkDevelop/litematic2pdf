"""Command line interface.

The CLI is the only place that combines NBT decoding, raster rendering and PDF
assembly.  Everything below it works on the small document model from
:mod:`litematic2pdf.models`, which keeps the individual stages testable.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

from PIL import Image
from reportlab.lib.units import mm

from . import AUTHOR, BRAND, COPYRIGHT, __version__
from .errors import LitematicError, MAX_VOLUME
from .fonts import find_font_path, font_status, register_fonts
from .layout import make_layout, pick_page
from .models import (
    Document,
    DocumentMeta,
    LayerOutput,
    RegionOutput,
    slice_region,
)
from .pdf import build_pdf
from .render import annotate_coordinates, build_palette, render_layer
from .schema import load_litematic, parse_region, read_region_info
from .textures import PHOTO_FILES, TextureSet


def _positive_int(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"ожидалось целое число, получено {text!r}")
    if value <= 0:
        raise argparse.ArgumentTypeError("значение должно быть больше нуля")
    return value


def build_parser():
    ap = argparse.ArgumentParser(
        prog="litematic2pdf",
        description="Litematica -> PDF: послойная схема сборки (как у Bloxelizer).")
    ap.add_argument("input", nargs="?", help="путь к .litematic файлу")
    ap.add_argument("-o", "--output", help="выходной PDF (по умолчанию: <имя>.pdf)")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--axis", choices=["y", "x", "z"], default="y",
                    help="ось срезов (по умолчанию y — горизонтальные слои)")
    ap.add_argument("--scale", type=_positive_int, default=None,
                    help="пикселей на блок (по умолчанию: авто)")
    ap.add_argument("--max-size", type=_positive_int, default=8192,
                    help="максимальный размер слоя в px (по умолчанию 8192)")
    ap.add_argument("--max-pixels", type=_positive_int, default=32_000_000,
                    help="лимит площади одного слоя в пикселях "
                         "(по умолчанию 32 000 000)")
    ap.add_argument("--page", choices=["auto", "a4", "a3", "a2"], default="auto",
                    help="размер страницы PDF (auto: A4/A3/A2 по габаритам "
                         "постройки, ориентация — по её пропорции)")
    ap.add_argument("--no-grid", action="store_true",
                    help="не рисовать линии сетки (координаты остаются)")
    ap.add_argument("--no-coords", action="store_true",
                    help="не рисовать линейку мировых координат вокруг слоя")
    ap.add_argument("--include-empty", action="store_true",
                    help="включать полностью пустые слои (по умолчанию пропускаются)")
    ap.add_argument("--regions", default=None,
                    help="список регионов через запятую (по умолчанию все)")
    ap.add_argument("--background", default=None,
                    help="фото для фона страниц (по умолчанию: background.png/jpg "
                         "рядом со схемой или в текущей папке)")
    ap.add_argument("--textures-dir", default=None,
                    help="папка с текстурами блоков (по умолчанию: textures/block "
                         "рядом со схемой или в текущей папке)")
    ap.add_argument("--list-regions", action="store_true",
                    help="показать список регионов схемы и выйти")
    ap.add_argument("--inspect", action="store_true",
                    help="подробная диагностика выбранных регионов без PDF")
    ap.add_argument("--manifest", default=None,
                    help="записать JSON-манифест сборки (регионы, слои, страницы)")
    ap.add_argument("--watermark", default=None,
                    help="водяной знак на страницах (по умолчанию: бренд автора)")
    ap.add_argument("--no-watermark", action="store_true", help="отключить водяной знак")
    ap.add_argument("--no-lock", action="store_true",
                    help="не шифровать PDF и не запрещать редактирование "
                         "(по умолчанию PDF защищён и содержит копирайт)")
    ap.add_argument("--title", default=None,
                    help="название гайда на обложке (по умолчанию: имя схемы/файла)")
    ap.add_argument("--description", default=None,
                    help="описание на обложке (например, ссылка на магазин)")
    ap.add_argument("--force", action="store_true",
                    help=f"обойти лимит объёма региона ({MAX_VOLUME:,} блоков)")
    ap.add_argument("--strict", action="store_true",
                    help="считать пропущенные регионы, пустые постройки и "
                         "отсутствие TTF-шрифта ошибкой")
    ap.add_argument("--verbose", action="store_true",
                    help="подробный лог: шрифты, текстуры, каждый слой")
    ap.add_argument("--debug", action="store_true",
                    help="показывать полный трейсбек при непредвиденных ошибках")
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    _utf8_console()

    if not args.input:
        ap.error("не указан входной .litematic файл")

    started = time.perf_counter()
    try:
        return _run(args, started)
    except LitematicError as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Прервано.", file=sys.stderr)
        return 130
    except Exception as e:
        if args.debug:
            raise
        print(f"Непредвиденная ошибка: {type(e).__name__}: {e}\n"
              "Запустите с --debug, чтобы увидеть трейсбек, и пришлите её автору.",
              file=sys.stderr)
        return 1


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def auto_cell_scale(w, h):
    """Pixels per block, adaptive to layer size — small builds get very
    crisp zoomable cells, huge builds get enough detail to stay readable
    while keeping the PDF memory-safe."""
    m = max(w, h)
    for limit, s in ((48, 24), (96, 16), (160, 12), (280, 8), (480, 6)):
        if m <= limit:
            return s
    return 4


# ---------------------------------------------------------------------------
# asset lookup
# ---------------------------------------------------------------------------

def _search_dirs(src: Path):
    dirs = [src.parent, Path.cwd()]
    if getattr(sys, "frozen", False):        # PyInstaller exe: bundled textures
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
    # de-duplicate while keeping priority
    seen = set()
    out = []
    for d in dirs:
        key = str(d.resolve()) if d.exists() else str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _resolve_existing(name, search_dirs):
    """Resolve a relative asset name against several roots.

    Absolute paths are honoured as-is; a relative path is tried in every root
    (current directory first if it is the process cwd, otherwise source folder
    first).  Returns ``None`` when nothing exists.
    """
    path = Path(name).expanduser()
    if path.is_absolute():
        return path if path.exists() else None
    for directory in search_dirs:
        candidate = directory / path
        if candidate.exists():
            return candidate
    return None


def _load_textures(args, src, search_dirs, warnings):
    root = None
    if args.textures_dir:
        root = _resolve_existing(args.textures_dir, search_dirs)
        if root is None or not root.is_dir():
            raise LitematicError(
                f"папка текстур не найдена: {args.textures_dir}. "
                "Укажите --textures-dir или запустите fetch_textures.py")
        if not (root / "block").is_dir():
            raise LitematicError(
                f"в {root} нет подпапки block/ с PNG-текстурами")
    else:
        for directory in search_dirs:
            candidate = directory / "textures"
            if (candidate / "block").is_dir():
                root = candidate
                break
    if root is None:
        _warn(warnings, "текстуры не найдены — блоки будут плоскими цветами. "
                        "Скачайте их: python fetch_textures.py")
        return TextureSet(None, photo_dirs=search_dirs)

    textures = TextureSet(root, photo_dirs=search_dirs)
    if textures.count:
        print(f"Текстуры: {textures.count} файлов из {root}")
    else:
        _warn(warnings, f"в {root / 'block'} нет PNG-файлов — "
                        "блоки будут плоскими цветами")
    for base in textures.photos:
        print(f"Фото-замена: «{base}» вместо ванильного спрайта "
              f"({PHOTO_FILES[base]}, вписан в клетки)")
    return textures


def _load_background(args, src, search_dirs, warnings):
    path = None
    if args.background:
        path = _resolve_existing(args.background, search_dirs)
        if path is None or not path.is_file():
            raise LitematicError(f"фон не найден: {args.background}")
    else:
        for directory in search_dirs:
            for name in ("background.png", "background.jpg", "background.jpeg"):
                candidate = directory / name
                if candidate.is_file():
                    path = candidate
                    break
            if path:
                break
    if path is None:
        print("Фон: бежевый, нейтральный. Чтобы поставить фото — "
              "положите background.png рядом или укажите --background")
        return None
    try:
        with Image.open(path) as image:
            background = image.convert("RGB")
    except Exception as exc:
        raise LitematicError(f"не удалось прочитать фон «{path}»: {exc}") from None
    print(f"Фон: {path}")
    return background


# ---------------------------------------------------------------------------
# metadata / diagnostics
# ---------------------------------------------------------------------------

def _display_title(name, src):
    """A useful cover title without Litematica's placeholder world name."""
    cleaned = str(name or "").strip()
    if cleaned and cleaned.casefold() != "unnamed":
        return cleaned
    return (src.stem.replace("_", " ").replace("-", " ").strip()
            or "Minecraft build")


def _document_meta(root, src, args):
    meta_tag = root.get("Metadata", {}) or {}
    title = args.title or _display_title(meta_tag.get("Name", ""), src)
    description = (args.description if args.description is not None
                   else str(meta_tag.get("Description", "") or ""))
    # The schematic author and creation timestamp are private build metadata;
    # they are intentionally not copied into the guide or its manifest.
    return DocumentMeta(
        title=title,
        description=description,
        source_file=src.name,
        generated=datetime.datetime.now().strftime("%d.%m.%Y %H:%M"),
    )


def _display_region_name(name, index, total):
    """Neutral label for the placeholder region name used by Litematica."""
    cleaned = str(name or "").strip()
    if cleaned and cleaned.casefold() != "unnamed":
        return cleaned
    return f"Build {index}" if total > 1 else "Main build"


def _fmt(value):
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


def _inspect_region(region, axis):
    b = region.bounds
    total = region.volume
    blocks = region.non_air_blocks
    share = 100.0 * blocks / total if total else 0.0
    print(f"\nРегион «{region.name}»")
    print(f"  Размер: {b.size_x} × {b.size_y} × {b.size_z} "
          f"(объём {_fmt(total)})")
    print(f"  Границы: X {b.min_x}…{b.max_x} · Y {b.min_y}…{b.max_y} · "
          f"Z {b.min_z}…{b.max_z}")
    print(f"  Блоков: {_fmt(blocks)} ({share:.1f}%), типов: "
          f"{len(region.material_shapes())}, палитра: {len(region.palette)}")
    for ax in ("y", "z", "x"):
        count = empty = 0
        for layer in slice_region(region, ax):
            count += 1
            empty += layer.block_count == 0
        print(f"  Срезы {ax.upper()}: {count} (пустых {empty})")
    print(f"  Материалы по {axis.upper()}:")
    counts = Counter()
    for layer in slice_region(region, axis):
        counts.update(layer.counts)
    total_blocks = sum(counts.values()) or 1
    for name, count in counts.most_common(10):
        from .blocks import pretty_name
        print(f"    {pretty_name(name):32s} {_fmt(count):>8}  "
              f"({100.0 * count / total_blocks:.1f}%)")
    if len(counts) > 10:
        print(f"    … и ещё {len(counts) - 10} типов")


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def _run(args, started):
    src = Path(args.input).expanduser()
    if not src.exists():
        raise LitematicError(f"файл не найден: {src}")
    if not src.is_file():
        raise LitematicError(f"это не файл: {src}")

    print(f"Читаю {src} ...")
    root = load_litematic(src)
    all_names = [str(name) for name in root.get("Regions", {})]
    if not all_names:
        raise LitematicError("в файле нет регионов.")

    wanted = all_names
    missing = []
    if args.regions:
        wanted = [name.strip() for name in args.regions.split(",") if name.strip()]
        missing = [name for name in wanted if name not in all_names]
        wanted = [name for name in wanted if name in all_names]
    if not wanted:
        raise LitematicError(
            "выбранные регионы не найдены; доступные: " + ", ".join(all_names))

    warnings = []
    structural = []
    for name in missing:
        _warn(warnings, f"регион «{name}» не найден в схеме", structural)

    infos = []
    for name in wanted:
        infos.append(read_region_info(root, name))

    if args.list_regions or args.inspect:
        if args.list_regions:
            print(f"\nРегионы ({len(infos)}):")
            for info in infos:
                b = info.bounds
                print(f"  {info.name}: {b.size_x}×{b.size_y}×{b.size_z}, "
                      f"X {b.min_x}…{b.max_x} · Y {b.min_y}…{b.max_y} · "
                      f"Z {b.min_z}…{b.max_z}, объём {_fmt(info.volume)}, "
                      f"палитра {info.palette_size}")
        if args.inspect:
            for info in infos:
                region = parse_region(root, info.name,
                                      max_volume=None if args.force else MAX_VOLUME)
                if region is None:
                    print(f"\nРегион «{info.name}»: только воздух")
                    continue
                _inspect_region(region, args.axis)
        return 0

    font = register_fonts()
    if args.verbose:
        status = font_status()
        print(f"Шрифт: {status['family']} · {status['regular_path'] or 'встроенный'}")
        if status["script_path"]:
            print(f"Рукописный шрифт: {status['script_path']}")
    if font == "Helvetica":
        _warn(warnings, "TTF-шрифт не найден — кириллица в PDF может не "
                        "отобразиться", structural)

    search_dirs = _search_dirs(src)
    textures = _load_textures(args, src, search_dirs, warnings)
    background = _load_background(args, src, search_dirs, warnings)
    meta = _document_meta(root, src, args)

    if args.strict and structural:
        raise LitematicError("строгий режим: " + "; ".join(structural))

    # Decode only the selected regions, before any page geometry is chosen.
    decoded = []
    for info in infos:
        region = parse_region(root, info.name,
                              max_volume=None if args.force else MAX_VOLUME)
        if region is None:
            _warn(warnings, f"регион «{info.name}» состоит только из воздуха — "
                            "пропущен", structural)
            continue
        blocks = region.non_air_blocks
        if blocks == 0:
            _warn(warnings, f"регион «{info.name}» не содержит блоков — пропущен",
                  structural)
            continue
        decoded.append(region)
    if not decoded:
        raise LitematicError("нечего рисовать: все регионы пустые или пропущены")
    if args.strict and structural:
        raise LitematicError("строгий режим: " + "; ".join(structural))

    max_w = max(region.bounds.plane_size(args.axis)[0] for region in decoded)
    max_h = max(region.bounds.plane_size(args.axis)[1] for region in decoded)
    page_size = pick_page(max_w, max_h, args.page)
    layout = make_layout(page_size)
    print(f"Страница: {layout.page_w / mm:.0f}×{layout.page_h / mm:.0f} мм, "
          f"{'портрет' if layout.portrait else 'альбом'}")

    total_blocks = 0
    regions = []
    with tempfile.TemporaryDirectory(prefix="litematic2pdf-layers-") as tmp:
        tmp_dir = Path(tmp)
        for region_index, region in enumerate(decoded):
            palette = build_palette(region, textures)
            plane_w, plane_h = region.bounds.plane_size(args.axis)
            cell_px = args.scale or auto_cell_scale(plane_w, plane_h)
            # Keep the ruler labels at a stable point size.  The paper cell
            # size is capped so a tiny 4x2 region is not blown up to a
            # full-page, visibly pixelated poster; the PDF uses the same cap.
            cell_pt = min(
                layout.grid_area_w / max(1, plane_w),
                (layout.grid_area_h - layout.caption_h - 2 * mm) / max(1, plane_h),
                12 * mm)
            plot_w_pt = plane_w * cell_pt
            layers = []
            materials = Counter()
            region_blocks = 0
            empty_layers = 0
            total_slices = region.bounds.layer_count(args.axis)
            message_step = 1 if args.verbose else max(1, total_slices // 20)
            print(f"\nРегион «{region.name}»: {region.bounds.size_x}×"
                  f"{region.bounds.size_y}×{region.bounds.size_z}, "
                  f"срезов по {args.axis.upper()}: {total_slices}, "
                  f"{cell_px} px/блок")
            axis_started = time.perf_counter()
            for layer in slice_region(region, args.axis):
                if layer.block_count == 0 and not args.include_empty:
                    empty_layers += 1
                    continue
                rendered = render_layer(
                    layer, palette, scale=cell_px,
                    grid=not args.no_grid, max_px=args.max_size,
                    max_pixels=args.max_pixels, background=None)
                image = rendered.image
                cell = rendered.cell_px
                if not args.no_coords:
                    image = annotate_coordinates(
                        image, layer, cell,
                        display_width_pt=plot_w_pt,
                        font_path=find_font_path())
                png_path = tmp_dir / (f"r{region_index:02d}_"
                                      f"l{layer.layer_index:04d}.png")
                image.save(png_path, format="PNG", compress_level=6)
                size = image.size
                del image, rendered
                label = f"{args.axis.upper()} = {layer.layer_coord}"
                layers.append(LayerOutput(
                    index=layer.layer_index,
                    coord=layer.layer_coord,
                    label=label,
                    png_path=str(png_path),
                    pixel_size=size,
                    block_count=layer.block_count,
                    counts=Counter(layer.counts),
                    cell_px=cell,
                ))
                materials.update(layer.counts)
                region_blocks += layer.block_count
                total_blocks += layer.block_count
                seq = len(layers)
                if (args.verbose or layer.layer_index % message_step == 0
                        or layer.layer_index == total_slices - 1):
                    print(f"  {label:<10} {layer.block_count:>5} блоков, "
                          f"{len(layer.counts):>2} типов")
                if seq > 400 and not args.verbose:
                    print(f"  … {seq} слоёв уже отрисовано")
            elapsed = time.perf_counter() - axis_started
            if not layers:
                _warn(warnings, f"регион «{region.name}» не дал ни одного "
                                "непустого слоя — пропущен")
                continue
            if empty_layers:
                print(f"  Пустых слоёв пропущено: {empty_layers} "
                      f"(включить: --include-empty)")
            print(f"  Готово: {len(layers)} слоёв, {_fmt(region_blocks)} блоков, "
                  f"{len(materials)} типов, {elapsed:.1f} с")
            regions.append(RegionOutput(
                name=_display_region_name(region.name, region_index + 1,
                                          len(decoded)),
                bounds=region.bounds,
                axis=args.axis,
                layers=layers,
                materials=materials,
                blocks=region_blocks,
                empty_layers=empty_layers,
            ))

        if not regions:
            raise LitematicError("нечего рисовать: все регионы пустые или пропущены")

        meta.total_blocks = total_blocks
        meta.warnings = list(warnings)
        watermark = None
        if not args.no_watermark:
            watermark = args.watermark if args.watermark is not None else BRAND
            watermark = watermark.strip() or None
        document = Document(meta=meta, regions=regions, watermark=watermark,
                            page_mode=args.page,
                            show_coords=not args.no_coords,
                            show_grid=not args.no_grid,
                            background=background)

        out = (Path(args.output).expanduser() if args.output
               else src.with_suffix(".pdf"))
        if out.exists() and out.is_dir():
            raise LitematicError(f"путь вывода указывает на папку: {out}")
        if not out.parent.exists():
            raise LitematicError(f"папка для PDF не существует: {out.parent}")

        print(f"\nСобираю PDF: {len(regions)} регион(ов), "
              f"{sum(len(region.layers) for region in regions)} слоёв ...")
        pdf_started = time.perf_counter()
        try:
            stats = build_pdf(out, document, font=font, textures=textures,
                              lock=not args.no_lock)
        except OSError as e:
            raise LitematicError(
                f"не удалось записать «{out}»: {e.strerror}. "
                "Возможно, PDF открыт в просмотрщике — закройте его и повторите"
            ) from None
        pdf_elapsed = time.perf_counter() - pdf_started

        expected = 1 + stats.layer_pages + stats.materials_pages
        if stats.total_pages != expected:
            _warn(warnings, f"фактическое число страниц {stats.total_pages} "
                            f"не совпало с расчётным {expected}; проверьте "
                            "разметку обложки/слоёв")
            meta.warnings = list(warnings)

        size_kb = out.stat().st_size / 1024
        print(f"\nГотово: {out} ({size_kb:.0f} КБ, "
              f"{stats.total_pages} стр., блоков {_fmt(total_blocks)}, "
              f"PDF {pdf_elapsed:.1f} с, всего {time.perf_counter() - started:.1f} с)")
        if warnings:
            print(f"Предупреждений: {len(warnings)} (см. выше)")

        if args.manifest:
            _write_manifest(args.manifest, src, out, document, stats,
                            font, args, warnings)
        return 0


def _warn(warnings, message, structural=None):
    print(f"  ! {message}", file=sys.stderr)
    warnings.append(message)
    if structural is not None:
        structural.append(message)


def _write_manifest(path, src, out, document, stats, font, args, warnings):
    manifest_path = Path(path).expanduser()
    if not manifest_path.parent.exists():
        raise LitematicError(
            f"папка для манифеста не существует: {manifest_path.parent}")
    regions = []
    layer_cursor = 2
    for region in document.regions:
        region_layers = []
        for seq, layer in enumerate(region.layers, 1):
            region_layers.append({
                "sequence": seq,
                "index": layer.index,
                "coord": layer.coord,
                "label": layer.label,
                "page": layer_cursor,
                "blocks": layer.block_count,
                "types": layer.block_types,
                "cell_px": layer.cell_px,
                "pixel_size": list(layer.pixel_size),
                "counts": dict(layer.top_blocks()),
            })
            layer_cursor += 1
        b = region.bounds
        regions.append({
            "name": region.name,
            "axis": region.axis,
            "bounds": {
                "min": list(b.min_corner),
                "max": list(b.max_corner),
                "size": list(b.size),
            },
            "orientation": region.orientation,
            "order": region.order_note,
            "empty_layers_skipped": region.empty_layers,
            "blocks": region.blocks,
            "materials": [
                {"block": name, "count": count}
                for name, count in sorted(region.materials.items(),
                                          key=lambda kv: (-kv[1], kv[0]))
            ],
            "layers": region_layers,
        })
    payload = {
        "tool": {
            "name": "litematic2pdf",
            "version": __version__,
            "font": font,
        },
        "generated": document.meta.generated,
        "source": str(src.resolve()),
        "output": str(out.resolve()),
        "settings": {
            "axis": args.axis,
            "page": args.page,
            "scale": args.scale,
            "max_size": args.max_size,
            "max_pixels": args.max_pixels,
            "grid": not args.no_grid,
            "coordinates": not args.no_coords,
            "include_empty": args.include_empty,
            "watermark": document.watermark,
            "locked": stats.locked,
            "copyright": COPYRIGHT,
        },
        "pages": {
            "total": stats.total_pages,
            "cover": 1,
            "layers": stats.layer_pages,
            "materials": stats.materials_pages,
            "page_size_pt": list(stats.page_size),
        },
        "file_size": stats.file_size,
        "document": {
            "title": document.meta.title,
            "description": document.meta.description,
            "author": AUTHOR,
            "copyright": COPYRIGHT,
            "source_file": document.meta.source_file,
            "total_blocks": document.meta.total_blocks,
            "warnings": warnings,
        },
        "regions": regions,
    }
    try:
        manifest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError as e:
        raise LitematicError(
            f"не удалось записать манифест «{manifest_path}»: {e}") from None
    print(f"Манифест: {manifest_path}")
