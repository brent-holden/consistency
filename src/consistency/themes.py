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
