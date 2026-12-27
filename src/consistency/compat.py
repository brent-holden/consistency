# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Compatibility fixes for third-party GTK 4 theme CSS.

Some themes style specific apps with selectors written for older versions
of them.  Orchis, for one, gives the Files (Nautilus) sidebar rows
``margin: -8px 0`` and makes up for it with
``label.sidebar-label { min-height: 54px }``.  Nautilus 51 no longer has
that label, so the rows overlap and the last ones get clipped.

Consistency appends small, marked fixes for such known-bad patterns to the
``gtk.css`` it installs in ~/.config/gtk-4.0 (the only per-user stylesheet
GTK 4 loads, so the fixes must live in that file).  Each fix is a block
between ``consistency-compat:begin vN <id>`` and ``consistency-compat:end
vN <id>`` comments, so it can be recognized, replaced and never duplicated.
Blocks without a version (``consistency-compat:begin <id>``) are older,
hand-applied versions of the same fix and are replaced.

This module only transforms text; it never imports GTK.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import themes

COMPAT_VERSION = 1

_SIDEBAR_ROW = ("list.navigation-sidebar > row.activatable")
_SIDEBAR_PREFIXES = (
    ".nautilus-window flap.unfolded > placessidebar > scrolledwindow > viewport > ",
    ".nautilus-window .sidebar-pane > toolbarview > placessidebar > scrolledwindow"
    " > viewport > ",
)

_BLOCKS = {
    "nautilus-sidebar": (
        "/* consistency-compat:begin v1 nautilus-sidebar\n"
        " * Consistency-owned compatibility fixes. Do not edit; managed by Consistency.\n"
        " */\n"
        + ",\n".join(p + _SIDEBAR_ROW for p in _SIDEBAR_PREFIXES) + " {\n"
        "  margin: 0;\n"
        "  min-height: 36px;\n"
        "}\n"
        + ",\n".join(p + _SIDEBAR_ROW + " label.sidebar-label"
                     for p in _SIDEBAR_PREFIXES) + " {\n"
        "  min-height: 0;\n"
        "}\n"
        "/* consistency-compat:end v1 nautilus-sidebar */\n"
    ),
}
FIXES = tuple(_BLOCKS)

_BEGIN = re.compile(r"/\*\s*consistency-compat:begin(?:\s+v(\d+))?\s+([A-Za-z0-9_-]+)")
_END = re.compile(r"/\*\s*consistency-compat:end(?:\s+v\d+)?\s+([A-Za-z0-9_-]+)\s*\*/")
_SCSS_VAR = re.compile(r"(?<![\w$@-])\$[A-Za-z_][\w-]*")
_MAX_BYTES = 16 * 1024 * 1024


def block(fix: str) -> str:
    """The canonical text of one fix block."""
    return _BLOCKS[fix]


def _scan(css: str):
    """Yield ``(kind, index)`` for top-level structure, skipping comments and
    strings.  ``kind`` is ``"{"``, ``"}"``, ``";"`` or ``"unterminated"``."""
    i = 0
    quote = None
    while i < len(css):
        char = css[i]
        if quote is not None:
            if char == "\\":
                i += 2
                continue
            if char == quote or char == "\n":
                quote = None
            i += 1
            continue
        if char == "/" and css.startswith("/*", i):
            end = css.find("*/", i + 2)
            if end < 0:
                yield "unterminated", i
                return
            i = end + 2
            continue
        if char in "\"'":
            quote = char
        elif char in "{};":
            yield char, i
        i += 1


def parse_ok(css: str) -> bool:
    """True when braces balance and no comment is left open, so text
    appended at the end can't be swallowed by an unclosed construct."""
    depth = 0
    for kind, _index in _scan(css):
        if kind == "unterminated":
            return False
        if kind == "{":
            depth += 1
        elif kind == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", " ", css, flags=re.DOTALL)


def _rules(css: str):
    """``(selector, declarations)`` for every innermost rule."""
    boundary = 0
    stack: list[tuple[int, int, bool]] = []   # (prelude start, body start, nested)
    for kind, index in _scan(css):
        if kind == "{":
            if stack:
                start, body, _nested = stack[-1]
                stack[-1] = (start, body, True)
            stack.append((boundary, index + 1, False))
            boundary = index + 1
        elif kind == "}":
            if stack:
                start, body, nested = stack.pop()
                if not nested:
                    yield (_strip_comments(css[start:body - 1]).strip(),
                           _strip_comments(css[body:index]))
            boundary = index + 1
        elif kind == ";":
            boundary = index + 1


def _negative_vertical_margin(declarations: str) -> bool:
    for declaration in declarations.split(";"):
        name, sep, value = declaration.partition(":")
        if not sep:
            continue
        name = name.strip().lower()
        values = value.replace("!important", "").split()
        if name in ("margin-top", "margin-bottom"):
            vertical = values[:1]
        elif name == "margin":
            if len(values) in (1, 2):
                vertical = values[:1]
            elif len(values) in (3, 4):
                vertical = [values[0], values[2]]
            else:
                vertical = []
        else:
            continue
        if any(v.startswith("-") and re.match(r"-\d|-\.\d", v) for v in vertical):
            return True
    return False


def _is_sidebar_row(selector: str) -> bool:
    for part in selector.split(","):
        part = " ".join(part.split())
        if ".nautilus-window" not in part or "placessidebar" not in part:
            continue
        last = re.split(r"[\s>+~]+", part.strip())[-1]
        if re.match(r"row(?:[.:][\w-]+(?:\([^)]*\))?)*$", last) and ".activatable" in last:
            return True
    return False


def _blocks(css: str) -> list[tuple[int, int, str, int | None]]:
    """Marked blocks as ``(start, end, id, version)``; version None = legacy."""
    found = []
    pos = 0
    while True:
        begin = _BEGIN.search(css, pos)
        if begin is None:
            break
        end = _END.search(css, begin.end())
        if end is None:
            break   # an unterminated block isn't ours to touch
        version = int(begin.group(1)) if begin.group(1) else None
        found.append((begin.start(), end.end(), begin.group(2), version))
        pos = end.end()
    return found


def strip_blocks(css: str) -> str:
    """The CSS without any marked compatibility block (and the blank lines
    that separated each block from the theme's own rules)."""
    out = []
    pos = 0
    for start, end, _fix, _version in _blocks(css):
        out.append(css[pos:start].rstrip("\r\n"))
        pos = end
        # Swallow the newline that ended the block.
        if css.startswith("\r\n", pos):
            pos += 2
        elif css.startswith("\n", pos):
            pos += 1
    out.append(css[pos:])
    return "".join(out)


def needed_fixes(css: str, extra=()) -> list[str]:
    """Fixes this CSS (plus the texts in ``extra``, e.g. imported files)
    needs.  Our own blocks are ignored."""
    texts = [strip_blocks(css)] + list(extra)
    for text in texts:
        for selector, declarations in _rules(text):
            if _is_sidebar_row(selector) and _negative_vertical_margin(declarations):
                return ["nautilus-sidebar"]
    return []


def apply(css: str, fixes=None) -> tuple[str, list[str]]:
    """``css`` with exactly one current block per needed fix at the end.

    Idempotent.  Unbalanced CSS is returned unchanged (with no fixes).
    """
    if not parse_ok(css):
        return css, []
    if fixes is None:
        fixes = needed_fixes(css)
    base = strip_blocks(css)
    if not fixes:
        return (css if base == css else base), []
    # Line endings from the whole input (our block included), so applying
    # twice is byte-identical even when the theme part has no newline.
    newline = "\r\n" if "\r\n" in css else "\n"
    text = base.rstrip("\r\n")
    for fix in fixes:
        canonical = _BLOCKS[fix].replace("\n", newline)
        text += (newline * 2 if text else "") + canonical.rstrip("\r\n")
    return text + newline, list(fixes)


def status(css: str, fixes=None) -> str:
    """``unparseable``, ``unneeded``, ``missing``, ``stale``, ``modified``
    or ``applied``.  The parse check comes first: unbalanced CSS can't be
    repaired, so it must never be reported as missing."""
    if not parse_ok(css):
        return "unparseable"
    if fixes is None:
        fixes = needed_fixes(css)
    if not fixes:
        return "unneeded"
    blocks = _blocks(css)
    if not blocks:
        return "missing"
    ids = [b[2] for b in blocks]
    if (any(version != COMPAT_VERSION for _s, _e, _f, version in blocks)
            or len(set(ids)) != len(ids) or set(ids) - set(_BLOCKS)):
        return "stale"
    if any(fix not in ids for fix in fixes):
        return "missing"
    for start, end, fix, _version in blocks:
        text = css[start:end].replace("\r\n", "\n")
        if text != _BLOCKS[fix].rstrip("\n"):
            return "modified"
    return "applied"


def has_uncompiled_scss(css: str) -> bool:
    """SCSS variables (``$blue_1``) left in compiled CSS: a broken build."""
    text = _strip_comments(css)
    text = re.sub(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", "\"\"", text)
    return _SCSS_VAR.search(text) is not None


def _read(path: Path) -> str | None:
    try:
        if path.is_symlink() or path.stat().st_size > _MAX_BYTES:
            return None
        return path.read_bytes().decode("utf-8", "surrogateescape")
    except (OSError, ValueError):
        return None


def _imported_texts(path: Path, root: Path) -> list[str]:
    texts = []
    try:
        me = path.resolve()
    except (OSError, RuntimeError):
        me = path
    for imported in themes.local_css_imports(path, root):
        if imported == me:
            continue
        text = _read(imported)
        if text is not None:
            texts.append(text)
    return texts


def file_fixes(path, root=None, css: str | None = None) -> list[str]:
    """Fixes a stylesheet needs, following its local imports."""
    path = Path(path)
    root = Path(root) if root is not None else path.parent
    if css is None:
        css = _read(path)
        if css is None:
            return []
    return needed_fixes(css, _imported_texts(path, root))


def file_status(path, root=None) -> str:
    """:func:`status` of a stylesheet, following its local imports.
    ``unneeded`` when it can't be read."""
    path = Path(path)
    css = _read(path)
    if css is None:
        return "unneeded"
    if not parse_ok(css):
        return "unparseable"
    return status(css, file_fixes(path, root, css))


def apply_to_file(path, root=None) -> list[str]:
    """Add the needed fixes to a (staged) stylesheet; returns their ids."""
    path = Path(path)
    css = _read(path)
    if css is None or not parse_ok(css):
        return []
    fixes = file_fixes(path, root, css)
    text, applied = apply(css, fixes)
    if text != css:
        data = text.encode("utf-8", "surrogateescape")
        tmp = path.with_name(f".{path.name}.compat-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    return applied
