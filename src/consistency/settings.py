# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Reading and writing the desktop's appearance settings.

Everything goes through a small backend so tests can swap in a fake and
never touch the real desktop.  The real backend runs ``gsettings``; in
the Flatpak only that subprocess is pointed at the host's dconf (a dconf
GIO module is bundled for it), the rest of the app keeps its own store.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import paths
from .i18n import _


class SettingsError(Exception):
    pass


INTERFACE = "org.gnome.desktop.interface"
USER_THEME_UUID = "user-theme@gnome-shell-extensions.gcampax.github.com"
USER_THEME_SCHEMA = "org.gnome.shell.extensions.user-theme"
USER_THEME_URL = "https://extensions.gnome.org/extension/19/user-themes/"

# role -> (schema, key)
KEYS = {
    "style": (INTERFACE, "gtk-theme"),
    "icons": (INTERFACE, "icon-theme"),
    "cursor": (INTERFACE, "cursor-theme"),
    "scheme": (INTERFACE, "color-scheme"),
    "shell": (USER_THEME_SCHEMA, "name"),
}


class GSettingsBackend:
    """The real desktop, through the ``gsettings`` command."""

    def _env(self) -> dict | None:
        if not paths.in_flatpak():
            return None
        env = dict(os.environ)
        env.update(GSETTINGS_BACKEND="dconf", GIO_EXTRA_MODULES="/app/lib/gio/modules",
                   XDG_CONFIG_HOME=str(paths.config_home()))
        return env

    def _schemadir(self, schema: str) -> str | None:
        if schema != USER_THEME_SCHEMA or paths.in_flatpak():
            return None   # (the Flatpak bundles a copy of the schema)
        for base in (paths.data_home(), Path("/usr/share")):
            d = base / "gnome-shell" / "extensions" / USER_THEME_UUID / "schemas"
            if (d / "gschemas.compiled").is_file():
                return str(d)
        return None

    def _run(self, *args: str, schema: str) -> str:
        cmd = ["gsettings"]
        schemadir = self._schemadir(schema)
        if schemadir:
            cmd += ["--schemadir", schemadir]
        try:
            out = subprocess.run(cmd + list(args), check=True, capture_output=True,
                                 text=True, timeout=20, env=self._env())
        except subprocess.CalledProcessError as exc:
            raise SettingsError((exc.stderr or str(exc)).strip()) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise SettingsError(str(exc)) from exc
        return out.stdout.strip()

    def get(self, schema: str, key: str) -> str:
        return self._run("get", schema, key, schema=schema).strip("'\"")

    def set(self, schema: str, key: str, value: str) -> None:
        self._run("set", schema, key, value, schema=schema)

    def reset(self, schema: str, key: str) -> None:
        self._run("reset", schema, key, schema=schema)


class MemoryBackend:
    """In-memory stand-in for tests (and for trying the UI safely)."""

    def __init__(self, values: dict | None = None) -> None:
        self.values = dict(values or {})
        self.writes: list[tuple] = []
        self.fail_on: set = set()   # (schema, key) pairs whose set() fails

    def get(self, schema: str, key: str) -> str:
        if (schema, key) not in self.values:
            raise SettingsError(_("No such key “{key}”").format(key=key))
        return self.values[(schema, key)]

    def set(self, schema: str, key: str, value: str) -> None:
        if (schema, key) in self.fail_on:
            raise SettingsError(_("refused {key}").format(key=key))
        self.writes.append((schema, key, value))
        self.values[(schema, key)] = value

    def reset(self, schema: str, key: str) -> None:
        self.writes.append((schema, key, None))
        defaults = {"gtk-theme": "Adwaita", "icon-theme": "Adwaita",
                    "cursor-theme": "Adwaita", "color-scheme": "default", "name": ""}
        self.values[(schema, key)] = defaults.get(key, "")


class Settings:
    """The appearance roles, on top of a backend."""

    def __init__(self, backend=None) -> None:
        self.backend = backend or GSettingsBackend()

    def get(self, role: str) -> str:
        schema, key = KEYS[role]
        try:
            return self.backend.get(schema, key)
        except SettingsError:
            return ""

    def set(self, role: str, value: str) -> None:
        schema, key = KEYS[role]
        if value == "" and role != "shell":
            self.backend.reset(schema, key)
        else:
            self.backend.set(schema, key, value)

    def snapshot(self, roles=("style", "icons", "cursor", "scheme", "shell")) -> dict:
        return {r: self.get(r) for r in roles}
