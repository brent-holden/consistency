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

import hashlib
import json
import os
import posixpath
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import compat, paths, themes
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
    # 0.2.1 fields; older state means the light gtk.css and no compat layer.
    variant = data.get("variant") if data.get("variant") in ("light", "dark") else "light"
    fixes = data.get("compat_fixes")
    fixes = [f for f in fixes if isinstance(f, str)] if isinstance(fixes, list) else []
    compat_version = data.get("compat")
    css_sha256 = data.get("css_sha256")
    return {"theme": theme, "created": created,
            "source_path": source_path, "source_fp": source_fp,
            "variant": variant,
            "variant_limited": data.get("variant_limited") is True,
            "compat": compat_version if isinstance(compat_version, int) else 0,
            "compat_fixes": fixes,
            "css_sha256": css_sha256 if isinstance(css_sha256, str) else ""}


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


def applied_variant() -> str:
    """"dark" when the theme's gtk-dark.css was installed as gtk.css."""
    state = _read_state()
    return state["variant"] if state else "light"


def variant_limited() -> bool:
    """Whether a dark variant was wanted but couldn't be installed safely
    (its imports would have made gtk.css import itself)."""
    state = _read_state()
    return bool(state and state["variant_limited"])


def desired_variant(theme_path, dark: bool) -> str:
    """The variant :func:`apply` would install for this theme."""
    if dark and (Path(theme_path) / "gtk-4.0" / "gtk-dark.css").is_file():
        return "dark"
    return "light"


def installed_files() -> list[str]:
    """Names Consistency put in ~/.config/gtk-4.0."""
    state = _read_state()
    return list(state["created"]) if state else []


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


# --- the installed gtk.css: compatibility layer and user edits -------------

_css_cache: dict = {}
BACKUPS_KEEP = 5
_BACKUP_NAME = re.compile(r"^gtk\.css\.pre-\d{8}-\d{6}-([0-9a-f]{8})$")


def clear_cache() -> None:
    _css_cache.clear()


def _installed_css_info() -> dict:
    """Facts about the installed gtk.css, cached by (path, mtime, size)."""
    path = paths.gtk4_config_dir() / "gtk.css"
    try:
        info = path.stat()
    except OSError:
        return {"compat": "unneeded", "scss": False, "sha256": ""}
    key = (str(path), info.st_mtime_ns, info.st_size)
    cached = _css_cache.get("installed")
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        data = b"" if path.is_symlink() else path.read_bytes()
    except OSError:
        data = b""
    text = data.decode("utf-8", "surrogateescape")
    result = {
        "compat": compat.file_status(path, paths.gtk4_config_dir()),
        "scss": compat.has_uncompiled_scss(text),
        "sha256": hashlib.sha256(data).hexdigest() if data else "",
    }
    _css_cache["installed"] = (key, result)
    return result


def compat_status() -> str:
    """:func:`compat.status` of the installed gtk.css (only meaningful
    when Consistency installed it)."""
    if not applied():
        return "unneeded"
    return _installed_css_info()["compat"]


def uncompiled_scss() -> bool:
    if not applied():
        return False
    return _installed_css_info()["scss"]


def css_modified() -> bool:
    """Whether the installed gtk.css differs from what Consistency wrote.
    Old state without a hash counts as modified (it is backed up once)."""
    state = _read_state()
    if not state or not (paths.gtk4_config_dir() / "gtk.css").is_file():
        return False
    return _installed_css_info()["sha256"] != state["css_sha256"]


def _backups_dir() -> Path:
    return paths.state_home() / "backups"


def backup_possible() -> bool:
    """Read-only: would :func:`backup_installed_css` succeed?"""
    if not css_modified():
        return True
    probe = _backups_dir()
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return probe.is_dir() and os.access(probe, os.W_OK | os.X_OK) and os.access(
        paths.gtk4_config_dir() / "gtk.css", os.R_OK)


def needs_compat_repair() -> bool:
    """The compatibility layer is missing or outdated and can be repaired
    without losing anything (a changed gtk.css can be backed up first)."""
    return compat_status() in ("missing", "stale") and backup_possible()


def backup_installed_css() -> bool:
    """Save a user-modified installed gtk.css before replacing it.

    Deduplicated by content hash and capped at the newest
    :data:`BACKUPS_KEEP`.  True when nothing needed saving or the backup
    worked.
    """
    if not css_modified():
        return True
    source = paths.gtk4_config_dir() / "gtk.css"
    directory = _backups_dir()
    try:
        data = source.read_bytes()
        sha8 = hashlib.sha256(data).hexdigest()[:8]
        directory.mkdir(parents=True, exist_ok=True)
        ours = sorted(p.name for p in directory.iterdir() if _BACKUP_NAME.match(p.name))
        if not any(_BACKUP_NAME.match(n).group(1) == sha8 for n in ours):
            name = f"gtk.css.pre-{time.strftime('%Y%m%d-%H%M%S')}-{sha8}"
            fd, tmp = tempfile.mkstemp(prefix=".gtk-css-", dir=directory)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.replace(tmp, directory / name)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            ours = sorted(set(ours) | {name})
        for old in ours[:-BACKUPS_KEEP]:
            try:
                (directory / old).unlink()
            except OSError:
                pass
    except OSError:
        return False
    return True


# --- installing ---------------------------------------------------------------

def _dark_variant_plan(stage: Path) -> str:
    """How to make gtk-dark.css the installed gtk.css.

    ``swap``: it doesn't import gtk.css, so copy it over.  ``rewrite``: it
    is an overlay that imports gtk.css directly; keep the light file as
    gtk-light.css and point the import there.  ``limited``: anything else
    (self, transitive or reverse imports, or a name in the way), where a
    swap could make gtk.css import itself; the light file stays.
    """
    try:
        gtk = (stage / "gtk.css").resolve()
        dark = (stage / "gtk-dark.css").resolve()
    except (OSError, RuntimeError):
        return "limited"
    closure = themes.local_css_imports(dark, stage)
    if gtk not in closure and dark not in closure:
        return "swap"
    direct = themes.local_css_imports(dark, stage, direct=True)
    if dark in closure or gtk not in direct:
        return "limited"
    for other in direct:
        if other == gtk:
            continue
        reach = themes.local_css_imports(other, stage)
        if other == dark or gtk in reach or dark in reach:
            return "limited"
    if dark in themes.local_css_imports(gtk, stage):
        return "limited"
    if os.path.lexists(stage / "gtk-light.css"):
        return "limited"
    return "rewrite"


def _rewrite_import(path: Path, old: str, new: str) -> None:
    """Point ``@import``s of ``old`` (next to ``path``) at ``new``."""
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    target_path = (path.parent / old).resolve()
    out = []
    pos = 0
    for match in re.finditer(r"@import\b", text, re.IGNORECASE):
        if match.start() < pos:
            continue
        end = themes._scan_until(text, match.start(), ";")
        if end is None:
            break
        statement = text[match.start():end + 1]
        target = themes._import_target(statement)
        if target is not None and themes._is_local_import(target[0]):
            try:
                same = (path.parent / target[0]).resolve() == target_path
            except (OSError, RuntimeError, ValueError):
                same = False
            if same:
                head, _sep, _tail = target[0].rpartition("/")
                replacement = (head + "/" if head else "") + new
                statement = statement.replace(target[0], replacement, 1)
        out.append(text[pos:match.start()])
        out.append(statement)
        pos = end + 1
    out.append(text[pos:])
    path.write_text("".join(out), encoding="utf-8", errors="surrogateescape")


def _select_variant(stage: Path, dark: bool,
                    theme_has_dark: bool = False) -> tuple[str, bool]:
    """Put the wanted variant in stage/gtk.css.  GTK 4 loads only the
    per-user gtk.css, never a gtk-dark.css next to it.

    Returns ``(variant, limited)``; ``limited`` means a dark file exists but
    can't be installed (unsafe imports, or a link out of the theme that was
    not copied), so asking again must not re-apply forever.
    """
    if not dark:
        return "light", False
    if not (stage / "gtk-dark.css").is_file():
        return "light", theme_has_dark
    plan = _dark_variant_plan(stage)
    if plan == "swap":
        shutil.copyfile(stage / "gtk-dark.css", stage / "gtk.css")
        return "dark", False
    if plan == "rewrite":
        shutil.copyfile(stage / "gtk.css", stage / "gtk-light.css")
        overlay = stage / ".gtk-dark-overlay.css"
        shutil.copyfile(stage / "gtk-dark.css", overlay)
        _rewrite_import(overlay, "gtk.css", "gtk-light.css")
        os.replace(overlay, stage / "gtk.css")
        return "dark", False
    return "light", True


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
          source_fp: str | None = None, dark: bool = False) -> None:
    """Put a theme's GTK 4 styles in ~/.config/gtk-4.0.

    ``source_path``/``source_fp`` record where the styles came from so
    :func:`stale` can compare against the original source, not the copy.
    With ``dark``, the theme's gtk-dark.css becomes gtk.css (the variant is
    a selection, not a source change, so ``source_fp`` is unaffected).
    The compatibility layer is appended to whichever file became gtk.css.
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
        try:
            variant, limited = _select_variant(
                stage, dark, (src_root / "gtk-dark.css").is_file())
            fixes = compat.apply_to_file(stage / "gtk.css", stage)
        except OSError as exc:
            raise Gtk4Error(_(
                "Couldn't read the theme's GTK 4 styles: {error}").format(
                    error=exc)) from exc
        _install(theme_name, stage, source_path, source_fp, variant=variant,
                 variant_limited=limited, compat_fixes=fixes)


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


def _install(theme_name: str, stage: Path, source_path: Path, source_fp: str,
             variant: str = "light", variant_limited: bool = False,
             compat_fixes=()) -> None:
    cfg = paths.gtk4_config_dir()
    clear_cache()
    try:
        css_sha256 = hashlib.sha256((stage / "gtk.css").read_bytes()).hexdigest()
    except OSError:
        css_sha256 = ""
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
        _restore_unreplaced(cfg, backup, stage)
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
            "variant": variant, "variant_limited": bool(variant_limited),
            "compat": compat.COMPAT_VERSION, "compat_fixes": list(compat_fixes),
            "css_sha256": css_sha256,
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


def _restore_unreplaced(cfg: Path, backup: Path, stage: Path) -> None:
    """Put back the user's backed-up files that the new theme doesn't
    replace (say, a settings.ini the previous theme shipped over), so they
    keep working and are never left stranded in the backup."""
    if not backup.is_dir() or backup.is_symlink():
        return
    for item in list(backup.iterdir()):
        if os.path.lexists(stage / item.name) or os.path.lexists(cfg / item.name):
            continue
        if (not _plain_name(item.name) or item.name.startswith(".")
                or re.search(r"\.\d{8}-\d{6}$", item.name)):
            continue   # (timestamped extra copies wait for revert)
        try:
            item.rename(cfg / item.name)
        except OSError:
            pass
    try:
        backup.rmdir()
    except OSError:
        pass   # still holds files the new theme replaces


def revert() -> None:
    """Remove our styles and put the user's own files back."""
    cfg = paths.gtk4_config_dir()
    clear_cache()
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
