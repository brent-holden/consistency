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
* libadwaita apps and portals follow the light/dark preference.
* GNOME Shell needs the User Themes extension.

:class:`Engine` sets all of them together, and :meth:`Engine.status`
says which parts don't match right now.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from . import flatpak as flatpak_mod
from . import gtk4, paths, themes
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
        self.installed = self._discover()

    # --- reading ---------------------------------------------------------

    def refresh(self) -> themes.Installed:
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
        )

    def snapshot(self) -> dict:
        """Everything :meth:`restore` needs to undo a change."""
        snap = self.settings.snapshot()
        snap["gtk4"] = gtk4.applied()
        return snap

    # --- making themes visible to Flatpak apps ---------------------------

    def _record_copy(self, kind: str, name: str) -> None:
        path = paths.state_home() / "copies.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        names = set(data.get(kind, []))
        names.add(name)
        data[kind] = sorted(names)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError:
            pass   # only a record; the copy itself worked

    def _copy_into(self, theme: themes.Theme, root: Path, kind: str) -> themes.Theme:
        dest = root / theme.name
        if dest.exists():
            return theme
        try:
            root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(theme.path, dest, symlinks=True)
        except OSError as exc:
            shutil.rmtree(dest, ignore_errors=True)
            raise ApplyError(f"Couldn't copy “{theme.name}” where Flatpak apps can see it: "
                             f"{exc}") from exc
        self._record_copy(kind, theme.name)
        return themes.Theme(theme.name, dest, "user", theme.kinds)

    def _visible_style(self, theme: themes.Theme) -> themes.Theme:
        """Flatpak apps only see GTK themes in ~/.local/share/themes."""
        if theme.location == "user" or not self.flatpak.available():
            return theme
        return self._copy_into(theme, paths.themes_dir(), "themes")

    def _visible_icons(self, theme: themes.Theme) -> themes.Theme:
        """Flatpak apps see ~/.local/share/icons and /usr/share/icons,
        not the older ~/.icons."""
        if theme.location != "legacy" or not self.flatpak.available():
            return theme
        return self._copy_into(theme, paths.icons_dir(), "icons")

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

    def _apply_gtk4(self, theme: themes.Theme | None) -> None:
        try:
            if theme is not None and theme.has_gtk4:
                if gtk4.applied() != theme.name or gtk4.broken():
                    gtk4.apply(theme.name, theme.path)
            elif gtk4.applied() or gtk4.broken():
                gtk4.revert()
        except gtk4.Gtk4Error as exc:
            raise ApplyError(str(exc)) from exc

    def _set(self, role: str, value: str) -> None:
        current = self.settings.get(role)
        if current == value or (value == "" and role != "shell"
                                and current == self._default_for(role)):
            return   # every write makes open apps reload their theme
        try:
            self.settings.set(role, value)
        except SettingsError as exc:
            raise ApplyError(f"Couldn't change the setting: {exc}") from exc

    @staticmethod
    def _default_for(role: str) -> str:
        return {"style": themes.DEFAULT_STYLE, "icons": themes.DEFAULT_ICONS,
                "cursor": themes.DEFAULT_CURSOR, "scheme": "default"}.get(role, "")

    def _guarded(self, work) -> dict:
        """Run ``work``; if it fails, put everything back.  Returns the
        snapshot from before, for undo."""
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
        def work():
            if _is_default(name):
                self._set("style", "")
                self._apply_gtk4(None)
                self._set("scheme", "default")
                return
            theme = self.installed.style(name)
            if theme is None:
                raise ApplyError(f"“{name}” isn't installed.")
            theme = self._visible_style(theme)
            self._set("style", theme.name)
            self._apply_gtk4(theme)
            scheme = scheme_for(theme.name)
            if scheme:
                self._set("scheme", scheme)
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
                    raise ApplyError(f"“{name}” isn't installed.")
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
                    raise ApplyError(f"“{name}” isn't installed.")
                self._visible_icons(theme)
            self._set("cursor", "" if name == themes.DEFAULT_CURSOR else name)

        before = self._guarded(work)
        self.refresh()
        return before

    def apply_shell(self, name: str) -> dict:
        if self.shell.user_theme_status() != "active":
            raise ApplyError("Shell themes need the User Themes extension turned on.")
        return self._guarded(lambda: self._set("shell", name))

    def set_dark(self, dark: bool) -> dict:
        return self._guarded(lambda: self._set("scheme", "prefer-dark" if dark else "default"))

    def restore(self, snap: dict) -> None:
        """Put back a :meth:`snapshot`."""
        # only what changed: every write makes open apps reload their theme
        for role in ("style", "icons", "cursor", "scheme"):
            if role in snap and self.settings.get(role) != snap[role]:
                self.settings.set(role, snap[role])
        if ("shell" in snap and self.shell.user_theme_status() == "active"
                and self.settings.get("shell") != snap["shell"]):
            self.settings.set("shell", snap["shell"])
        if "gtk4" in snap and snap["gtk4"] != gtk4.applied():
            theme = self.installed.style(snap["gtk4"]) if snap["gtk4"] else None
            self._apply_gtk4(theme)

    def fix_all(self) -> dict:
        """Make every app match the current style (and make the icon and
        cursor themes visible to Flatpak apps)."""
        cur = self.current()

        def work():
            if not _is_default(cur.style) and self.installed.style(cur.style) is None:
                raise ApplyError(f"Your GTK theme “{cur.style}” isn't installed; "
                                 "pick another style.")
            # apply_style's pieces, inside this one guard
            if _is_default(cur.style):
                self._apply_gtk4(None)
            else:
                theme = self._visible_style(self.installed.style(cur.style))
                self._set("style", theme.name)
                self._apply_gtk4(theme)
                scheme = scheme_for(theme.name)
                if scheme:
                    self._set("scheme", scheme)
                if "shell" in theme.kinds and cur.shell_status == "active":
                    self._set("shell", theme.name)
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
            checks.append(Check("gtk3", "GTK 3 apps", "ok", "Adwaita (the default)"))
        elif theme is None:
            checks.append(Check("gtk3", "GTK 3 apps", "problem",
                                f"“{cur.style}” isn't installed, so they fall back to Adwaita"))
        else:
            checks.append(Check("gtk3", "GTK 3 apps", "ok", f"“{cur.style}”"))

        if gtk4.broken():
            checks.append(Check("gtk4", "GTK 4 apps", "problem",
                                "The styles in ~/.config/gtk-4.0 can't load (they import a "
                                "resource bundle GTK 4 never reads from there)"))
        elif gtk4.foreign():
            checks.append(Check("gtk4", "GTK 4 apps", "problem",
                                "They use styles in ~/.config/gtk-4.0 that Consistency didn't "
                                "put there, so they may not match"))
        elif default or (theme is not None and not theme.has_gtk4):
            if cur.gtk4:
                checks.append(Check("gtk4", "GTK 4 apps", "problem",
                                    f"They still use “{cur.gtk4}”"))
            elif default:
                checks.append(Check("gtk4", "GTK 4 apps", "ok", "Adwaita (the default)"))
            else:
                checks.append(Check("gtk4", "GTK 4 apps", "info",
                                    f"“{cur.style}” has no GTK 4 styles, so they use the "
                                    "default look"))
        elif theme is not None and cur.gtk4 != cur.style:
            what = f"“{cur.gtk4}”" if cur.gtk4 else "the default look"
            checks.append(Check("gtk4", "GTK 4 apps", "problem", f"They use {what}"))
        elif theme is not None:
            checks.append(Check("gtk4", "GTK 4 apps", "ok", f"“{cur.style}”"))

        gtk3_ok = checks[0].state == "ok"
        checks.append(Check("electron", "Electron apps", "ok" if gtk3_ok else "problem",
                            "Slack, VS Code and others draw their title bar with GTK 3, "
                            "so they follow GTK 3 apps"))

        if not cur.flatpak_available:
            checks.append(Check("flatpak", "Flatpak apps", "info", "Flatpak isn't in use"))
        elif default:
            checks.append(Check("flatpak", "Flatpak apps", "ok", "Adwaita (the default)"))
        elif not cur.flatpak_shared:
            checks.append(Check("flatpak", "Flatpak apps", "problem",
                                "They can't see your GTK theme"))
        elif theme is not None and not theme.visible_to_flatpak:
            checks.append(Check("flatpak", "Flatpak apps", "problem",
                                f"“{cur.style}” is in a folder Flatpak apps can't see"))
        else:
            checks.append(Check("flatpak", "Flatpak apps", "ok", "They see your GTK theme"))

        for key, title, name, finder in (
                ("icons", "Icons", cur.icons, self.installed.icon_theme),
                ("cursor", "Cursor", cur.cursor, self.installed.cursor)):
            found = finder(name)
            if found is not None and found.location == "legacy" and cur.flatpak_available:
                checks.append(Check(key, title, "problem",
                                    f"“{name}” is in ~/.icons, which Flatpak apps can't see"))
            else:
                checks.append(Check(key, title, "ok", f"“{name}”"))

        if cur.shell_status == "missing":
            checks.append(Check("shell", "Shell", "info",
                                "Shell themes need the User Themes extension"))
        elif cur.shell_status in ("disabled", "error"):
            checks.append(Check("shell", "Shell", "info",
                                "The User Themes extension is turned off"))
        elif theme is not None and "shell" in theme.kinds and cur.shell != cur.style:
            checks.append(Check("shell", "Shell", "problem",
                                f"“{cur.style}” has a Shell theme, but the Shell uses "
                                + (f"“{cur.shell}”" if cur.shell else "the default")))
        else:
            checks.append(Check("shell", "Shell", "ok",
                                f"“{cur.shell}”" if cur.shell else "Default"))

        want = None if default else scheme_for(cur.style)
        if want and want != cur.scheme:
            checks.append(Check("scheme", "Light or dark", "problem",
                                f"“{cur.style}” is a {'dark' if want == 'prefer-dark' else 'light'}"
                                " theme, but the desktop prefers "
                                + ("dark" if cur.dark else "light")))
        else:
            checks.append(Check("scheme", "Light or dark", "ok",
                                "Dark" if cur.dark else "Light"))

        checks.append(Check("qt", "Qt apps", "info",
                            "Not covered: Qt apps don't use GTK themes"))
        return checks

    def problems(self, cur: Current | None = None) -> list[Check]:
        return [c for c in self.status(cur) if c.state == "problem"]
