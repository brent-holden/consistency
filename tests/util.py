# SPDX-License-Identifier: GPL-3.0-or-later
"""Test helpers: a throwaway home folder and fake themes.

Every test runs with HOME, the XDG folders and the "system" share folder
pointed into a fresh temporary directory, so nothing ever touches the
real desktop, themes or Flatpak settings.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from consistency import settings as settings_mod  # noqa: E402
from consistency.settings import INTERFACE, USER_THEME_SCHEMA  # noqa: E402

_ENV_KEYS = ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
             "CONSISTENCY_SYSTEM_SHARE", "HOST_XDG_DATA_HOME", "HOST_XDG_CONFIG_HOME",
             "CONSISTENCY_NO_HOST_WRITES", "DCONF_PROFILE", "GSETTINGS_BACKEND",
             "QT_QPA_PLATFORMTHEME")


class FakeHomeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = {k: os.environ.get(k) for k in _ENV_KEYS}
        self.home = Path(tempfile.mkdtemp(prefix="consistency-test-"))
        self.data = self.home / ".local" / "share"
        self.config = self.home / ".config"
        self.system = self.home / "usr-share"
        os.environ.update(
            HOME=str(self.home), XDG_DATA_HOME=str(self.data),
            XDG_CONFIG_HOME=str(self.config), XDG_STATE_HOME=str(self.home / ".local/state"),
            CONSISTENCY_SYSTEM_SHARE=str(self.system))
        for k in ("HOST_XDG_DATA_HOME", "HOST_XDG_CONFIG_HOME",
                 "CONSISTENCY_NO_HOST_WRITES", "QT_QPA_PLATFORMTHEME"):
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.home, ignore_errors=True)

    # --- fake themes -----------------------------------------------------

    @property
    def user_themes(self) -> Path:
        return self.data / "themes"

    @property
    def user_icons(self) -> Path:
        return self.data / "icons"

    def write(self, path: Path, text: str = "") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def make_style(self, name: str, root: Path | None = None, *, gtk4: bool = True,
                   shell: bool = False) -> Path:
        d = (root or self.user_themes) / name
        self.write(d / "gtk-3.0" / "gtk.css", f"/* {name} gtk3 */")
        if gtk4:
            self.write(d / "gtk-4.0" / "gtk.css", f"/* {name} gtk4 */")
            self.write(d / "gtk-4.0" / "gtk-dark.css", f"/* {name} gtk4 dark */")
            self.write(d / "gtk-4.0" / "assets" / "check.svg", "<svg/>")
        if shell:
            self.write(d / "gnome-shell" / "gnome-shell.css", f"/* {name} shell */")
        return d

    def make_gresource_style(self, name: str, root: Path | None = None) -> Path:
        """A WhiteSur-style theme: gtk-4.0/gtk.css only imports from a
        gtk.gresource next to it."""
        if not shutil.which("glib-compile-resources"):
            self.skipTest("glib-compile-resources not installed")
        d = (root or self.user_themes) / name
        self.write(d / "gtk-3.0" / "gtk.css", "/* gtk3 */")
        src = self.home / f"gres-src-{name}"
        self.write(src / "gtk.css", '@import url("resource:///org/gnome/theme/base.css");\n'
                                    f'/* {name} packed gtk4 */ .x {{ background-image: '
                                    'url("assets/a.png"); }')
        self.write(src / "base.css", '.y { background-image: '
                                     'url("resource:///org/gnome/theme/assets/b.svg"); }')
        self.write(src / "gtk-dark.css", "/* packed dark */")
        self.write(src / "assets" / "a.png", "png")
        self.write(src / "assets" / "b.svg", "<svg/>")
        files = ("gtk.css", "base.css", "gtk-dark.css", "assets/a.png", "assets/b.svg")
        self.write(src / "r.xml", '<?xml version="1.0" encoding="UTF-8"?><gresources>'
                   '<gresource prefix="/org/gnome/theme">'
                   + "".join(f"<file>{f}</file>" for f in files) + "</gresource></gresources>")
        (d / "gtk-4.0").mkdir(parents=True, exist_ok=True)
        subprocess.run(["glib-compile-resources", "--sourcedir", str(src), "--target",
                        str(d / "gtk-4.0" / "gtk.gresource"), str(src / "r.xml")], check=True)
        self.write(d / "gtk-4.0" / "gtk.css",
                   '@import url("resource:///org/gnome/theme/gtk.css");')
        self.write(d / "gtk-4.0" / "gtk-dark.css",
                   '@import url("resource:///org/gnome/theme/gtk-dark.css");')
        return d

    def make_icons(self, name: str, root: Path | None = None, *, cursors: bool = False) -> Path:
        d = (root or self.user_icons) / name
        if cursors:
            (d / "cursors").mkdir(parents=True, exist_ok=True)
            self.write(d / "index.theme", f"[Icon Theme]\nName={name}\n")
        else:
            (d / "16x16" / "apps").mkdir(parents=True, exist_ok=True)
            self.write(d / "index.theme",
                       f"[Icon Theme]\nName={name}\nDirectories=16x16/apps\n")
        return d


class FakeFlatpak:
    """Stands in for the flatpak module."""

    def __init__(self, available: bool = True, shared: bool = False) -> None:
        self._available = available
        self._shared = shared
        self.calls: list[bool] = []
        self.fail = False
        self.locked_out = False      # repair_self() reports "restart needed"
        self.repairs = 0

    def available(self) -> bool:
        return self._available

    def shared(self) -> bool:
        return self._shared

    def repair_self(self) -> bool:
        self.repairs += 1
        return self.locked_out

    def set_shared(self, on: bool) -> None:
        if self.fail:
            raise RuntimeError("flatpak refused")
        self.calls.append(on)
        self._shared = on


def memory_settings(style="Adwaita", icons="Adwaita", cursor="Adwaita",
                    scheme="default", shell=""):
    return settings_mod.MemoryBackend({
        (INTERFACE, "gtk-theme"): style, (INTERFACE, "icon-theme"): icons,
        (INTERFACE, "cursor-theme"): cursor, (INTERFACE, "color-scheme"): scheme,
        (USER_THEME_SCHEMA, "name"): shell,
    })
