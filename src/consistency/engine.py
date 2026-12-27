# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""One theme on every app.

Different kinds of app pick up a theme from different places, and setting
only one of them is what leaves, say, macOS traffic lights on Slack and
round grey buttons on Files:

* GTK 3 apps follow the gtk-theme setting, and so do Electron/Chromium
  apps, which draw their title bar with GTK 3.
* GTK 4 / libadwaita apps ignore it; only styles in ~/.config/gtk-4.0
  restyle them (see gtk4.py).
* Flatpak apps (Electron ones included) see neither unless Flatpak shares
  ~/.local/share/themes and ~/.config/gtk-4.0 with them (see flatpak.py),
  and they can never see themes in /usr/share/themes or ~/.themes, so
  those are copied into ~/.local/share/themes.
* libadwaita apps and portals follow the light/dark preference, but GTK 3
  and Electron apps pick a theme's dark variant from
  gtk-application-prefer-dark-theme in ~/.config/gtk-3.0/settings.ini
  (see settings_ini.py), and GTK 4 only ever loads the one gtk.css in
  ~/.config/gtk-4.0, so the matching variant is installed there.
* GNOME Shell needs the User Themes extension.

:class:`Engine` sets all of them together, and :meth:`Engine.status`
says which parts don't match right now.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import flatpak as flatpak_mod
from . import gtk4, paths, qt, settings_ini, snap, themes
from .i18n import _
from .settings import Settings, SettingsError
from .shell import ShellExtensions


class ApplyError(Exception):
    pass


_DARK = re.compile(r"(?:^|[-_. ])dark(?:$|[-_. ])", re.IGNORECASE)
_LIGHT = re.compile(r"(?:^|[-_. ])light(?:$|[-_. ])", re.IGNORECASE)


def scheme_for(name: str) -> str | None:
    """The color-scheme matching a theme's variant ("prefer-dark" for
    "…-Dark", "default" for "…-Light"), or None if the name doesn't say."""
    if _DARK.search(name):
        return "prefer-dark"
    if _LIGHT.search(name):
        return "default"
    return None


def _is_default(name: str) -> bool:
    return name in ("", themes.DEFAULT_STYLE)


def _plain_name(name) -> bool:
    if not isinstance(name, str) or not name or name in (".", ".."):
        return False
    if name != Path(name).name or "\x00" in name:
        return False
    try:
        os.fsencode(name)   # rejects lone surrogates
    except (UnicodeEncodeError, ValueError):
        return False
    return True


def _safe_record_path(value) -> bool:
    if not isinstance(value, str) or not value or "\x00" in value:
        return False
    try:
        os.fsencode(value)   # rejects lone surrogates
    except (UnicodeEncodeError, ValueError):
        return False
    return True


@dataclass(frozen=True)
class Check:
    key: str
    title: str
    state: str        # "ok", "problem" or "info"
    detail: str


@dataclass(frozen=True)
class Current:
    style: str
    icons: str
    cursor: str
    scheme: str
    shell: str
    shell_status: str
    gtk4: str               # theme whose GTK 4 styles we put in place
    flatpak_available: bool
    flatpak_shared: bool
    # What GTK 3 / GTK 4 read from their settings.ini, and which variant of
    # the GTK 4 styles is installed (see gtk4.applied_variant()).
    gtk3_prefer_dark: bool = False
    gtk4_prefer_dark: bool = False
    gtk4_variant: str = "light"
    gtk4_variant_limited: bool = False

    @property
    def dark(self) -> bool:
        return self.scheme == "prefer-dark"


class Engine:
    def __init__(self, settings: Settings | None = None, shell=None, flatpak=None,
                 discover=None) -> None:
        self.settings = settings or Settings()
        self.shell = shell or ShellExtensions()
        self.flatpak = flatpak or flatpak_mod
        self._discover = discover or themes.discover
        self._css_cache: dict[tuple[str, bool], dict[str, str]] = {}
        self._copy_identity_cache: dict[tuple[str, str], bool] = {}
        self._copy_state_cache: dict[str, str] = {}
        # Parsed CSS keyed by (path, mtime_ns, size, ...): status runs often.
        self._css_file_cache: dict[tuple, dict[str, str]] = {}
        # settings.ini errors from the last write, reported while still wrong.
        self._settings_ini_errors: dict[str, str] = {}
        self.installed = self._discover()

    # --- reading ---------------------------------------------------------

    def refresh(self) -> themes.Installed:
        self._css_cache = {}
        self._copy_identity_cache = {}
        self._copy_state_cache = {}
        self._css_file_cache = {}
        gtk4.clear_cache()
        self.installed = self._discover()
        return self.installed

    def current(self) -> Current:
        status = self.shell.user_theme_status()
        available = self.flatpak.available()
        return Current(
            style=self.settings.get("style") or themes.DEFAULT_STYLE,
            icons=self.settings.get("icons") or themes.DEFAULT_ICONS,
            cursor=self.settings.get("cursor") or themes.DEFAULT_CURSOR,
            scheme=self.settings.get("scheme") or "default",
            shell=self.settings.get("shell") if status != "missing" else "",
            shell_status=status,
            gtk4=gtk4.applied(),
            flatpak_available=available,
            flatpak_shared=available and self.flatpak.shared(),
            gtk3_prefer_dark=settings_ini.prefer_dark("gtk3"),
            gtk4_prefer_dark=settings_ini.prefer_dark("gtk4"),
            gtk4_variant=gtk4.applied_variant(),
            gtk4_variant_limited=gtk4.variant_limited(),
        )

    def _colors_for(self, theme: themes.Theme, dark: bool) -> dict[str, str]:
        key = (str(theme.path), dark)
        if key not in self._css_cache:
            self._css_cache[key] = themes.css_colors(theme.path, dark)
        return self._css_cache[key]

    def _scheme_for(self, theme: themes.Theme) -> str | None:
        """CSS-first dark/light detection, with the name as fallback."""
        light = themes.scheme_from_colors(self._colors_for(theme, False))
        dark = themes.scheme_from_colors(self._colors_for(theme, True))
        name_scheme = scheme_for(theme.name)
        if name_scheme == "prefer-dark":
            return dark or light or name_scheme
        if name_scheme == "default":
            return light or dark or name_scheme
        if light and dark and light != dark:
            return None   # dual-variant: leave the user's choice alone
        return light or dark or name_scheme

    # --- which light/dark variant each toolkit really shows ---------------

    def _file_colors(self, path: Path, dark: bool, media: bool,
                     root: Path) -> dict[str, str]:
        try:
            info = path.stat()
        except OSError:
            return {}
        key = (str(path), info.st_mtime_ns, info.st_size, dark, media, str(root))
        if key not in self._css_file_cache:
            self._css_file_cache[key] = themes.css_file_colors(path, dark, media, root)
        return self._css_file_cache[key]

    def _variant_colors(self, directory: Path, dark: bool,
                        media: bool) -> dict[str, str]:
        chosen = directory / "gtk-dark.css"
        if not (dark and chosen.is_file()):
            chosen = directory / "gtk.css"
        return self._file_colors(chosen, dark, media, directory.parent)

    def _variant_pair(self, directory: Path, name: str,
                      media: bool) -> tuple[str, str, bool]:
        """(light scheme, dark scheme, has a dark variant) of a toolkit
        folder.  ``media=False`` reads it like GTK 3, which ignores
        prefers-color-scheme media queries and only swaps in gtk-dark.css."""
        base = themes.scheme_from_colors(self._variant_colors(directory, False, media))
        dark = themes.scheme_from_colors(self._variant_colors(directory, True, media))
        named = scheme_for(name)
        dark_file = (directory / "gtk-dark.css").is_file()
        if base is None:
            base = named or "default"
        if dark is None:
            dark = named or ("prefer-dark" if dark_file else base)
        return base, dark, dark_file or (media and dark != base)

    def _installed_gtk4_scheme(self, cur: Current, base: str, dark: str) -> str:
        """The scheme GTK 4 apps get from the installed gtk.css."""
        cfg = paths.gtk4_config_dir()
        found = themes.scheme_from_colors(
            self._file_colors(cfg / "gtk.css", cur.dark, True, cfg))
        if found:
            return found
        return dark if cur.gtk4_variant == "dark" else base

    def _split_state(self, cur: Current, theme: themes.Theme | None) -> dict:
        """Whether GTK 3 / GTK 4 show a different variant than the desktop.

        ``*_problem`` can be repaired (settings.ini, or reinstalling the
        other GTK 4 variant); ``*_limited`` means the theme has no such
        variant for that toolkit, which is advice, never a Fix All loop.
        """
        want = "prefer-dark" if cur.dark else "default"
        default = _is_default(cur.style) or theme is None
        if default:
            g3_base, g3_dark, g3_has = "default", "prefer-dark", True
        else:
            g3_base, g3_dark, g3_has = self._variant_pair(
                theme.path / "gtk-3.0", theme.name, media=False)
        g3_selected = g3_dark if (cur.gtk3_prefer_dark and g3_has) else g3_base
        g3_can = want == g3_base or (g3_has and want == g3_dark)
        result = {"g3_problem": g3_can and g3_selected != want,
                  "g3_limited": not g3_can and g3_selected != want,
                  "g4_problem": False, "g4_limited": False,
                  "g4_unsaved": False}
        if default or not theme.has_gtk4 or cur.gtk4 != cur.style:
            return result   # GTK 4 follows color-scheme, or is reported as gtk4
        g4_base, g4_dark, g4_has = self._variant_pair(
            theme.path / "gtk-4.0", theme.name, media=True)
        installed = self._installed_gtk4_scheme(cur, g4_base, g4_dark)
        g4_can = want == g4_base or (g4_has and want == g4_dark)
        if cur.gtk4_variant_limited and want == "prefer-dark" and want != g4_base:
            g4_can = False   # the dark file can't be installed safely
        result["g4_problem"] = g4_can and installed != want
        result["g4_limited"] = not g4_can and installed != want
        if result["g4_problem"] and gtk4.css_modified() and not gtk4.backup_possible():
            # Repairing means replacing a gtk.css the user changed, and it
            # can't be saved first: Fix All won't do it, so it's advice.
            result["g4_problem"] = False
            result["g4_unsaved"] = True
        return result

    def _gtk3_dual_variant(self, theme: themes.Theme) -> bool:
        """A theme whose GTK 3 dark look comes only from gtk-dark.css."""
        directory = theme.path / "gtk-3.0"
        if not (directory / "gtk-dark.css").is_file():
            return False
        base, dark, _has = self._variant_pair(directory, theme.name, media=False)
        return base != dark

    def watch_paths(self, cur: Current) -> list[Path]:
        """Files/directories whose changes should trigger a reload.

        Missing ~/.themes/~/.icons are not watched directly (that would
        mean monitoring all of $HOME); the window's 60 s re-evaluation
        covers their creation.  Flatpak discovery uses the same roots as
        paths.system_share_dirs().
        """
        found: list[Path] = []
        try:
            home = Path.home().resolve()
        except (OSError, RuntimeError):
            home = Path.home()

        def add(path) -> None:
            try:
                path = Path(path).resolve()
            except (OSError, RuntimeError, ValueError):
                return
            # Never watch $HOME itself or an ancestor of it.
            if path == home or path in home.parents:
                return
            if path not in found:
                found.append(path)

        for directory in (paths.themes_dir(), paths.icons_dir(),
                          paths.legacy_themes_dir(), paths.legacy_icons_dir(),
                          paths.gtk4_config_dir(), paths.gtk3_config_dir(),
                          paths.config_home() / "dconf",
                          paths.flatpak_overrides_dir()):
            if directory.is_dir():
                add(directory)
        for share in paths.system_share_dirs():
            for directory in (share / "themes", share / "icons"):
                if directory.is_dir():
                    add(directory)
        theme = self.installed.style(cur.style)
        if theme is not None and theme.path.is_dir():
            add(theme.path)
            for sub in ("gtk-3.0", "gtk-4.0", "gnome-shell"):
                directory = theme.path / sub
                if directory.is_dir():
                    add(directory)
        for finder, name in ((self.installed.icon_theme, cur.icons),
                             (self.installed.cursor, cur.cursor)):
            icon = finder(name)
            if icon is not None and icon.path.is_dir():
                add(icon.path)
        for record in self._read_copies()["copies"].values():
            source = self._record_source(record)
            if source.is_dir():
                add(source)
                for sub in ("gtk-3.0", "gtk-4.0", "gnome-shell"):
                    directory = source / sub
                    if directory.is_dir():
                        add(directory)
        # Missing-path coverage: watch the nearest existing ancestor so
        # creating the directory is noticed.  Never watch all of $HOME.
        bases = set()
        for base in (paths.data_home(), paths.config_home()):
            try:
                bases.add(base.resolve())
            except (OSError, RuntimeError, ValueError):
                continue
        for directory in (paths.themes_dir(), paths.icons_dir(),
                          paths.gtk4_config_dir(), paths.gtk3_config_dir(),
                          paths.config_home() / "dconf",
                          paths.flatpak_overrides_dir()):
            if directory.exists():
                continue
            parent = directory.parent
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            if not parent.exists():
                continue
            try:
                resolved = parent.resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if resolved == home or resolved in home.parents:
                continue   # never watch $HOME or an ancestor of it
            if home in resolved.parents or resolved in bases:
                add(resolved)
        return found

    def preview_palette(self, cur: Current) -> list[tuple[str, str]]:
        """Colors for the preview swatches, computed off the UI thread."""
        if _is_default(cur.style):
            return themes.default_palette(cur.dark)
        theme = self.installed.style(cur.style)
        if theme is None:
            return []
        name_scheme = scheme_for(theme.name)
        if name_scheme == "prefer-dark":
            dark = True
        elif name_scheme == "default":
            dark = False
        else:
            dark = cur.dark
        return themes.palette(theme.path, dark, self._colors_for(theme, dark))

    def snapshot(self) -> dict:
        """Everything :meth:`restore` needs to undo a change."""
        snap = self.settings.snapshot()
        snap["gtk4"] = gtk4.applied()
        snap["gtk4_variant"] = gtk4.applied_variant()
        snap["settings_ini"] = settings_ini.snapshot()
        snap["flatpak_available"] = self.flatpak.available()
        snap["flatpak_shared"] = snap["flatpak_available"] and self.flatpak.shared()
        return snap

    # --- making themes visible to Flatpak apps ---------------------------

    def _read_copies(self) -> dict:
        """Validated copy records; malformed entries are dropped."""
        path = paths.state_home() / "copies.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        names = {}
        for kind in ("themes", "icons"):
            raw = data.get(kind, [])
            names[kind] = sorted({n for n in raw if _plain_name(n)}) \
                if isinstance(raw, list) else []
        records = {}
        raw_records = data.get("copies", {})
        if isinstance(raw_records, dict):
            for key, record in raw_records.items():
                try:
                    valid = self._valid_copy_record(key, record)
                except (OSError, RuntimeError, ValueError):
                    continue   # one malformed record must not break the file
                if valid is not None:
                    records[key] = valid
        return {"themes": names["themes"], "icons": names["icons"],
                "copies": records}

    def _valid_copy_record(self, key, record) -> dict | None:
        if not isinstance(key, str) or not isinstance(record, dict):
            return None
        kind, sep, name = key.partition("/")
        if not sep or kind not in ("themes", "icons") or not _plain_name(name):
            return None
        source = record.get("source")
        if not _safe_record_path(source) or not os.path.isabs(source):
            return None
        if not paths.is_copy_source(source, kind):
            return None
        clean = {"source": source}
        for field in ("source_fp", "gtk4_source_fp", "copy_fp", "copy_hash"):
            value = record.get(field)
            if value is None:
                continue
            if not isinstance(value, str):
                return None
            clean[field] = value
        return clean

    def _copy_record(self, kind: str, name: str) -> dict | None:
        return self._read_copies()["copies"].get(f"{kind}/{name}")

    def _forget_copy_record(self, kind: str, name: str) -> None:
        """Drop a record (never files) when the user replaced the copy."""
        data = self._read_copies()
        key = f"{kind}/{name}"
        changed = False
        if key in data["copies"]:
            del data["copies"][key]
            changed = True
        if name in data.get(kind, []):
            data[kind].remove(name)
            changed = True
        if changed:
            self._write_copies(data)
        self._copy_identity_cache.pop((kind, name), None)
        self._copy_state_cache.pop(key, None)

    def _pending_path(self) -> Path:
        return paths.state_home() / "gtk4-pending.json"

    def _gtk4_pending(self) -> str:
        """Theme whose GTK 4 apply was interrupted ("" if none)."""
        try:
            data = json.loads(self._pending_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        if isinstance(data, dict) and isinstance(data.get("theme"), str):
            return data["theme"]
        return ""

    def _mark_gtk4_pending(self, theme_name: str) -> None:
        """Record that GTK 4 still needs applying, before we try."""
        path = self._pending_path()
        tmp = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".gtk4-pending-", dir=path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"theme": theme_name}, handle)
            os.replace(tmp, path)
        except OSError:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _clear_gtk4_pending(self) -> None:
        try:
            self._pending_path().unlink(missing_ok=True)
        except OSError:
            pass

    def _copy_identity_matches(self, kind: str, name: str, record: dict,
                               dest: Path) -> bool:
        """Whether ``dest`` is exactly the copy we recorded (content hash)."""
        key = (kind, name)
        if key in self._copy_identity_cache:
            return self._copy_identity_cache[key]
        copy_hash = record.get("copy_hash")
        if not isinstance(copy_hash, str) or not copy_hash:
            matches = False
        elif dest.is_symlink() or not dest.is_dir():
            matches = False
        else:
            actual = themes.tree_hash(dest)
            matches = actual is not None and actual == copy_hash
        self._copy_identity_cache[key] = matches
        return matches

    _COPY_PROBLEMS = {
        "stale": _("The copy Flatpak apps see is out of date — use Repair Copies"),
        "modified": _("The copy was changed — move it aside, then use Repair Copies"),
        "missing": _("The copy is missing — use Fix All"),
        "blocked": _("A file is in the way of the copy — move it aside"),
    }

    def _copy_state(self, kind: str, name: str) -> str:
        """Advisory copy state, in the order required by the plan."""
        key = f"{kind}/{name}"
        if key in self._copy_state_cache:
            return self._copy_state_cache[key]
        record = self._read_copies()["copies"].get(key)
        if record is None or not all(record.get(field)
                                     for field in ("source_fp", "copy_fp",
                                                   "copy_hash")):
            state = "ok"   # unmanaged
        else:
            source = self._record_source(record)
            dest = self._copy_root(kind) / name
            if not os.path.lexists(dest):
                state = "missing" if source.is_dir() else "ok"
            elif dest.is_symlink() or not dest.is_dir():
                state = "blocked"
            elif not source.is_dir():
                state = "ok"   # orphaned: the copy still works
            else:
                source_fp = self._copy_fingerprint(kind, source)
                source_changed = source_fp != record.get("source_fp")
                if record.get("copy_fp") == themes.fingerprint(dest):
                    if not source_changed:
                        content = "unchanged"
                    else:
                        # m5: a metadata-preserving edit still has the same
                        # fingerprint; verify content before calling it stale.
                        content = ("unchanged" if self._copy_unchanged(
                            kind, name, record, dest) else "modified")
                elif self._copy_unchanged(kind, name, record, dest):
                    content = "unchanged"   # metadata-only change
                else:
                    content = "modified"
                if content == "modified":
                    state = "modified"
                elif source_changed:
                    state = "stale"
                else:
                    state = "ok"
        self._copy_state_cache[key] = state
        return state

    def _copy_state_problem(self, kind: str, name: str) -> str | None:
        return self._COPY_PROBLEMS.get(self._copy_state(kind, name))

    def _write_copies(self, data: dict) -> None:
        path = paths.state_home() / "copies.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".copies-", suffix=".json",
                                       dir=path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(data, handle, indent=1)
                os.replace(tmp, path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        except OSError:
            pass   # only a record; the copy itself worked

    def _copy_fingerprint(self, kind: str, root) -> str:
        """Kind-aware metadata fingerprint (icons avoid walking the tree)."""
        root = Path(root)
        if kind == "themes":
            return themes.fingerprint(root)
        return (themes.fingerprint(root / "index.theme")
                + themes.fingerprint(root / "cursors"))

    def _record_copy(self, kind: str, name: str, source, copy_fp: str,
                     copy_hash: str | None, source_fp: str | None = None,
                     gtk4_source_fp: str | None = None) -> None:
        """Record a copy this invocation just published.

        ``copy_fp``/``copy_hash`` are computed on the private temp dir
        before publication, so a later edit can never be blessed as ours.
        ``source_fp``/``gtk4_source_fp`` are sampled from the resolved
        source before copying (and re-checked afterwards).
        """
        if copy_hash is None:
            return   # unmanaged: never deleted or replaced
        data = self._read_copies()
        names = set(data.get(kind, []))
        names.add(name)
        data[kind] = sorted(names)
        try:
            resolved_source = Path(source).resolve()
        except (OSError, RuntimeError, ValueError):
            resolved_source = Path(source)
        if source_fp is None:
            source_fp = self._copy_fingerprint(kind, resolved_source)
        record = {
            "source": str(source),
            "source_fp": source_fp,
            "copy_fp": copy_fp,
            "copy_hash": copy_hash,
        }
        if kind == "themes":
            if gtk4_source_fp is None:
                gtk4_source_fp = themes.fingerprint(
                    resolved_source / "gtk-4.0")
            record["gtk4_source_fp"] = gtk4_source_fp
        data["copies"][f"{kind}/{name}"] = record
        self._write_copies(data)
        self._copy_identity_cache.pop((kind, name), None)
        self._copy_state_cache.pop(f"{kind}/{name}", None)

    @staticmethod
    def _temp_dir(root: Path, name: str = "") -> Path:
        # A short fixed prefix: theme names can be close to NAME_MAX.
        return Path(tempfile.mkdtemp(prefix=".consistency-tmp-", dir=root))

    @staticmethod
    def _temp_path(root: Path, name: str, tag: str) -> Path:
        fd, path = tempfile.mkstemp(prefix=f".consistency-{tag}-", dir=root)
        os.close(fd)
        os.unlink(path)
        return Path(path)

    def _copy_into(self, theme: themes.Theme, root: Path,
                   kind: str) -> tuple[themes.Theme, bool]:
        """Copy a theme where Flatpak apps can see it, if it isn't there.

        Never removes or adopts an existing path.  Returns ``(theme,
        created)``; ``created`` is true only when this invocation
        published and recorded a new copy.
        """
        dest = root / theme.name
        if os.path.lexists(dest):
            return theme, False
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ApplyError(_(
                "Couldn't copy “{name}” where Flatpak apps can see it: "
                "{error}").format(name=theme.name, error=exc)) from exc
        source = Path(theme.path)
        tmp = None
        try:
            # Sample the source before copying and re-check it after, so
            # source_fp describes exactly the bytes we publish.  A symlinked
            # theme root is resolved for both fingerprinting and copying.
            for _attempt in range(2):
                try:
                    resolved = source.resolve()
                except (OSError, RuntimeError, ValueError) as exc:
                    raise ApplyError(_(
                        "Couldn't read “{name}”: {error}").format(
                            name=theme.name, error=exc)) from exc
                source_fp = self._copy_fingerprint(kind, resolved)
                gtk4_source_fp = (themes.fingerprint(resolved / "gtk-4.0")
                                  if kind == "themes" else None)
                try:
                    tmp = self._temp_dir(root, theme.name)
                except OSError as exc:
                    raise ApplyError(_(
                        "Couldn't copy “{name}” where Flatpak apps can see it: "
                        "{error}").format(name=theme.name, error=exc)) from exc
                try:
                    shutil.copytree(resolved, tmp, symlinks=True, dirs_exist_ok=True)
                except Exception as exc:  # noqa: BLE001 (reported as ApplyError)
                    raise ApplyError(_(
                        "Couldn't copy “{name}” where Flatpak apps can see it: "
                        "{error}").format(name=theme.name, error=exc)) from exc
                try:
                    current_fp = self._copy_fingerprint(kind, source.resolve())
                except (OSError, RuntimeError, ValueError):
                    current_fp = None
                if current_fp == source_fp:
                    break
                shutil.rmtree(tmp, ignore_errors=True)
                tmp = None
            else:
                raise ApplyError(_(
                    "“{name}” changed while it was being copied; try again."
                ).format(name=theme.name))
            copy_fp = themes.fingerprint(tmp)
            copy_hash = themes.tree_hash(tmp)
            if copy_hash is None:
                raise ApplyError(_(
                    "Couldn't read the copy of “{name}”.").format(name=theme.name))
            if kind == "themes" and (resolved / "gtk-4.0" / "gtk.css").is_file():
                # Survive a crash between publishing the copy and applying it.
                self._mark_gtk4_pending(theme.name)
            try:
                os.replace(tmp, dest)
            except OSError as exc:
                if os.path.lexists(dest):
                    return theme, False   # a race; leave the other path alone
                raise ApplyError(_(
                    "Couldn't copy “{name}” where Flatpak apps can see it: "
                    "{error}").format(name=theme.name, error=exc)) from exc
            self._record_copy(kind, theme.name, theme.path, copy_fp, copy_hash,
                              source_fp=source_fp, gtk4_source_fp=gtk4_source_fp)
            return themes.Theme(theme.name, dest, "user", theme.kinds), True
        finally:
            if tmp is not None and os.path.lexists(tmp):
                shutil.rmtree(tmp, ignore_errors=True)

    def _visible_style_with_status(self, theme: themes.Theme) -> tuple[themes.Theme, bool]:
        """Make a style visible; also report whether we created its copy."""
        if theme.location == "user" or not self.flatpak.available():
            return theme, False
        return self._copy_into(theme, paths.themes_dir(), "themes")

    def _visible_style(self, theme: themes.Theme) -> themes.Theme:
        """Flatpak apps only see GTK themes in ~/.local/share/themes."""
        return self._visible_style_with_status(theme)[0]

    def _visible_icons(self, theme: themes.Theme) -> themes.Theme:
        """Flatpak apps see ~/.local/share/icons and /usr/share/icons,
        not the older ~/.icons."""
        if theme.location != "legacy" or not self.flatpak.available():
            return theme
        return self._copy_into(theme, paths.icons_dir(), "icons")[0]

    # --- explicit copy maintenance ---------------------------------------

    def has_copy_records(self) -> bool:
        return bool(self._read_copies()["copies"])

    def _copy_unchanged(self, kind: str, name: str, record: dict, dest: Path) -> bool:
        copy_hash = record.get("copy_hash")
        if not isinstance(copy_hash, str) or not copy_hash:
            return False
        actual = themes.tree_hash(dest)
        return actual is not None and actual == copy_hash

    def _copy_root(self, kind: str) -> Path:
        return paths.themes_dir() if kind == "themes" else paths.icons_dir()

    def _record_source(self, record: dict) -> Path:
        return paths.resolve_host_path(record["source"])

    def _remove_verified_copy(self, kind: str, name: str, record: dict,
                              dest: Path) -> bool:
        """Remove ``dest`` only if its content is exactly what we recorded."""
        if dest != self._copy_root(kind) / name:
            return False
        if not isinstance(record.get("copy_hash"), str) or not record["copy_hash"]:
            return False   # unmanaged
        if dest.is_symlink() or not dest.is_dir():
            return False
        if not self._record_source(record).is_dir():
            return False
        if self._valid_copy_record(f"{kind}/{name}", record) is None:
            return False
        try:
            backup = self._temp_path(self._copy_root(kind), name, "remove")
        except OSError:
            return False
        try:
            os.replace(dest, backup)
        except OSError:
            return False
        if themes.tree_hash(backup) == record.get("copy_hash"):
            shutil.rmtree(backup, ignore_errors=True)
            return True
        try:
            os.replace(backup, dest)
        except OSError as exc:
            raise ApplyError(_(
                "The copy changed while it was being removed; the original was "
                "left at {backup}").format(backup=backup)) from exc
        return False

    def _replace_verified_copy(self, kind: str, name: str, record: dict,
                               source: Path, dest: Path) -> bool:
        """Replace ``dest`` with ``source`` only if its old content matches."""
        root = self._copy_root(kind)
        if dest != root / name or dest.is_symlink() or not dest.is_dir():
            raise ApplyError(_(
                "The copy of “{name}” isn't a normal folder; it was left alone."
            ).format(name=name))
        if not isinstance(record.get("copy_hash"), str) or not record["copy_hash"]:
            raise ApplyError(_(
                "The copy of “{name}” has no content record; it was left alone."
            ).format(name=name))
        source = Path(source)
        tmp = None
        try:
            for _attempt in range(2):
                try:
                    resolved = source.resolve()
                except (OSError, RuntimeError, ValueError) as exc:
                    raise ApplyError(_(
                        "Couldn't read “{name}”: {error}").format(
                            name=name, error=exc)) from exc
                source_fp = self._copy_fingerprint(kind, resolved)
                gtk4_source_fp = (themes.fingerprint(resolved / "gtk-4.0")
                                  if kind == "themes" else None)
                try:
                    tmp = self._temp_dir(root, name)
                except OSError as exc:
                    raise ApplyError(_(
                        "Couldn't copy “{name}”: {error}").format(
                            name=name, error=exc)) from exc
                try:
                    shutil.copytree(resolved, tmp, symlinks=True, dirs_exist_ok=True)
                except Exception as exc:  # noqa: BLE001 (reported as ApplyError)
                    raise ApplyError(_(
                        "Couldn't copy “{name}”: {error}").format(
                            name=name, error=exc)) from exc
                try:
                    current_fp = self._copy_fingerprint(kind, source.resolve())
                except (OSError, RuntimeError, ValueError):
                    current_fp = None
                if current_fp == source_fp:
                    break
                shutil.rmtree(tmp, ignore_errors=True)
                tmp = None
            else:
                raise ApplyError(_(
                    "“{name}” changed while it was being copied; try again."
                ).format(name=name))
            copy_fp = themes.fingerprint(tmp)
            copy_hash = themes.tree_hash(tmp)
            if copy_hash is None:
                raise ApplyError(_(
                    "Couldn't read the new copy of “{name}”.").format(name=name))
            try:
                backup = self._temp_path(root, name, "repair")
            except OSError as exc:
                raise ApplyError(_(
                    "Couldn't prepare to repair “{name}”: {error}").format(
                        name=name, error=exc)) from exc
            if kind == "themes" and (resolved / "gtk-4.0" / "gtk.css").is_file():
                self._mark_gtk4_pending(name)
            try:
                os.replace(dest, backup)
            except OSError as exc:
                raise ApplyError(_(
                    "Couldn't set the old copy of “{name}” aside: {error}"
                ).format(name=name, error=exc)) from exc
            try:
                os.replace(tmp, dest)
            except OSError as exc:
                try:
                    os.replace(backup, dest)
                except OSError:
                    raise ApplyError(_(
                        "Couldn't put the new copy in place; the old copy is at "
                        "{backup}").format(backup=backup)) from exc
                raise ApplyError(_(
                    "Couldn't put the new copy in place: {error}").format(
                        error=exc)) from exc
            if themes.tree_hash(backup) == record.get("copy_hash"):
                shutil.rmtree(backup, ignore_errors=True)
                self._record_copy(kind, name, source, copy_fp, copy_hash,
                                  source_fp=source_fp,
                                  gtk4_source_fp=gtk4_source_fp)
                return True
            # The old copy changed while it was being repaired.  Remove only
            # the copy we just published, and only if it is still ours.
            if themes.tree_hash(dest) == copy_hash:
                shutil.rmtree(dest, ignore_errors=True)
                try:
                    os.replace(backup, dest)
                except OSError as exc:
                    raise ApplyError(_(
                        "The copy changed while it was being repaired; the old "
                        "copy is at {backup}").format(backup=backup)) from exc
            else:
                raise ApplyError(_(
                    "The copy changed while it was being repaired; the old copy "
                    "is at {backup}").format(backup=backup))
            raise ApplyError(_(
                "The copy changed while it was being repaired; it was left alone."))
        finally:
            if tmp is not None and os.path.lexists(tmp):
                shutil.rmtree(tmp, ignore_errors=True)

    def _in_use_copies(self) -> set[str]:
        cur = self.current()
        # Include default names too: a legacy ~/.icons/Adwaita is a real
        # theme that was copied, even though its name is the default.
        return {f"themes/{cur.style}", f"icons/{cur.icons}", f"icons/{cur.cursor}"}

    def cleanup_copies(self) -> tuple[int, int]:
        """Remove unused copies whose content is exactly what we recorded."""
        self._copy_identity_cache = {}
        self._copy_state_cache = {}
        data = self._read_copies()
        records = data["copies"]
        in_use = self._in_use_copies()
        removed = 0
        skipped = 0
        for key in sorted(list(records)):
            kind, _, name = key.partition("/")
            record = records[key]
            if key in in_use:
                continue
            if not isinstance(record.get("copy_hash"), str) or not record["copy_hash"]:
                continue   # unmanaged
            if self._in_use_copies() != in_use:
                break      # settings changed: never remove a newly used copy
            dest = self._copy_root(kind) / name
            if not os.path.lexists(dest):
                del records[key]
                if name in data.get(kind, []):
                    data[kind].remove(name)
                continue
            if dest.is_symlink() or not dest.is_dir():
                skipped += 1
                continue
            if not self._record_source(record).is_dir():
                skipped += 1   # orphaned: leave it for the user
                continue
            if self._remove_verified_copy(kind, name, record, dest):
                del records[key]
                if name in data.get(kind, []):
                    data[kind].remove(name)
                removed += 1
            else:
                skipped += 1
        self._write_copies(data)
        self.refresh()
        return removed, skipped

    def repair_copies(self) -> tuple[int, int]:
        """Refresh copies from their original sources when it is safe."""
        self._copy_identity_cache = {}
        self._copy_state_cache = {}
        data = self._read_copies()
        repaired = 0
        skipped = 0
        repaired_keys = set()
        for key in sorted(list(data["copies"])):
            kind, _, name = key.partition("/")
            record = data["copies"][key]
            if not isinstance(record.get("copy_hash"), str) or not record["copy_hash"]:
                continue   # unmanaged
            source = self._record_source(record)
            if not source.is_dir():
                skipped += 1
                continue
            dest = self._copy_root(kind) / name
            if not os.path.lexists(dest):
                theme = themes.Theme(name, source, "system", frozenset())
                try:
                    _theme, created = self._copy_into(theme, self._copy_root(kind), kind)
                except ApplyError:
                    skipped += 1
                    continue
                if created:
                    repaired += 1
                    repaired_keys.add(key)
                continue
            if dest.is_symlink() or not dest.is_dir():
                skipped += 1
                continue
            if not self._copy_unchanged(kind, name, record, dest):
                skipped += 1   # modified: leave it alone
                continue
            source_fp = self._copy_fingerprint(kind, source)
            if record.get("source_fp") != source_fp:
                self._replace_verified_copy(kind, name, record, source, dest)
                repaired += 1
                repaired_keys.add(key)
                continue
            current_fp = themes.fingerprint(dest)
            if record.get("copy_fp") != current_fp:
                latest = self._read_copies()
                if key in latest["copies"]:
                    latest["copies"][key]["copy_fp"] = current_fp
                    self._write_copies(latest)
        self.refresh()
        # Re-read current() after the refresh (m4): settings may have changed
        # while repairing.  Force GTK 4 re-application when the current
        # style's copy was replaced or recreated (B1).
        cur = self.current()
        if f"themes/{cur.style}" in repaired_keys or self._gtk4_pending():
            # The default style must never apply a non-default theme that
            # happens to be named Adwaita.
            theme = None if _is_default(cur.style) else self.installed.style(cur.style)
            # A theme that ships settings.ini can replace ours: record the
            # original first and put the key back afterwards.
            self._prepare_dark_setting()
            self._apply_gtk4(theme, dark=cur.dark, force_apply=True)
            self._sync_dark_setting(cur.dark)
            self.refresh()
        return repaired, skipped

    def set_flatpak_shared(self, on: bool) -> None:
        """Toggle Flatpak sharing; copies are never removed here."""
        if not self.flatpak.available():
            raise ApplyError(_("Flatpak isn't in use."))
        try:
            self.flatpak.set_shared(bool(on))
        except Exception as exc:  # noqa: BLE001
            raise ApplyError(str(exc)) from exc
        if on:
            cur = self.current()
            if not _is_default(cur.style):
                theme = self.installed.style(cur.style)
                if theme is not None:
                    self._visible_style(theme)
            for name, finder in ((cur.icons, self.installed.icon_theme),
                                 (cur.cursor, self.installed.cursor)):
                theme = finder(name)
                if theme is not None:
                    self._visible_icons(theme)
        self.refresh()

    # --- applying --------------------------------------------------------

    def repair_access(self) -> bool:
        """Make sure the Flatpak override doesn't lock Consistency out of
        the folders it writes.  True means: restart Consistency."""
        if not self.flatpak.available():
            return False
        try:
            return self.flatpak.repair_self()
        except Exception as exc:  # noqa: BLE001
            raise ApplyError(str(exc)) from exc

    def _share_with_flatpak(self) -> None:
        if self.flatpak.available() and not self.flatpak.shared():
            try:
                self.flatpak.set_shared(True)
            except Exception as exc:  # noqa: BLE001
                raise ApplyError(str(exc)) from exc

    def _gtk4_source_problem(self, theme: themes.Theme | None) -> bool:
        """Read-only check: would applying ``theme`` use a different source?

        Used by status so a name-only/legacy/system source change is visible
        without waiting for the user to run Fix All.  Managed copies are
        judged against their recorded source, so ordinary source updates stay
        on the stale-copy path rather than becoming GTK 4 problems.
        """
        if theme is None or not theme.has_gtk4:
            return False
        source_path = theme.path
        source_fp = None
        if theme.location == "user":
            record = self._copy_record("themes", theme.name)
            if record and record.get("copy_hash"):
                if not self._copy_identity_matches("themes", theme.name,
                                                   record, theme.path):
                    return False   # the identity problem is reported instead
                if record.get("source_fp") and record.get("gtk4_source_fp"):
                    source_path = paths.resolve_host_path(Path(record["source"]))
                    source_fp = record["gtk4_source_fp"]
        if not Path(source_path).is_dir():
            return False   # missing source: the installed copy still works
        state_path, state_fp = gtk4.applied_source()
        if not state_path:
            return False   # old state: staleness unknown, don't invent a problem
        expected_fp = (source_fp if source_fp is not None
                       else themes.fingerprint(Path(source_path) / "gtk-4.0"))
        try:
            same_path = (paths.resolve_host_path(Path(state_path)).resolve()
                         == Path(source_path).resolve())
        except (OSError, RuntimeError, ValueError):
            same_path = False
        return not same_path or state_fp != expected_fp

    def _apply_gtk4(self, theme: themes.Theme | None, dark: bool | None = None,
                    force_apply: bool = False, forget_copy: bool = True) -> None:
        """Apply a theme's GTK 4 styles, resolving the original source.

        ``dark`` is the effective light/dark choice the caller just decided
        (never re-read from gsettings, whose errors would mean "light");
        it picks the variant installed as gtk.css.  Only direct callers that
        don't know it may omit it.

        ``force_apply`` is set when the current copy was replaced/recreated
        or its identity was forgotten (B1): an unchanged source fingerprint
        must not prevent re-applying the user's styles.  A needs-apply marker
        makes a forced apply durable across a failed or interrupted attempt.
        ``forget_copy=False`` is used by undo, which must not write
        copies.json.
        """
        if dark is None:
            dark = self.settings.get("scheme") == "prefer-dark"
        pending = self._gtk4_pending()
        if pending:
            force_apply = True
        try:
            forget_after = False
            identity_failed = False
            candidate = None
            if theme is not None and theme.location == "user":
                candidate = self._copy_record("themes", theme.name)
                if candidate and candidate.get("copy_hash"):
                    if not self._copy_identity_matches("themes", theme.name,
                                                       candidate, theme.path):
                        # The user replaced our copy.  Forget the record only
                        # after the new styles are safely in place.
                        forget_after = forget_copy
                        identity_failed = True
                        force_apply = True
            if theme is not None and theme.has_gtk4:
                source_path = theme.path
                source_fp = None
                record = None
                if theme.location == "user" and not identity_failed:
                    if candidate and candidate.get("copy_hash"):
                        record = candidate
                    elif candidate:
                        record = None   # legacy/unmanaged: a user theme
                if record and record.get("source_fp") \
                        and record.get("gtk4_source_fp"):
                    source_path = paths.resolve_host_path(Path(record["source"]))
                    source_fp = record["gtk4_source_fp"]
                elif record:
                    source_path, source_fp = theme.path, None
                # Compare the source about to be applied with the recorded
                # GTK 4 state for every location, not only user themes.
                expected_fp = (source_fp if source_fp is not None
                               else themes.fingerprint(Path(source_path) / "gtk-4.0"))
                state_path, state_fp = gtk4.applied_source()
                try:
                    same_path = bool(state_path) and (
                        paths.resolve_host_path(Path(state_path)).resolve()
                        == Path(source_path).resolve())
                except (OSError, RuntimeError, ValueError):
                    same_path = False
                if not same_path or state_fp != expected_fp:
                    force_apply = True
                current_source_fp = self._copy_fingerprint("themes", source_path)
                record_source_fp = record.get("source_fp") if record else None
                copy_is_current = record is None or record_source_fp == current_source_fp
                reapply = (force_apply or gtk4.applied() != theme.name
                           or gtk4.broken() or gtk4.incomplete()
                           or (gtk4.stale() and copy_is_current))
                if not reapply:
                    # Our own install of this theme: the other light/dark
                    # variant, or a missing/outdated compatibility layer.
                    # Both replace gtk.css, so a changed one is saved first;
                    # if that fails, leave it (status reports it as info).
                    variant_mismatch = (
                        not gtk4.variant_limited()
                        and gtk4.applied_variant()
                        != gtk4.desired_variant(theme.path, dark))
                    if variant_mismatch or gtk4.needs_compat_repair():
                        reapply = gtk4.backup_installed_css()
                elif gtk4.applied():
                    gtk4.backup_installed_css()   # best effort: keep user edits
                if reapply:
                    # A file we generated (only our key) must never be backed
                    # up as the user's, nor stand in the way of putting the
                    # user's own backed-up settings.ini back; the key is
                    # written again afterwards.  Anything else is gtk4's.
                    settings_ini.discard_generated("gtk4")
                    self._mark_gtk4_pending(theme.name)
                    gtk4.apply(theme.name, theme.path, source_path=source_path,
                               source_fp=source_fp, dark=dark)
                    self._clear_gtk4_pending()
                    if forget_after:
                        self._forget_copy_record("themes", theme.name)
            else:
                # Default style or a theme with no GTK 4 styles.  Mark first
                # so an interrupted revert is retried, then recover the
                # journal/backup before clearing the marker.
                if (gtk4.applied() or gtk4.broken() or gtk4.incomplete()
                        or pending or identity_failed):
                    self._mark_gtk4_pending(
                        theme.name if theme is not None else themes.DEFAULT_STYLE)
                    gtk4.backup_installed_css()   # best effort: keep user edits
                    # A file we generated must never block restoring the
                    # user's own settings.ini from the backup.
                    settings_ini.discard_generated("gtk4")
                    gtk4.revert()
                    self._clear_gtk4_pending()
                if forget_after:
                    self._forget_copy_record("themes", theme.name)
        except gtk4.Gtk4Error as exc:
            raise ApplyError(str(exc)) from exc

    def _prepare_dark_setting(self) -> None:
        """Record the settings.ini originals before anything changes them."""
        self._settings_ini_errors = dict(settings_ini.prepare())

    def _sync_dark_setting(self, dark: bool) -> None:
        """Make settings.ini say ``dark`` for GTK 3 and Electron apps.

        Never raises: a read-only or symlinked file must not roll back the
        GTK 4 work; status reports it while the value is still wrong.
        """
        errors = dict(self._settings_ini_errors)
        errors.update(settings_ini.apply(dark))
        self._settings_ini_errors = errors

    def _set(self, role: str, value: str) -> None:
        current = self.settings.get(role)
        if current == value or (value == "" and role != "shell"
                                and current == self._default_for(role)):
            return   # every write makes open apps reload their theme
        try:
            self.settings.set(role, value)
        except SettingsError as exc:
            raise ApplyError(_(
                "Couldn't change the setting: {error}").format(error=exc)) from exc

    @staticmethod
    def _default_for(role: str) -> str:
        return {"style": themes.DEFAULT_STYLE, "icons": themes.DEFAULT_ICONS,
                "cursor": themes.DEFAULT_CURSOR, "scheme": "default"}.get(role, "")

    def _guarded(self, work) -> dict:
        """Run ``work``; if it fails, put everything back.  Returns the
        snapshot from before, for undo."""
        self._copy_identity_cache = {}
        self._copy_state_cache = {}
        before = self.snapshot()
        try:
            work()
        except Exception as exc:
            try:
                self.restore(before)
            except Exception:  # noqa: BLE001 (report the original error)
                pass
            if isinstance(exc, ApplyError):
                raise
            raise ApplyError(str(exc)) from exc
        return before

    def apply_style(self, name: str) -> dict:
        """Use a GTK theme for every app (and its Shell part, if it has one).

        Returns what to pass to :meth:`restore` to undo it.
        """
        cur = self.current()

        def work():
            self._prepare_dark_setting()
            if _is_default(name):
                self._set("style", "")
                self._apply_gtk4(None, dark=False)
                self._set("scheme", "default")
                self._sync_dark_setting(False)
                return
            theme = self.installed.style(name)
            if theme is None:
                raise ApplyError(_("“{name}” isn't installed.").format(name=name))
            theme, created = self._visible_style_with_status(theme)
            self._set("style", theme.name)
            # The scheme first: it decides which GTK 4 variant is installed.
            scheme = self._scheme_for(theme)
            if scheme:
                self._set("scheme", scheme)
            dark = scheme == "prefer-dark" if scheme else cur.dark
            self._apply_gtk4(theme, dark=dark, force_apply=created)
            self._sync_dark_setting(dark)
            if "shell" in theme.kinds and self.shell.user_theme_status() == "active":
                self._set("shell", theme.name)
            self._share_with_flatpak()

        before = self._guarded(work)
        self.refresh()
        return before

    def apply_icons(self, name: str) -> dict:
        def work():
            if name and name != themes.DEFAULT_ICONS:
                theme = self.installed.icon_theme(name)
                if theme is None:
                    raise ApplyError(_("“{name}” isn't installed.").format(name=name))
                self._visible_icons(theme)
            self._set("icons", "" if name == themes.DEFAULT_ICONS else name)

        before = self._guarded(work)
        self.refresh()
        return before

    def apply_cursor(self, name: str) -> dict:
        def work():
            if name and name != themes.DEFAULT_CURSOR:
                theme = self.installed.cursor(name)
                if theme is None:
                    raise ApplyError(_("“{name}” isn't installed.").format(name=name))
                self._visible_icons(theme)
            self._set("cursor", "" if name == themes.DEFAULT_CURSOR else name)

        before = self._guarded(work)
        self.refresh()
        return before

    def apply_shell(self, name: str) -> dict:
        if self.shell.user_theme_status() != "active":
            raise ApplyError(_(
                "Shell themes need the User Themes extension turned on."))
        return self._guarded(lambda: self._set("shell", name))

    def set_dark(self, dark: bool) -> dict:
        """Turn Dark Style on or off for every app: color-scheme, the GTK 4
        variant in ~/.config/gtk-4.0 and settings.ini for GTK 3/Electron."""
        dark = bool(dark)
        cur = self.current()

        def work():
            self._prepare_dark_setting()
            self._set("scheme", "prefer-dark" if dark else "default")
            # Swap the installed GTK 4 variant only for our own install of
            # the selected, installed theme.  Anything else (a missing theme,
            # foreign styles, leftovers) is Fix All's job, not a side effect
            # of the switch.
            theme = None if _is_default(cur.style) else self.installed.style(cur.style)
            if theme is not None and theme.has_gtk4 and gtk4.applied() == theme.name:
                self._apply_gtk4(theme, dark=dark)
            self._sync_dark_setting(dark)

        before = self._guarded(work)
        self.refresh()
        return before

    def restore(self, snap: dict) -> None:
        """Put back a :meth:`snapshot`."""
        self._copy_identity_cache = {}
        self._copy_state_cache = {}
        # only what changed: every write makes open apps reload their theme
        for role in ("style", "icons", "cursor", "scheme"):
            if role in snap and self.settings.get(role) != snap[role]:
                self.settings.set(role, snap[role])
        if ("shell" in snap and self.shell.user_theme_status() == "active"
                and self.settings.get("shell") != snap["shell"]):
            self.settings.set("shell", snap["shell"])
        if "gtk4" in snap and (snap["gtk4"] != gtk4.applied()
                               or snap.get("gtk4_variant", "light")
                               != gtk4.applied_variant()
                               or self._gtk4_pending()):
            theme = self.installed.style(snap["gtk4"]) if snap["gtk4"] else None
            # Undo restores settings/GTK4/sharing only; it must not write
            # copies.json, even when the copy's identity changed.
            self._apply_gtk4(theme, dark=snap.get("scheme") == "prefer-dark",
                             forget_copy=False)
        if "settings_ini" in snap:
            settings_ini.restore(snap["settings_ini"])
        if snap.get("flatpak_available") and self.flatpak.available():
            want_shared = bool(snap.get("flatpak_shared"))
            if self.flatpak.shared() != want_shared:
                try:
                    self.flatpak.set_shared(want_shared)
                except Exception as exc:  # noqa: BLE001
                    raise ApplyError(str(exc)) from exc

    def fix_all(self) -> dict:
        """Make every app match the current style (and make the icon and
        cursor themes visible to Flatpak apps)."""
        cur = self.current()

        def work():
            if not _is_default(cur.style) and self.installed.style(cur.style) is None:
                raise ApplyError(_(
                    "Your GTK theme “{name}” isn't installed; pick another style."
                ).format(name=cur.style))
            for name, finder, default, message in (
                    (cur.icons, self.installed.icon_theme, themes.DEFAULT_ICONS,
                     _("Your icon theme “{name}” isn't installed; pick another one.")),
                    (cur.cursor, self.installed.cursor, themes.DEFAULT_CURSOR,
                     _("Your cursor theme “{name}” isn't installed; "
                       "pick another one."))):
                if name != default and finder(name) is None:
                    raise ApplyError(message.format(name=name))
            # apply_style's pieces, inside this one guard.  Shell is the
            # user's independent choice; Fix All never writes it.
            self._prepare_dark_setting()
            dark = cur.dark
            if _is_default(cur.style):
                self._apply_gtk4(None, dark=dark)
            else:
                theme, created = self._visible_style_with_status(
                    self.installed.style(cur.style))
                self._set("style", theme.name)
                scheme = self._scheme_for(theme)
                if scheme:
                    self._set("scheme", scheme)
                    dark = scheme == "prefer-dark"
                self._apply_gtk4(theme, dark=dark, force_apply=created)
            self._sync_dark_setting(dark)
            for finder, name in ((self.installed.icon_theme, cur.icons),
                                 (self.installed.cursor, cur.cursor)):
                theme = finder(name)
                if theme is not None:
                    self._visible_icons(theme)
            if not _is_default(cur.style):
                self._share_with_flatpak()

        before = self._guarded(work)
        self.refresh()
        return before

    # --- what matches and what doesn't -----------------------------------

    def status(self, cur: Current | None = None) -> list[Check]:
        cur = cur or self.current()
        checks: list[Check] = []
        default = _is_default(cur.style)
        theme = None if default else self.installed.style(cur.style)

        if default:
            checks.append(Check("gtk3", _("GTK 3 apps"), "ok",
                                _("Adwaita (the default)")))
        elif theme is None:
            checks.append(Check("gtk3", _("GTK 3 apps"), "problem", _(
                "“{name}” isn't installed, so they fall back to Adwaita"
            ).format(name=cur.style)))
        else:
            checks.append(Check("gtk3", _("GTK 3 apps"), "ok",
                                _("“{name}”").format(name=cur.style)))

        pending = self._gtk4_pending()
        pending_problem = bool(pending)
        identity_problem = False
        if not default and theme is not None and theme.location == "user":
            record = self._copy_record("themes", theme.name)
            if record and record.get("copy_hash"):
                identity_problem = not self._copy_identity_matches(
                    "themes", theme.name, record, theme.path)
        if pending_problem:
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("A theme change didn't finish — use Fix All")))
        elif identity_problem:
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("The theme folder was changed; its GTK 4 styles may not "
                                  "match")))
        elif self._gtk4_source_problem(theme):
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("The GTK 4 styles are from a different theme — use Fix All")))
        elif gtk4.incomplete():
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("The GTK 4 styles are incomplete — use Fix All")))
        elif gtk4.broken():
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("The styles in ~/.config/gtk-4.0 can't load (they import a "
                                  "resource bundle GTK 4 never reads from there)")))
        elif gtk4.foreign():
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("They use styles in ~/.config/gtk-4.0 that Consistency "
                                  "didn't put there, so they may not match")))
        elif default or (theme is not None and not theme.has_gtk4):
            if cur.gtk4:
                checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                    _("They still use “{name}”").format(name=cur.gtk4)))
            elif default:
                checks.append(Check("gtk4", _("GTK 4 apps"), "ok",
                                    _("Adwaita (the default)")))
            else:
                checks.append(Check("gtk4", _("GTK 4 apps"), "info", _(
                    "“{name}” has no GTK 4 styles, so they use the default look"
                ).format(name=cur.style)))
        elif theme is None:
            if cur.gtk4:
                checks.append(Check("gtk4", _("GTK 4 apps"), "problem", _(
                    "“{name}” isn't installed; GTK 4 apps still use “{gtk4}”"
                ).format(name=cur.style, gtk4=cur.gtk4)))
            else:
                checks.append(Check("gtk4", _("GTK 4 apps"), "info", _(
                    "“{name}” isn't installed, so they use the default look"
                ).format(name=cur.style)))
        elif cur.gtk4 == cur.style and gtk4.stale():
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("The GTK 4 styles are out of date")))
        elif cur.gtk4 != cur.style:
            what = (_("“{name}”").format(name=cur.gtk4) if cur.gtk4
                    else _("the default look"))
            checks.append(Check("gtk4", _("GTK 4 apps"), "problem",
                                _("They use {what}").format(what=what)))
        else:
            checks.append(self._gtk4_compat_check(cur))

        gtk3_ok = checks[0].state == "ok"
        checks.append(Check("electron", _("Electron apps"),
                            "ok" if gtk3_ok else "problem",
                            _("Slack, VS Code and others draw their title bar with GTK 3, "
                              "so they follow GTK 3 apps")))

        if not cur.flatpak_available:
            checks.append(Check("flatpak", _("Flatpak apps"), "info",
                                _("Flatpak isn't in use")))
        elif default:
            checks.append(Check("flatpak", _("Flatpak apps"), "ok",
                                _("Adwaita (the default)")))
        elif not cur.flatpak_shared:
            checks.append(Check("flatpak", _("Flatpak apps"), "problem",
                                _("They can't see your GTK theme")))
        else:
            copy_problem = None
            if self._copy_record("themes", cur.style):
                copy_problem = self._copy_state_problem("themes", cur.style)
            elif (not _is_default(cur.style)
                  and (theme is None or theme.location != "user")
                  and os.path.lexists(paths.themes_dir() / cur.style)):
                # m2: a file/invalid dir where a copy would go; the default
                # style needs no copy, so it is exempt.
                copy_problem = self._COPY_PROBLEMS["blocked"]
            if copy_problem:
                checks.append(Check("flatpak", _("Flatpak apps"), "problem",
                                    copy_problem))
            elif theme is not None and not theme.visible_to_flatpak:
                checks.append(Check("flatpak", _("Flatpak apps"), "problem", _(
                    "“{name}” is in a folder Flatpak apps can't see"
                ).format(name=cur.style)))
            elif cur.dark and theme is not None and self._gtk3_dual_variant(theme):
                # Flatpak GTK 3/Electron apps read settings.ini from their
                # own config folder, which Consistency doesn't share, so a
                # theme's separate dark file never reaches them.
                named = next((t.name for t in (self.installed.style(theme.name + suffix)
                                               for suffix in ("-Dark", "-dark"))
                              if t is not None), None)
                if named:
                    detail = _("Flatpak GTK 3 and Electron apps can't follow Dark "
                               "Style with “{name}” and stay light; pick “{dark}” "
                               "to make them match").format(name=theme.name, dark=named)
                else:
                    detail = _("Flatpak GTK 3 and Electron apps can't follow Dark "
                               "Style with “{name}” and stay light").format(
                                   name=theme.name)
                checks.append(Check("flatpak", _("Flatpak apps"), "info", detail))
            else:
                checks.append(Check("flatpak", _("Flatpak apps"), "ok",
                                    _("They see your GTK theme")))

        for key, title, name, finder, default_name in (
                ("icons", _("Icons"), cur.icons, self.installed.icon_theme,
                 themes.DEFAULT_ICONS),
                ("cursor", _("Cursor"), cur.cursor, self.installed.cursor,
                 themes.DEFAULT_CURSOR)):
            found = finder(name)
            copy_problem = None
            if cur.flatpak_available:
                if self._copy_record("icons", name):
                    copy_problem = self._copy_state_problem("icons", name)
                elif (found is not None and found.location == "legacy"
                      and os.path.lexists(paths.icons_dir() / name)):
                    copy_problem = self._COPY_PROBLEMS["blocked"]
            if copy_problem:
                checks.append(Check(key, title, "problem", copy_problem))
            elif found is not None and found.location == "legacy" and cur.flatpak_available:
                checks.append(Check(key, title, "problem", _(
                    "“{name}” is in ~/.icons, which Flatpak apps can't see"
                ).format(name=name)))
            elif found is None and name != default_name:
                checks.append(Check(key, title, "problem",
                                    _("“{name}” isn't installed").format(name=name)))
            elif name == default_name:
                checks.append(Check(key, title, "ok",
                                    _("{name} (the default)").format(name=name)))
            else:
                checks.append(Check(key, title, "ok",
                                    _("“{name}”").format(name=name)))

        if cur.shell_status == "missing":
            checks.append(Check("shell", _("Shell"), "info",
                                _("Shell themes need the User Themes extension")))
        elif cur.shell_status == "disabled":
            checks.append(Check("shell", _("Shell"), "info",
                                _("The User Themes extension is turned off")))
        elif cur.shell_status == "error":
            checks.append(Check("shell", _("Shell"), "info",
                                _("The User Themes extension isn't working")))
        elif cur.shell_status == "unknown":
            checks.append(Check("shell", _("Shell"), "info",
                                _("GNOME Shell isn't reachable")))
        else:  # active: an independent choice, never a mismatch
            checks.append(Check("shell", _("Shell"), "info",
                                _("“{name}” (set separately)").format(name=cur.shell)
                                if cur.shell else _("Default (set separately)")))

        checks.append(self._scheme_check(cur, theme))

        qt_state, qt_detail = qt.status()
        checks.append(Check("qt", _("Qt apps"), qt_state, qt_detail))
        snap_state, snap_detail = snap.status()
        checks.append(Check("snap", _("Snap apps"), snap_state, snap_detail))
        return checks

    def _gtk4_compat_check(self, cur: Current) -> Check:
        """The GTK 4 row when our install of the current theme is in place:
        the compatibility layer and theme build problems."""
        title = _("GTK 4 apps")
        notes = []
        state = gtk4.compat_status()
        if state in ("missing", "stale"):
            if gtk4.needs_compat_repair():
                return Check("gtk4", title, "problem", _(
                    "This theme's GTK 4 styles break the Files sidebar — use Fix All"))
            notes.append(_("its Files sidebar fix wasn't applied, because the "
                           "changed gtk.css couldn't be backed up"))
        elif state == "applied":
            notes.append(_("Files sidebar fix applied"))
        elif state == "modified":
            notes.append(_("Files sidebar fix applied; your changes to it are kept"))
        elif state == "unparseable":
            notes.append(_("its GTK 4 styles can't be checked safely, so no "
                           "compatibility fixes were applied"))
        if gtk4.uncompiled_scss():
            notes.append(_("its GTK 4 styles contain uncompiled SCSS, so some "
                           "may not work"))
        if notes:
            return Check("gtk4", title, "info", _("“{name}” ({notes})").format(
                name=cur.style, notes=_("; ").join(notes)))
        return Check("gtk4", title, "ok", _("“{name}”").format(name=cur.style))

    def _scheme_check(self, cur: Current, theme: themes.Theme | None) -> Check:
        title = _("Light or dark")
        default = _is_default(cur.style)
        mode = _("Dark") if cur.dark else _("Light")
        blocked = dict(settings_ini.writable_problems(cur.dark))
        for which, error in self._settings_ini_errors.items():
            if which not in blocked and settings_ini.needs_change(which, cur.dark):
                blocked[which] = error
        want = None if default or theme is None else self._scheme_for(theme)
        if want and want != cur.scheme:
            return Check("scheme", title, "problem", _(
                "“{name}” is a {variant} theme, but the desktop prefers {other}"
            ).format(name=cur.style,
                     variant=_("dark") if want == "prefer-dark" else _("light"),
                     other=_("dark") if cur.dark else _("light")))
        split = self._split_state(cur, theme)
        if split["g3_problem"] and "gtk3" in blocked:
            # GTK 3 and Electron apps really show the wrong variant and
            # their settings.ini can't be changed: say why.
            return Check("scheme", title, "problem", blocked["gtk3"])
        if split["g3_problem"] or split["g4_problem"]:
            if split["g3_problem"] and split["g4_problem"]:
                apps = _("GTK 3, Electron and GTK 4 apps")
            elif split["g3_problem"]:
                apps = _("GTK 3 and Electron apps")
            else:
                apps = _("GTK 4 apps")
            if cur.dark:
                detail = _("{apps} are light, but the desktop is dark — use Fix All")
            else:
                detail = _("{apps} are dark, but the desktop is light — use Fix All")
            return Check("scheme", title, "problem", detail.format(apps=apps))
        notes = []
        if split["g3_limited"]:
            notes.append(_("“{name}” has no {variant} variant for GTK 3, so GTK 3 "
                           "and Electron apps don't match").format(
                               name=cur.style,
                               variant=_("dark") if cur.dark else _("light")))
        if split["g4_limited"]:
            notes.append(_("“{name}” has no {variant} variant for GTK 4 that can "
                           "be installed, so GTK 4 apps don't match").format(
                               name=cur.style,
                               variant=_("dark") if cur.dark else _("light")))
        if split["g4_unsaved"]:
            notes.append(_("GTK 4 apps don't match: your changed "
                           "~/.config/gtk-4.0/gtk.css couldn't be backed up, so "
                           "it wasn't replaced"))
        if "gtk4" in blocked:
            # libadwaita ignores this key; only some plain GTK 4 apps read it.
            notes.append(blocked["gtk4"])
        if notes:
            return Check("scheme", title, "info", _("{mode}; {notes}").format(
                mode=mode, notes=_("; ").join(notes)))
        return Check("scheme", title, "ok", mode)

    def problems(self, cur: Current | None = None) -> list[Check]:
        return [c for c in self.status(cur) if c.state == "problem"]
