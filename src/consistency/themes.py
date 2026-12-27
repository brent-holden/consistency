# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Finding the installed themes, the way GTK and GNOME Shell look for them.

A theme folder can be several things at once (Fluent ships GTK 3, GTK 4
and Shell styles in one folder).  When the same name is in several
places, the first one GTK would load wins: your data folder, then the
older ~/.themes (or ~/.icons), then the system folders.
"""

from __future__ import annotations

import configparser
import hashlib
import math
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

# Built into GTK / GNOME: always available, no folder needed.
DEFAULT_STYLE = "Adwaita"
DEFAULT_ICONS = "Adwaita"
DEFAULT_CURSOR = "Adwaita"


@dataclass(frozen=True)
class Theme:
    name: str
    path: Path
    location: str                  # "user", "legacy" or "system"
    kinds: frozenset = field(default_factory=frozenset)
    # gtk3, gtk4, shell, icons, cursors

    @property
    def has_gtk4(self) -> bool:
        return "gtk4" in self.kinds

    @property
    def visible_to_flatpak(self) -> bool:
        """Whether Flatpak apps can see it once themes are shared with
        them: only themes in the user's data folder are (the sandbox has
        its own /usr, and ~/.themes isn't shared)."""
        return self.location == "user"


def _read_index(path: Path) -> configparser.ConfigParser | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path / "index.theme", encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return None
    return parser


def theme_kinds(path: Path) -> frozenset:
    kinds = set()
    if (path / "gtk-3.0" / "gtk.css").is_file():
        kinds.add("gtk3")
    if (path / "gtk-4.0" / "gtk.css").is_file():
        kinds.add("gtk4")
    if (path / "gnome-shell" / "gnome-shell.css").is_file():
        kinds.add("shell")
    if (path / "cursors").is_dir():
        kinds.add("cursors")
    index = _read_index(path) if (path / "index.theme").is_file() else None
    if index is not None and index.has_section("Icon Theme") and \
            index.get("Icon Theme", "Directories", fallback="").strip():
        kinds.add("icons")
    return frozenset(kinds)


def _scan(roots: list[tuple[Path, str]]) -> dict[str, Theme]:
    found: dict[str, Theme] = {}
    for root, location in roots:
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in found:
                continue
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            kinds = theme_kinds(entry)
            if kinds:
                found[entry.name] = Theme(entry.name, entry, location, kinds)
    return found


@dataclass(frozen=True)
class Installed:
    styles: tuple          # GTK themes (have GTK 3 styles), sorted by name
    icons: tuple
    cursors: tuple
    shells: tuple

    def style(self, name: str) -> Theme | None:
        return next((t for t in self.styles if t.name == name), None)

    def icon_theme(self, name: str) -> Theme | None:
        return next((t for t in self.icons if t.name == name), None)

    def cursor(self, name: str) -> Theme | None:
        return next((t for t in self.cursors if t.name == name), None)

    def shell(self, name: str) -> Theme | None:
        return next((t for t in self.shells if t.name == name), None)


def _sorted(themes) -> tuple:
    return tuple(sorted(themes, key=lambda t: t.name.casefold()))


def discover() -> Installed:
    system = paths.system_share_dirs()
    theme_roots = ([(paths.themes_dir(), "user"), (paths.legacy_themes_dir(), "legacy")]
                   + [(d / "themes", "system") for d in system])
    icon_roots = ([(paths.icons_dir(), "user"), (paths.legacy_icons_dir(), "legacy")]
                  + [(d / "icons", "system") for d in system])
    themes = _scan(theme_roots)
    icons = _scan(icon_roots)
    return Installed(
        styles=_sorted(t for t in themes.values() if "gtk3" in t.kinds),
        icons=_sorted(t for t in icons.values()
                      if "icons" in t.kinds and t.name not in ("hicolor", "default")),
        cursors=_sorted(t for t in icons.values() if "cursors" in t.kinds),
        shells=_sorted(t for t in themes.values() if "shell" in t.kinds),
    )


# --- reading the colors a theme actually defines -------------------------

_LIGHT = 1
_DARK = 2
_BOTH = _LIGHT | _DARK
_MAX_CSS_FILES = 40
_MAX_CSS_BYTES = 4 * 1024 * 1024
_MAX_IMPORT_DEPTH = 10
_MAX_MEDIA_DEPTH = 20
_SCHEME_ROLES = ("theme_bg_color", "theme_base_color", "theme_unfocused_bg_color")
_PALETTE_ROLES = ("theme_bg_color", "theme_fg_color", "theme_base_color",
                  "theme_text_color", "theme_selected_bg_color", "accent_color")


def _clamp_byte(value: float) -> int:
    return max(0, min(255, int(round(value))))


def parse_color(text) -> tuple[int, int, int] | None:
    """A literal CSS color as ``(r, g, b)``.

    Expressions (``shade()``, ``alpha()``, ``mix()``, ``@name``) and fully
    transparent colors return ``None`` so callers never guess.
    """
    if not isinstance(text, str):
        return None
    value = text.strip().lower()
    if not value or value.startswith("@") or value == "transparent":
        return None
    named = {"black": (0, 0, 0), "white": (255, 255, 255)}
    if value in named:
        return named[value]
    if value.startswith("#"):
        digits = value[1:]
        if not re.fullmatch(r"[0-9a-f]+", digits):
            return None
        if len(digits) in (3, 4):
            channels = [int(c * 2, 16) for c in digits]
        elif len(digits) in (6, 8):
            channels = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
        else:
            return None
        if len(channels) == 4:
            if channels[3] == 0:
                return None
            channels = channels[:3]
        return tuple(channels)
    match = re.fullmatch(r"rgba?\(\s*(.*?)\s*\)", value, re.DOTALL)
    if not match:
        return None
    parts = [p for p in re.split(r"[\s,/]+", match.group(1)) if p]
    if len(parts) < 3:
        return None
    channels = []
    for part in parts[:3]:
        try:
            if part.endswith("%"):
                number = float(part[:-1])
                channels.append(_clamp_byte(max(0.0, min(100.0, number)) * 255 / 100))
            else:
                number = float(part)
                if not math.isfinite(number):
                    return None
                channels.append(_clamp_byte(number))
        except ValueError:
            return None
    if len(parts) > 3:
        alpha = parts[3]
        try:
            if alpha.endswith("%"):
                amount = float(alpha[:-1]) / 100
            else:
                amount = float(alpha)
        except ValueError:
            return None
        if not math.isfinite(amount) or amount <= 0:
            return None
    return tuple(channels)


def _strip_comments(text: str) -> str:
    out = []
    i = 0
    quote = None
    while i < len(text):
        char = text[i]
        if quote is not None:
            out.append(char)
            if char == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in "\"'":
            quote = char
            out.append(char)
            i += 1
            continue
        if char == "/" and i + 1 < len(text) and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end < 0:
                break
            out.append(" ")
            i = end + 2
            continue
        out.append(char)
        i += 1
    return "".join(out)


def _scan_until(text: str, i: int, stops: str) -> int | None:
    """First top-level character in ``stops`` (quotes/parens skipped)."""
    quote = None
    depth = 0
    while i < len(text):
        char = text[i]
        if quote is not None:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in "\"'":
            quote = char
            i += 1
            continue
        if char in "([":
            depth += 1
            i += 1
            continue
        if char in ")]":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0 and char in stops:
            return i
        i += 1
    return None


def _matching_brace(text: str, opening: int) -> int | None:
    depth = 0
    quote = None
    i = opening
    while i < len(text):
        char = text[i]
        if quote is not None:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _split_media_queries(text: str) -> list[str]:
    """Split a media query list on top-level commas."""
    parts = []
    start = 0
    depth = 0
    quote = None
    i = 0
    while i < len(text):
        char = text[i]
        if quote is not None:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in "\"'":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return parts


def _query_mask(query: str) -> int:
    query = query.strip().lower()
    negate = False
    match = re.match(r"not\b", query)
    if match:
        negate = True
        query = query[match.end():].strip()
    dark = re.search(r"prefers-color-scheme\s*:\s*dark", query)
    light = re.search(r"prefers-color-scheme\s*:\s*light", query)
    if not dark and not light:
        # Unknown features (print, min-width, no-preference, ...) apply to
        # both variants whether or not the query is negated.
        return _BOTH
    if dark and light:
        mask = 0
    elif dark:
        mask = _DARK
    else:
        mask = _LIGHT
    if negate:
        mask = _BOTH & ~mask
    return mask


def _condition_mask(condition: str) -> int:
    """Which variants a media query list applies to.

    A comma is an OR of queries; ``not`` negates one query.  Unknown media
    features apply to both variants, as before.
    """
    if not condition.strip():
        return _BOTH
    mask = 0
    for query in _split_media_queries(condition):
        if query.strip():
            mask |= _query_mask(query)
    return mask


def _url_function_end(body: str, start: int) -> int | None:
    """Index of the ``)`` closing ``url(``, quote/escape aware."""
    i = start
    while i < len(body) and body[i].isspace():
        i += 1
    if i < len(body) and body[i] in "\"'":
        quote = body[i]
        i += 1
        while i < len(body):
            if body[i] == "\\":
                i += 2
                continue
            if body[i] == quote:
                break
            i += 1
        if i >= len(body):
            return None
        i += 1
        while i < len(body) and body[i].isspace():
            i += 1
        return i if i < len(body) and body[i] == ")" else None
    while i < len(body):
        if body[i] == "\\":
            i += 2
            continue
        if body[i] == ")":
            return i
        i += 1
    return None


def _import_target(statement: str) -> tuple[str, str] | None:
    body = statement[len("@import"):].strip()
    if body.endswith(";"):
        body = body[:-1].strip()
    if not body:
        return None
    if body.lower().startswith("url("):
        close = _url_function_end(body, 4)
        if close is None:
            return None
        target = body[4:close].strip()
        rest = body[close + 1:].strip()
    else:
        match = re.match(r"([\"'])(.*?)\1(.*)$", body, re.DOTALL)
        if match:
            target, rest = match.group(2), match.group(3).strip()
        else:
            parts = body.split(None, 1)
            target = parts[0]
            rest = parts[1] if len(parts) > 1 else ""
    if len(target) >= 2 and target[0] in "\"'" and target[-1] == target[0]:
        target = target[1:-1]
    return target, rest


def _is_local_import(target: str) -> bool:
    if not target or target.startswith(("/", "//")):
        return False
    return re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target) is None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _parse_css_file(path: Path, mask: int, root: Path, light: dict, dark: dict,
                    state: dict, depth: int, stack: set) -> None:
    if depth > _MAX_IMPORT_DEPTH or state["files"] >= _MAX_CSS_FILES:
        return
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return
    if resolved in stack or not _inside(resolved, root):
        return
    try:
        if path.stat().st_size > _MAX_CSS_BYTES:
            return
        text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return
    state["files"] += 1
    stack.add(resolved)
    try:
        _scan_css(_strip_comments(text), mask, path.parent, root, light, dark,
                  state, depth, stack, 0)
    finally:
        stack.discard(resolved)


def _scan_css(text: str, mask: int, base_dir: Path, root: Path, light: dict,
              dark: dict, state: dict, depth: int, stack: set,
              media_depth: int) -> None:
    i = 0
    while i < len(text):
        char = text[i]
        if char.isspace():
            i += 1
            continue
        if char == "@":
            match = re.match(r"@([A-Za-z-]+)", text[i:])
            if not match:
                i += 1
                continue
            name = match.group(1).lower()
            if name == "import":
                end = _scan_until(text, i, ";")
                if end is None:
                    break
                target = _import_target(text[i:end + 1])
                if target is not None:
                    url, media = target
                    if media.strip() and not state.get("media", True):
                        i = end + 1   # GTK 3 doesn't understand media queries
                        continue
                    submask = mask & _condition_mask(media)
                    if submask and _is_local_import(url):
                        _parse_css_file(base_dir / url, submask, root, light, dark,
                                        state, depth + 1, stack)
                i = end + 1
                continue
            if name == "media":
                opening = _scan_until(text, i, "{")
                if opening is None:
                    break
                closing = _matching_brace(text, opening)
                if closing is None:
                    break
                submask = mask & _condition_mask(text[i + match.end():opening])
                if not state.get("media", True):
                    submask = 0   # GTK 3 skips @media blocks entirely
                if submask and media_depth < _MAX_MEDIA_DEPTH:
                    _scan_css(text[opening + 1:closing], submask, base_dir, root,
                              light, dark, state, depth, stack, media_depth + 1)
                i = closing + 1
                continue
            if name == "define-color":
                end = _scan_until(text, i, ";")
                if end is None:
                    break
                statement = text[i:end + 1]
                definition = re.match(r"@define-color\s+([^\s;]+)\s+(.+?)\s*;?$",
                                      statement, re.DOTALL | re.IGNORECASE)
                if definition:
                    color_name = definition.group(1)
                    value = definition.group(2).strip()
                    if mask & _LIGHT:
                        light[color_name] = value
                    if mask & _DARK:
                        dark[color_name] = value
                i = end + 1
                continue
            # Unknown at-rule: skip its statement or balanced block.
            opening = _scan_until(text, i, "{")
            end = _scan_until(text, i, ";")
            if opening is not None and (end is None or opening < end):
                closing = _matching_brace(text, opening)
                if closing is None:
                    break
                i = closing + 1
            elif end is not None:
                i = end + 1
            else:
                break
            continue
        # Ordinary style rule: skip its block (or a stray semicolon).
        opening = _scan_until(text, i, "{")
        end = _scan_until(text, i, ";")
        if opening is not None and (end is None or opening < end):
            closing = _matching_brace(text, opening)
            if closing is None:
                break
            i = closing + 1
        elif end is not None:
            i = end + 1
        else:
            break


def css_colors(theme_path, dark: bool = False) -> dict[str, str]:
    """The final ``@define-color`` values for one light/dark variant.

    GTK loads ``gtk-dark.css`` *instead of* ``gtk.css`` for the dark
    variant; it is not an overlay.  Imports are applied in order and the
    last definition wins, including non-literal expressions.
    """
    root_path = Path(theme_path)
    try:
        root = root_path.resolve()
    except OSError:
        root = root_path
    gtk3 = root_path / "gtk-3.0"
    if dark and (gtk3 / "gtk-dark.css").is_file():
        chosen = gtk3 / "gtk-dark.css"
    elif (gtk3 / "gtk.css").is_file():
        chosen = gtk3 / "gtk.css"
    else:
        chosen = None
    state = {"files": 0}
    if chosen is not None:
        light: dict = {}
        dark_colors: dict = {}
        _parse_css_file(chosen, _BOTH, root, light, dark_colors, state, 0, set())
        # Keep toolkit results separate (review m1): a GTK 3 file that only
        # has expressions stays "unknown" for that variant rather than
        # borrowing the GTK 4 file's colors.
        return dark_colors if dark else light
    # No GTK 3 file at all: the GTK 4 stylesheet is the only evidence.
    light = {}
    dark_colors = {}
    _parse_css_file(root_path / "gtk-4.0" / "gtk.css", _BOTH, root,
                    light, dark_colors, state, 0, set())
    return dark_colors if dark else light


def css_file_colors(path, dark: bool = False, media: bool = True,
                    root=None) -> dict[str, str]:
    """The final ``@define-color`` values of one CSS file (and its imports).

    ``media=False`` reads it the way GTK 3 does: ``@media`` blocks and
    media-conditioned imports are ignored for both variants.  Imports are
    followed only inside ``root`` (default: the file's folder).
    """
    path = Path(path)
    root_path = Path(root) if root is not None else path.parent
    try:
        resolved_root = root_path.resolve()
    except (OSError, RuntimeError):
        resolved_root = root_path
    light: dict = {}
    dark_colors: dict = {}
    if path.is_file():
        state = {"files": 0, "media": media}
        _parse_css_file(path, _BOTH, resolved_root, light, dark_colors, state, 0, set())
    return dark_colors if dark else light


def css_variant_colors(directory, dark: bool = False, media: bool = True) -> dict[str, str]:
    """Colors from a toolkit folder's ``gtk-dark.css`` (dark, when there is
    one) or ``gtk.css``.  Imports may reach anywhere in the theme folder."""
    directory = Path(directory)
    chosen = directory / "gtk-dark.css"
    if not (dark and chosen.is_file()):
        chosen = directory / "gtk.css"
    return css_file_colors(chosen, dark, media, root=directory.parent)


def _direct_local_imports(path: Path, root: Path) -> list[Path]:
    try:
        if path.stat().st_size > _MAX_CSS_BYTES:
            return []
        text = _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    found = []
    for match in re.finditer(r"@import\b", text, re.IGNORECASE):
        end = _scan_until(text, match.start(), ";")
        if end is None:
            break
        target = _import_target(text[match.start():end + 1])
        if target is None or not _is_local_import(target[0]):
            continue
        try:
            resolved = (path.parent / target[0]).resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if _inside(resolved, root) and resolved not in found:
            found.append(resolved)
    return found


def local_css_imports(path, root=None, direct: bool = False) -> list[Path]:
    """Local files a stylesheet imports, resolved, in discovery order.

    Transitive unless ``direct``; depth- and count-limited.  The file itself
    is included when an import cycle leads back to it.  Only files inside
    ``root`` (default: the file's folder) are followed.
    """
    path = Path(path)
    root_path = Path(root) if root is not None else path.parent
    try:
        root_resolved = root_path.resolve()
    except (OSError, RuntimeError):
        root_resolved = root_path
    found: list[Path] = []
    frontier = [path]
    for _depth in range(_MAX_IMPORT_DEPTH):
        following = []
        for current in frontier:
            for target in _direct_local_imports(current, root_resolved):
                if target not in found and len(found) < _MAX_CSS_FILES:
                    found.append(target)
                    following.append(target)
        if direct or not following:
            break
        frontier = following
    return found


def _luminance(rgb: tuple[int, int, int]) -> float:
    def linear(channel: int) -> float:
        value = channel / 255
        if value <= 0.04045:
            return value / 12.92
        return ((value + 0.055) / 1.055) ** 2.4
    r, g, b = (linear(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def scheme_from_colors(colors: dict) -> str | None:
    """``"prefer-dark"``/``"default"`` from literal background colors."""
    for name in _SCHEME_ROLES:
        if name not in colors:
            continue
        rgb = parse_color(colors[name])
        if rgb is None:
            continue
        return "prefer-dark" if _luminance(rgb) < 0.5 else "default"
    return None


def scheme_from_css(theme_path, dark: bool = False, colors=None) -> str | None:
    if colors is None:
        colors = css_colors(theme_path, dark)
    return scheme_from_colors(colors)


def palette(theme_path, dark: bool = False, colors=None) -> list[tuple[str, str]]:
    """The literal colors worth previewing, in a stable role order."""
    if colors is None:
        colors = css_colors(theme_path, dark)
    result = []
    for role in _PALETTE_ROLES:
        raw = colors.get(role)
        if raw is not None and parse_color(raw) is not None:
            result.append((role, raw))
    return result


def default_palette(dark: bool = False) -> list[tuple[str, str]]:
    if dark:
        values = {
            "theme_bg_color": "#242424",
            "theme_fg_color": "#ffffff",
            "theme_base_color": "#1e1e1e",
            "theme_text_color": "#ffffff",
            "theme_selected_bg_color": "#3584e4",
            "accent_color": "#78aeed",
        }
    else:
        values = {
            "theme_bg_color": "#fafafa",
            "theme_fg_color": "#2e2e2e",
            "theme_base_color": "#ffffff",
            "theme_text_color": "#2e2e2e",
            "theme_selected_bg_color": "#3584e4",
            "accent_color": "#3584e4",
        }
    return [(role, values[role]) for role in _PALETTE_ROLES]


def fingerprint(path) -> str:
    """A metadata fingerprint for a file or tree ("" if missing)."""
    path = Path(path)
    try:
        # copytree follows a symlinked root, so the fingerprint must too;
        # otherwise source_fp would describe the link, not the copied bytes.
        if path.is_symlink() and path.is_dir():
            path = path.resolve()
        root_stat = path.lstat()
    except (OSError, RuntimeError, ValueError):
        return ""
    entries = [path]
    if stat.S_ISDIR(root_stat.st_mode) and not stat.S_ISLNK(root_stat.st_mode):
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            dirnames.sort()
            filenames.sort()
            for name in dirnames + filenames:
                entries.append(Path(dirpath) / name)
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda p: str(p.relative_to(path))):
        try:
            info = entry.lstat()
        except OSError:
            return ""
        relative = "." if entry == path else str(entry.relative_to(path))
        if stat.S_ISLNK(info.st_mode):
            kind = "L"
        elif stat.S_ISDIR(info.st_mode):
            kind = "D"
        else:
            kind = "F"
        digest.update(relative.encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        digest.update(f"{kind} {info.st_size} {info.st_mtime_ns} {info.st_ino}\n".encode())
    return digest.hexdigest()


def tree_hash(path) -> str | None:
    """A content hash for a file or tree; ``None`` if missing/unreadable.

    Used only by the explicit copy-maintenance actions, never on the
    normal status path.
    """
    path = Path(path)
    digest = hashlib.sha256()

    def add(relative: str, entry: Path, info) -> None:
        digest.update(relative.encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        if stat.S_ISLNK(info.st_mode):
            digest.update(b"L\0")
            digest.update(os.readlink(entry).encode("utf-8", "surrogateescape"))
        elif stat.S_ISDIR(info.st_mode):
            digest.update(b"D\0")
        elif stat.S_ISREG(info.st_mode):
            digest.update(b"F\0")
            digest.update(str(info.st_size).encode())
            digest.update(b"\0")
            with entry.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
        else:
            digest.update(b"O\0")
        digest.update(b"\n")

    try:
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
            add(".", path, info)
            entries = []
            for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
                dirnames.sort()
                filenames.sort()
                for name in dirnames + filenames:
                    entries.append(Path(dirpath) / name)
            for entry in sorted(entries, key=lambda p: str(p.relative_to(path))):
                add(str(entry.relative_to(path)), entry, entry.lstat())
        else:
            add(".", path, info)
    except (OSError, ValueError):
        return None
    return digest.hexdigest()
