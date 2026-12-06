"""Drag and drop of a schematic file onto the GUI window.

The Tk extension behind this is ``tkinterdnd2``; it is optional so the CLI and
the tests keep working without it.  Everything that can be decided without a
window (parsing the dropped data, choosing which file to open) lives here so it
can be tested headlessly.
"""
from __future__ import annotations

from pathlib import Path

SCHEMATIC_SUFFIXES = (".litematic",)


def parse_drop_list(data: str, tk=None) -> list[str]:
    """Split the Tcl list Tk sends for dropped files into plain paths.

    Tk joins the names into a Tcl list: an element is wrapped in braces when it
    contains spaces (``{C:/My Saves/House.litematic}``) and otherwise follows
    the usual Tcl quoting.  Inside braces Tcl keeps backslashes as they are,
    which is exactly what Windows paths need.

    When *tk* (a Tk interpreter) is given, Tcl does the splitting itself, so
    awkward names such as ``House {1}.litematic`` come through correctly.  The
    fallback parser below covers the headless case (tests, scripts).
    """
    if tk is not None:
        try:
            count = int(tk.call("llength", data))
            return [str(tk.call("lindex", data, i)) for i in range(count)
                    if str(tk.call("lindex", data, i))]
        except Exception:
            pass  # unbalanced braces or no Tcl: fall back to our own parser
    return _parse_tcl_list(data)


def _parse_tcl_list(data: str) -> list[str]:
    items: list[str] = []
    current: list[str] = []
    started = False
    depth = 0
    i = 0
    text = data or ""
    while i < len(text):
        ch = text[i]
        if depth:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    items.append("".join(current))
                    current = []
                    started = False
                i += 1
                continue
            current.append(ch)
            i += 1
            continue
        if ch.isspace():
            if started:
                items.append("".join(current))
                current = []
                started = False
            i += 1
            continue
        if ch == "{":
            depth = 1
            started = True
            i += 1
            continue
        if ch == "\\" and i + 1 < len(text):
            current.append(text[i + 1])
            started = True
            i += 2
            continue
        current.append(ch)
        started = True
        i += 1
    if started or current:
        items.append("".join(current))
    return [item for item in items if item]


def pick_schematic(paths) -> tuple[Path | None, str]:
    """Choose the schematic among *paths*.

    Returns ``(file, "")`` for a usable drop, ``(None, message)`` otherwise with
    a message ready to show the user.
    """
    files = [Path(p) for p in paths]
    schematics = [f for f in files if f.suffix.lower() in SCHEMATIC_SUFFIXES]
    if not schematics:
        shown = ", ".join(f.name for f in files[:3]) or "ничего"
        return None, (f"Нужен файл .litematic, а перетащили: {shown}.")
    schematic = schematics[0]
    if not schematic.is_file():
        return None, f"Файл не найден: {schematic}"
    if len(schematics) > 1:
        return schematic, (f"Перетащено схем: {len(schematics)} — "
                           f"беру {schematic.name}.")
    return schematic, ""


def load_dnd():
    """Return ``(Tk class, DND_FILES)`` when drag and drop is available."""
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
    except Exception:  # not installed: the window still works via "Обзор…"
        return None, None
    return TkinterDnD.Tk, DND_FILES


def enable_drop(widget, handler, highlight=None, drop_type=None) -> bool:
    """Make *widget* accept dropped files; call *handler* with the Tk event.

    *highlight* is called with ``True``/``False`` while files hover over the
    widget, so the window can show that the drop will be taken.  *drop_type* is
    ``DND_FILES`` from :func:`load_dnd`, so the Tcl extension stays optional
    here.  Returns ``False`` when the Tk side has no drop support, which keeps
    the GUI usable.
    """
    dnd_type = drop_type or "DND_Files"
    try:
        widget.drop_target_register(dnd_type)
        widget.dnd_bind("<<Drop>>", handler)
    except Exception:
        return False
    if highlight is not None:
        for event, state in (("<<DropEnter>>", True), ("<<DropLeave>>", False),
                             ("<<DropPosition>>", True), ("<<Drop>>", False)):
            try:
                widget.dnd_bind(event, lambda _e, s=state: highlight(s))
            except Exception:
                pass
    return True
