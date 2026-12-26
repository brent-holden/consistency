# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI test: drive the real window against a fake desktop.

Run on a private display (nothing shows up on yours):

    tests/headless.sh python3 -I tests/test_gui.py

The engine uses in-memory settings, a fake Shell and a fake Flatpak in a
throwaway home folder, so the test never changes your real themes.
"""

import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from util import FakeFlatpak, FakeHomeTest, memory_settings  # noqa: E402

if os.environ.get("CONSISTENCY_HEADLESS") != "1":
    raise unittest.SkipTest("GUI tests run on a private display: tests/headless.sh "
                            "python3 -I tests/test_gui.py")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib  # noqa: E402

from consistency import gtk4  # noqa: E402
from consistency.engine import Engine  # noqa: E402
from consistency.settings import INTERFACE, Settings  # noqa: E402
from consistency.shell import FakeShell  # noqa: E402
from consistency.window import Window  # noqa: E402

APP = Adw.Application(application_id="io.github.brent_holden.Consistency.Test")
APP.register(None)


def spin(until, timeout: float = 10.0) -> None:
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not until():
        if time.monotonic() > end:
            raise AssertionError("timed out waiting for the window")
        ctx.iteration(False)
        time.sleep(0.005)
    for _ in range(50):          # let idle callbacks queued after it run
        ctx.iteration(False)


class WindowTest(FakeHomeTest):
    def setUp(self) -> None:
        super().setUp()
        self.make_style("Fluent-Dark", shell=True)
        self.make_style("Plain", gtk4=False)
        self.make_gresource_style("WhiteSur-Light")
        self.make_icons("Papirus")
        self.make_icons("Bibata", cursors=True)
        self.backend = memory_settings()
        self.flatpak = FakeFlatpak()
        self.shell = FakeShell("active")
        self.engine = Engine(Settings(self.backend), self.shell, self.flatpak)
        self.win = Window(APP, engine=self.engine)
        self.win.present()
        self.idle()

    def tearDown(self) -> None:
        self.win.destroy()
        super().tearDown()

    def idle(self) -> None:
        spin(lambda: self.win._loaded and not self.win._busy)

    def setting(self, key: str) -> str:
        return self.backend.get(INTERFACE, key)

    def status(self, key: str):
        row, icon = self.win.status_rows[key]
        return row, icon.get_icon_name()

    def test_lists_installed_themes(self) -> None:
        self.assertEqual(self.win.style_row.names[0], "Adwaita")
        self.assertIn("Fluent-Dark", self.win.style_row.names)
        self.assertIn("WhiteSur-Light", self.win.style_row.names)
        self.assertIn("Papirus", self.win.icons_row.names)
        self.assertIn("Bibata", self.win.cursor_row.names)
        self.assertTrue(self.win.shell_row.get_visible())
        self.assertFalse(self.win.shell_off_row.get_visible())
        self.assertFalse(self.win.fix_button.get_visible())

    def test_picking_a_style_applies_it_everywhere(self) -> None:
        row = self.win.style_row
        row.set_selected(row.names.index("Fluent-Dark"))
        self.idle()
        self.assertEqual(self.setting("gtk-theme"), "Fluent-Dark")
        self.assertEqual(self.setting("color-scheme"), "prefer-dark")
        self.assertEqual(gtk4.applied(), "Fluent-Dark")
        self.assertEqual(self.flatpak.calls, [True])
        self.assertTrue(self.win.dark_row.get_active())
        self.assertEqual(row.value(), "Fluent-Dark")
        for key in ("gtk3", "gtk4", "flatpak"):
            self.assertEqual(self.status(key)[1], "object-select-symbolic", key)
        self.assertFalse(self.win.fix_button.get_visible())

    def test_gresource_theme_regression(self) -> None:
        """WhiteSur packs its GTK 4 styles in a gresource GTK 4 can't read
        from ~/.config; picking it must still restyle GTK 4 apps."""
        row = self.win.style_row
        row.set_selected(row.names.index("WhiteSur-Light"))
        self.idle()
        self.assertEqual(gtk4.applied(), "WhiteSur-Light")
        self.assertFalse(gtk4.broken())
        self.assertEqual(self.setting("color-scheme"), "default")
        self.assertEqual(self.status("gtk4")[1], "object-select-symbolic")

    def test_undo(self) -> None:
        row = self.win.style_row
        row.set_selected(row.names.index("Fluent-Dark"))
        self.idle()
        self.win.undo(self.win.last_change)
        self.idle()
        self.assertEqual(self.setting("gtk-theme"), "Adwaita")
        self.assertEqual(row.value(), "Adwaita")
        self.assertFalse(gtk4.applied())
        self.assertEqual(self.setting("color-scheme"), "default")

    def test_refreshing_writes_nothing(self) -> None:
        """Every write makes open apps reload their theme, so just looking
        (or coming back to the window) must not write anything."""
        before = list(self.backend.writes)
        for _ in range(3):
            self.win.reload()
            self.idle()
        self.assertEqual(self.backend.writes, before)

    def test_mismatch_shows_fix_all(self) -> None:
        # a style picked elsewhere (Tweaks): GTK 3 follows, GTK 4 doesn't
        self.backend.set(INTERFACE, "gtk-theme", "Fluent-Dark")
        self.win.reload()
        self.idle()
        self.assertEqual(self.win.style_row.value(), "Fluent-Dark")
        self.assertEqual(self.status("gtk4")[1], "dialog-warning-symbolic")
        self.assertTrue(self.win.fix_button.get_visible())
        self.win.fix_button.emit("clicked")
        self.idle()
        self.assertEqual(gtk4.applied(), "Fluent-Dark")
        self.assertFalse(self.win.fix_button.get_visible())

    def test_icons_and_cursor(self) -> None:
        self.win.icons_row.set_selected(self.win.icons_row.names.index("Papirus"))
        self.idle()
        self.win.cursor_row.set_selected(self.win.cursor_row.names.index("Bibata"))
        self.idle()
        self.assertEqual(self.setting("icon-theme"), "Papirus")
        self.assertEqual(self.setting("cursor-theme"), "Bibata")

    def test_dark_switch(self) -> None:
        self.win.dark_row.set_active(True)
        self.idle()
        self.assertEqual(self.setting("color-scheme"), "prefer-dark")

    def test_locked_out_asks_for_restart(self) -> None:
        self.assertFalse(self.win._restart_banner.get_revealed())
        self.assertEqual(self.flatpak.repairs, 1)
        flatpak = FakeFlatpak(shared=True)
        flatpak.locked_out = True
        win = Window(APP, engine=Engine(Settings(self.backend), self.shell, flatpak))
        spin(lambda: win._loaded and not win._busy)
        self.assertTrue(win._restart_banner.get_revealed())
        win.destroy()

    def test_shell_extension_missing(self) -> None:
        self.shell.status = "missing"
        self.win.reload()
        self.idle()
        self.assertFalse(self.win.shell_row.get_visible())
        self.assertTrue(self.win.shell_off_row.get_visible())
        self.assertEqual(self.win._shell_button.get_label(), "Get Extension")


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
