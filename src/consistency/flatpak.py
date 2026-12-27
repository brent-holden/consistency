# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Letting Flatpak apps see the theme.

Flatpak apps already get icons and cursors from ~/.local/share/icons and
the host's /usr/share/icons.  They can't see ~/.local/share/themes or the
GTK 4 styles in ~/.config/gtk-4.0, and that includes Electron apps from
Flathub (Slack, VS Code…), which draw their title bar with GTK 3.  Read-only
access to both, in Flatpak's global user override (what ``flatpak override
--user --filesystem=…`` writes), fixes that: Flatpak mirrors them into each
app's own data and config folders, which is where GTK looks.

~/.config/gtk-3.0 is deliberately not shared: Flatpak only mirrors whole
folders into an app's config folder, and that one also holds GTK 3
bookmarks.  So Flatpak GTK 3/Electron apps never see settings.ini and can't
follow Dark Style for a theme with separate light and dark files; a named
variant (Orchis-Dark) works everywhere.

Only the ``filesystems`` key is edited: our two entries are added (replacing
any other entry for the same folders, such as a "!" that blocks them) or
removed, and everything else in the file is kept.

The global override applies to Consistency too, and would make the folders
it writes read-only for it; its own per-app override gives that back (an
app's own override wins over the global one).
"""

from __future__ import annotations

import configparser
import os
import shutil
from pathlib import Path

from . import APP_ID, paths
from .i18n import _

ENTRIES = ("xdg-data/themes:ro", "xdg-config/gtk-4.0:ro")
SELF_ENTRIES = ("xdg-data/themes:create", "xdg-config/gtk-4.0:create")
_GROUP, _KEY = "Context", "filesystems"


class FlatpakError(Exception):
    pass


def available() -> bool:
    """Whether Flatpak is in use here (and, in our sandbox, reachable)."""
    if paths.in_flatpak():
        return _sandbox_allows()
    return shutil.which("flatpak") is not None or (paths.data_home() / "flatpak").is_dir()


def _sandbox_allows(info_path: str = "/.flatpak-info") -> bool:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    try:
        parser.read(info_path, encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        return False
    allowed = False
    for entry in _split(parser.get("Context", "filesystems", fallback="")):
        if _bare(entry) == "xdg-data/flatpak/overrides":
            allowed = not entry.startswith("!") and not entry.endswith(":ro")
    return allowed


def _split(value: str) -> list[str]:
    return [v for v in (s.strip() for s in value.split(";")) if v]


def _bare(entry: str) -> str:
    entry = entry.lstrip("!")
    head, sep, mode = entry.rpartition(":")
    return head if sep and mode in ("ro", "rw", "create") else entry


def global_file() -> Path:
    return paths.flatpak_overrides_dir() / "global"


def self_file() -> Path:
    return paths.flatpak_overrides_dir() / APP_ID


def _load(path: Path):
    from gi.repository import GLib

    keyfile = GLib.KeyFile()
    if path.exists():
        try:
            keyfile.load_from_file(str(path), GLib.KeyFileFlags.KEEP_COMMENTS)
        except GLib.Error as exc:
            raise FlatpakError(_(
                "Couldn't read Flatpak's settings: {error}").format(
                    error=exc.message)) from exc
    return keyfile


def _entries(keyfile) -> list[str]:
    from gi.repository import GLib

    try:
        return _split(keyfile.get_string(_GROUP, _KEY))
    except GLib.Error:
        return []


def _save(keyfile, path: Path, entries: list[str], drop_empty: bool = False) -> None:
    if entries:
        keyfile.set_string(_GROUP, _KEY, ";".join(entries) + ";")
    else:
        try:
            keyfile.remove_key(_GROUP, _KEY)
        except Exception:  # noqa: BLE001 (wasn't there)
            pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if drop_empty and not any(keyfile.get_keys(g)[0] for g in keyfile.get_groups()[0]):
            path.unlink(missing_ok=True)
            return
        tmp = path.with_name(f".{path.name}.consistency-tmp")
        tmp.write_text(keyfile.to_data()[0], encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        raise FlatpakError(_(
            "Couldn't change Flatpak's settings: {error}").format(error=exc)) from exc


def shared() -> bool:
    try:
        entries = _entries(_load(global_file()))
    except FlatpakError:
        return False
    return all(e in entries for e in ENTRIES)


def _set_self(on: bool) -> None:
    keyfile = _load(self_file())
    entries = [e for e in _entries(keyfile) if e not in SELF_ENTRIES]
    if on:
        entries += list(SELF_ENTRIES)
    _save(keyfile, self_file(), entries, drop_empty=True)


def self_ok() -> bool:
    """False if the global override takes write access away from
    Consistency (our entries there, without our own override)."""
    try:
        theirs = {_bare(e) for e in _entries(_load(global_file()))}
        mine = _entries(_load(self_file()))
    except FlatpakError:
        return True
    blocked = any(_bare(e) in theirs for e in ENTRIES)
    return not blocked or all(e in mine for e in SELF_ENTRIES)


def repair_self() -> bool:
    """Give Consistency its write access back if the global override (set
    by hand, or by another app) took it away.  Returns True when it is
    running without that access now and has to be restarted."""
    if os.environ.get("CONSISTENCY_NO_HOST_WRITES") == "1":
        return False
    if not self_ok():
        _set_self(True)
    if not paths.in_flatpak():
        return False
    return any(d.is_dir() and not os.access(d, os.W_OK)
               for d in (paths.themes_dir(), paths.gtk4_config_dir()))


def set_shared(on: bool) -> None:
    if os.environ.get("CONSISTENCY_NO_HOST_WRITES") == "1":
        raise FlatpakError(_(
            "Changing desktop settings is disabled (test mode)."))
    if on:   # first, so Consistency never loses its own access
        _set_self(True)
    keyfile = _load(global_file())
    ours = {_bare(e) for e in ENTRIES}
    if on:
        entries = [e for e in _entries(keyfile) if _bare(e) not in ours] + list(ENTRIES)
    else:
        entries = [e for e in _entries(keyfile) if e not in ENTRIES]
    _save(keyfile, global_file(), entries)
    if not on:
        _set_self(False)
