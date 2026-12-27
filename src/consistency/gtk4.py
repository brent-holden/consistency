# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""GTK 4 / libadwaita apps: styles in ~/.config/gtk-4.0.

libadwaita ignores the gtk-theme setting.  The only way to restyle those
apps is a stylesheet in ~/.config/gtk-4.0, so a theme's gtk-4.0 folder is
copied there.  Whatever the user had is moved to a backup first, and a
record of exactly what was copied lets "Default" remove only that.

Some themes (WhiteSur, for one) ship gtk-4.0/gtk.css as a single
``@import url("resource:///org/gnome/theme/gtk.css")`` from a gtk.gresource
next to it.  GTK only loads that bundle for themes in a themes folder,
never from ~/.config/gtk-4.0, so a plain copy silently does nothing.  The
bundle is unpacked into ordinary files instead.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import paths, themes
from .i18n import _

STATE = ".consistency-gtk4.json"
BACKUP = ".consistency-backup"
INSTALLING = ".consistency-installing.json"
_RESOURCE_REF = re.compile(r"resource://(/[^\"')\s]+)")
# Resources every GTK 4 app has; a user stylesheet may import these.
_BUILTIN = ("/org/gtk/", "/org/gnome/Adwaita/", "/org/gnome/adwaita/")


class Gtk4Error(Exception):
    pass


def _plain_name(name) -> bool:
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    if name != Path(name).name or "\x00" in name:
        return False
    try:
        os.fsencode(name)
    except (UnicodeEncodeError, ValueError):
        return False
    return True


def _within(path: Path, root: Path) -> bool:
    try:
        return path.resolve(strict=True).is_relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def _foreign_resources(css: str) -> list[str]:
    return [r for r in _RESOURCE_REF.findall(css) if not r.startswith(_BUILTIN)]


def _read_state() -> dict | None:
    try:
        data = json.loads((paths.gtk4_config_dir() / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    created = [n for n in data.get("created", [])
               if _plain_name(n) and not n.startswith(".consistency")]
    theme = data.get("theme") if isinstance(data.get("theme"), str) else ""
    source_path = data.get("source_path")
    if not isinstance(source_path, str) or not source_path:
        source_path = ""
    else:
        try:
            valid = paths.is_theme_source(paths.resolve_host_path(source_path))
        except (OSError, RuntimeError, ValueError):
            valid = False
        if not valid:
            source_path = ""
    source_fp = data.get("source_fp")
    if not isinstance(source_fp, str):
        source_fp = ""
    return {"theme": theme, "created": created,
            "source_path": source_path, "source_fp": source_fp}


def applied() -> str:
    """The theme whose styles Consistency put in ~/.config/gtk-4.0 ("" if none)."""
    state = _read_state()
    return state["theme"] if state else ""


def applied_source() -> tuple[str, str]:
    """The (source_path, source_fp) recorded for the applied styles."""
    state = _read_state()
    if not state:
        return "", ""
    return state["source_path"], state["source_fp"]


def stale() -> bool:
    """Whether the original source's GTK 4 styles changed since we applied."""
    state = _read_state()
    if not state or not state["source_path"] or not state["source_fp"]:
        return False   # old state, or staleness unknown
    source = paths.resolve_host_path(Path(state["source_path"]))
    if not source.is_dir():
        return False   # source gone; the installed copy still works
    return themes.fingerprint(source / "gtk-4.0") != state["source_fp"]


def broken() -> bool:
    """Whether ~/.config/gtk-4.0/gtk.css imports styles GTK 4 can't find."""
    try:
        css = (paths.gtk4_config_dir() / "gtk.css").read_text(encoding="utf-8",
                                                               errors="replace")
    except OSError:
        return False
    return bool(_foreign_resources(css))


def foreign() -> bool:
    """Styles in ~/.config/gtk-4.0 that Consistency didn't put there."""
    return not applied() and (paths.gtk4_config_dir() / "gtk.css").is_file()


def incomplete() -> bool:
    """Whether files recorded as installed are missing from ~/.config/gtk-4.0."""
    state = _read_state()
    if not state or not state["created"]:
        return False
    cfg = paths.gtk4_config_dir()
    return any(not os.path.lexists(cfg / name) for name in state["created"])


def _unpack_gresource(stage: Path) -> None:
    css_files = [p for p in stage.rglob("*.css") if p.is_file()]
    refs = set()
    for path in css_files:
        refs.update(_foreign_resources(path.read_text(encoding="utf-8", errors="replace")))
    if not refs:
        return
    bundle = stage / "gtk.gresource"
    if not bundle.is_file():
        raise Gtk4Error(_(
            "This theme's GTK 4 styles refer to files it doesn't include."))
    from gi.repository import Gio, GLib

    try:
        resource = Gio.Resource.load(str(bundle))
    except GLib.Error as exc:
        raise Gtk4Error(_(
            "Couldn't read the theme's GTK 4 styles: {error}").format(
                error=exc.message)) from exc
    prefix = posixpath.commonpath([posixpath.dirname(r) for r in refs]).rstrip("/")
    if not prefix:
        raise Gtk4Error(_(
            "This theme's GTK 4 styles are packed in a way that can't be unpacked."))

    def walk(path: str):
        try:
            names = resource.enumerate_children(path, Gio.ResourceLookupFlags.NONE)
        except GLib.Error:
            return
        for name in names:
            if name.endswith("/"):
                yield from walk(path + name)
            else:
                yield path + name

    unpacked = 0
    for rpath in walk(prefix + "/"):
        parts = rpath[len(prefix) + 1:].split("/")
        if any(p in ("", ".", "..") for p in parts):
            continue
        dest = stage.joinpath(*parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = resource.lookup_data(rpath, Gio.ResourceLookupFlags.NONE).get_data()
        dest.unlink(missing_ok=True)   # (the one-line stubs get replaced)
        dest.write_bytes(data)
        unpacked += 1
    if not unpacked:
        raise Gtk4Error(_(
            "This theme's GTK 4 styles are packed in a way that can't be unpacked."))
    bundle.unlink()
    for path in (p for p in stage.rglob("*.css") if p.is_file()):
        text = path.read_text(encoding="utf-8", errors="replace")
        if f"resource://{prefix}/" in text:
            rel = os.path.relpath(stage, path.parent)
            path.write_text(text.replace(f"resource://{prefix}/",
                                         "" if rel == "." else rel + "/"), encoding="utf-8")


def _remove(directory: Path, names: list[str]) -> None:
    for name in names:
        if not _plain_name(name):
            continue
        path = directory / name
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def apply(theme_name: str, theme_path: Path, source_path: Path | None = None,
          source_fp: str | None = None) -> None:
    """Put a theme's GTK 4 styles in ~/.config/gtk-4.0.

    ``source_path``/``source_fp`` record where the styles came from so
    :func:`stale` can compare against the original source, not the copy.
    """
    theme_path = Path(theme_path)
    if source_path is None:
        source_path = theme_path
    source_path = Path(source_path)
    if source_fp is None:
        source_fp = themes.fingerprint(source_path / "gtk-4.0")
    src_root = theme_path / "gtk-4.0"
    if not (src_root / "gtk.css").is_file():
        raise Gtk4Error(_(
            "“{name}” has no styles for GTK 4 apps.").format(name=theme_name))
    with tempfile.TemporaryDirectory(prefix="consistency-gtk4-") as tmp:
        stage = Path(tmp) / "gtk-4.0"
        try:
            shutil.copytree(src_root, stage, symlinks=False,
                            ignore=lambda d, names: [n for n in names
                                                     if not _within(Path(d) / n, theme_path)])
        except OSError as exc:
            raise Gtk4Error(_(
                "Couldn't read the theme's GTK 4 styles: {error}").format(
                    error=exc)) from exc
        _unpack_gresource(stage)
        _install(theme_name, stage, source_path, source_fp)


def _write_journal(cfg: Path, theme_name: str, processed: list[str]) -> None:
    tmp = cfg / (INSTALLING + ".tmp")
    tmp.write_text(json.dumps({"theme": theme_name, "processed": processed}),
                   encoding="utf-8")
    tmp.replace(cfg / INSTALLING)


def _clear_journal(cfg: Path) -> None:
    try:
        (cfg / INSTALLING).unlink(missing_ok=True)
    except OSError:
        pass


def _recover_journal(cfg: Path) -> None:
    """Remove files from an interrupted install so backups can be restored.

    The journal lists only targets that were already moved aside (or were
    absent) before their new file was written, so an unprocessed user file
    is never removed.
    """
    try:
        data = json.loads((cfg / INSTALLING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        processed = [n for n in data.get("processed", []) if _plain_name(n)]
        state = _read_state()
        completed = (state is not None
                     and data.get("theme") == state["theme"]
                     and all(name in state["created"] for name in processed))
        if not completed:
            _remove(cfg, processed)
    _clear_journal(cfg)


def _install(theme_name: str, stage: Path, source_path: Path, source_fp: str) -> None:
    cfg = paths.gtk4_config_dir()
    try:
        cfg.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise Gtk4Error(_(
            "Couldn't write to {path}: {error}").format(path=cfg, error=exc)) from exc
    _recover_journal(cfg)   # finish any interrupted earlier install first
    backup = cfg / BACKUP
    state = _read_state()
    if state:   # replacing a theme of ours; the user's backup stays
        _remove(cfg, state["created"])
    created: list[str] = []
    processed: list[str] = []
    moved: list[tuple[Path, Path]] = []
    try:
        _write_journal(cfg, theme_name, processed)
        for entry in sorted(stage.iterdir()):
            if entry.name.startswith("."):
                continue
            target = cfg / entry.name
            if os.path.lexists(target):   # the user's own file: keep it safe
                backup.mkdir(exist_ok=True)
                dest = backup / entry.name
                if os.path.lexists(dest):
                    dest = backup / f"{entry.name}.{time.strftime('%Y%m%d-%H%M%S')}"
                target.rename(dest)
                moved.append((dest, target))
            # Record the target only after it is absent, before writing the
            # new file, so recovery never removes an untouched user file.
            processed.append(entry.name)
            _write_journal(cfg, theme_name, processed)
            if entry.is_dir():
                shutil.copytree(entry, target)
            else:
                shutil.copy2(entry, target)
            created.append(entry.name)
        tmp = cfg / (STATE + ".tmp")
        tmp.write_text(json.dumps({
            "theme": theme_name, "created": created,
            "source_path": str(source_path), "source_fp": source_fp,
        }), encoding="utf-8")
        tmp.replace(cfg / STATE)
        _clear_journal(cfg)
    except OSError as exc:
        _remove(cfg, processed)
        for dest, original in reversed(moved):
            try:
                if not os.path.lexists(original):
                    dest.rename(original)
            except OSError:
                pass
        _clear_journal(cfg)
        raise Gtk4Error(_(
            "Couldn't apply the theme to GTK 4 apps: {error}").format(error=exc)) from exc


def revert() -> None:
    """Remove our styles and put the user's own files back."""
    cfg = paths.gtk4_config_dir()
    _recover_journal(cfg)
    state = _read_state()
    if state:
        _remove(cfg, state["created"])
    backup = cfg / BACKUP
    if backup.is_dir() and not backup.is_symlink():
        for item in list(backup.iterdir()):
            if not os.path.lexists(cfg / item.name):
                item.rename(cfg / item.name)
        try:
            backup.rmdir()
        except OSError:
            pass   # something we couldn't restore stays in the backup
    (cfg / STATE).unlink(missing_ok=True)
    _clear_journal(cfg)
