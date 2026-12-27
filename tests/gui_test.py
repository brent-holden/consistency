# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI test: drive the real window against a fake desktop.

Run on a private display (nothing shows up on yours):

    tests/headless.sh python3 -I tests/gui_test.py

The engine uses in-memory settings, a fake Shell and a fake Flatpak in a
throwaway home folder, so the test never changes your real themes.
"""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from util import FakeFlatpak, FakeHomeTest, memory_settings  # noqa: E402

if os.environ.get("CONSISTENCY_HEADLESS") != "1":
    sys.exit("The GUI test runs on a private display: tests/headless.sh python3 -I "
             "tests/gui_test.py")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from consistency import gtk4  # noqa: E402
from consistency.engine import Engine  # noqa: E402
from consistency.monitor import Watcher  # noqa: E402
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
        self.win = Window(APP, engine=self.engine, live_updates=False)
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
        win = Window(APP, engine=Engine(Settings(self.backend), self.shell, flatpak),
                     live_updates=False)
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

    def test_shell_default_label_has_no_leading_space(self) -> None:
        self.assertEqual(self.win.shell_row.get_model().get_string(0), "Default")

    def test_status_row_absent_from_status_is_hidden(self) -> None:
        self.assertIn("qt", self.win.status_rows)
        original = self.engine.status
        self.engine.status = lambda cur=None: [c for c in original(cur)
                                               if c.key != "qt"]
        self.win.reload()
        self.idle()
        self.assertFalse(self.win.status_rows["qt"][0].get_visible())

    def test_flatpak_switch_and_copy_maintenance(self) -> None:
        self.make_style("Sys-Dark", root=self.system / "themes")
        self.engine.refresh()
        self.engine.apply_style("Sys-Dark")
        self.win.reload()
        self.idle()
        self.assertTrue(self.win.flatpak_row.get_visible())
        self.assertTrue(self.win.copies_row.get_visible())
        self.assertTrue((self.user_themes / "Sys-Dark").is_dir())

        self.win.flatpak_row.set_active(False)
        self.idle()
        self.assertFalse(self.flatpak.shared())
        self.assertTrue((self.user_themes / "Sys-Dark").is_dir())

        self.engine.apply_style("Adwaita")
        self.win.reload()
        self.idle()
        self.win._cleanup_button.emit("clicked")
        self.idle()
        self.assertFalse((self.user_themes / "Sys-Dark").exists())
        self.assertFalse(self.win.copies_row.get_visible())

    def test_repair_button_refreshes_copy(self) -> None:
        self.make_style("Sys-Dark", root=self.system / "themes")
        self.engine.refresh()
        self.engine.apply_style("Sys-Dark")
        source = self.system / "themes" / "Sys-Dark" / "gtk-3.0" / "gtk.css"
        source.write_text("/* updated source */")
        self.win.reload()
        self.idle()
        self.win._repair_button.emit("clicked")
        self.idle()
        self.assertEqual(
            (self.user_themes / "Sys-Dark" / "gtk-3.0" / "gtk.css").read_text(),
            "/* updated source */")

    def test_undo_action_enable_and_disable(self) -> None:
        self.assertFalse(self.win._undo_action.get_enabled())
        self.win.style_row.set_selected(self.win.style_row.names.index("Fluent-Dark"))
        self.idle()
        self.assertTrue(self.win._undo_action.get_enabled())
        self.win.undo(self.win.last_change)
        self.idle()
        self.assertFalse(self.win._undo_action.get_enabled())
        self.assertIsNone(self.win.last_change)

    def test_stale_toast_undo_does_not_clobber_newer_change(self) -> None:
        self.win.style_row.set_selected(self.win.style_row.names.index("Fluent-Dark"))
        self.idle()
        first = self.win.last_change
        self.win.style_row.set_selected(self.win.style_row.names.index("Plain"))
        self.idle()
        self.win._undo_from_toast(first)
        self.idle()
        self.assertEqual(self.setting("gtk-theme"), "Plain")
        self.assertIsNotNone(self.win.last_change)
        self.assertTrue(self.win._undo_action.get_enabled())

    def test_sharing_toggle_cannot_be_undone_by_ctrl_z(self) -> None:
        self.flatpak._shared = True
        self.win.reload()
        self.idle()
        self.win.style_row.set_selected(self.win.style_row.names.index("Fluent-Dark"))
        self.idle()
        stale = self.win.last_change
        self.assertTrue(self.win._undo_action.get_enabled())
        self.win.flatpak_row.set_active(False)
        self.idle()
        self.assertFalse(self.flatpak.shared())
        self.assertFalse(self.win._undo_action.get_enabled())
        self.win.activate_action("win.undo", None)   # what Ctrl+Z does
        self.idle()
        self.win._undo_from_toast(stale)             # an old toast
        self.idle()
        self.assertFalse(self.flatpak.shared())
        self.assertEqual(self.setting("gtk-theme"), "Fluent-Dark")

    def test_preview_visibility_follows_literal_colors(self) -> None:
        # The default style has Adwaita-ish swatches.
        self.assertTrue(self.win.preview_row.get_visible())
        self.win.style_row.set_selected(self.win.style_row.names.index("Fluent-Dark"))
        self.idle()
        self.assertFalse(self.win.preview_row.get_visible())
        self.make_style("Literal")
        self.write(self.user_themes / "Literal" / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #123456;")
        self.engine.refresh()
        self.win.reload()
        self.idle()
        self.win.style_row.set_selected(self.win.style_row.names.index("Literal"))
        self.idle()
        self.assertTrue(self.win.preview_row.get_visible())

    def test_status_icons_and_swatches_have_accessible_labels(self) -> None:
        icons = {key: icon for key, (_row, icon) in self.win.status_rows.items()}
        swatches = list(self.win._swatches)
        image_calls = []
        area_calls = []
        real_image = Gtk.Image.update_property
        real_area = Gtk.Box.update_property

        def image_spy(widget, properties, values):
            image_calls.append((widget, list(properties), list(values)))
            return real_image(widget, properties, values)

        def area_spy(widget, properties, values):
            area_calls.append((widget, list(properties), list(values)))
            return real_area(widget, properties, values)

        with mock.patch.object(Gtk.Image, "update_property", image_spy), \
                mock.patch.object(Gtk.Box, "update_property", area_spy):
            self.win.reload()
            self.idle()

        labelled_icons = {widget for widget, props, values in image_calls
                          if Gtk.AccessibleProperty.LABEL in props
                          and values and values[0]}
        for key, icon in icons.items():
            self.assertIn(icon, labelled_icons, key)
        labelled_swatches = {widget for widget, props, values in area_calls
                             if Gtk.AccessibleProperty.LABEL in props
                             and values and values[0]}
        for index, swatch in enumerate(swatches):
            self.assertIn(swatch, labelled_swatches, index)

    def test_swatches_do_not_need_cairo(self) -> None:
        """Regression: a DrawingArea draw func needs pycairo's foreign-struct
        converter, which CI and the Flatpak runtime may not have, so the
        swatches rendered blank there.  They must be CSS-colored widgets."""
        import inspect

        from consistency import window as window_mod
        source = inspect.getsource(window_mod)
        self.assertNotIn("set_draw_func", source)
        self.assertNotIn("DrawingArea", source)
        self.assertEqual(len(self.win._swatches), 6)
        for swatch in self.win._swatches:
            self.assertNotIsInstance(swatch, Gtk.DrawingArea)
            self.assertTrue(swatch.has_css_class("swatch"))

    def test_live_updates_notice_theme_edits(self) -> None:
        self.engine.apply_style("Fluent-Dark")
        win = Window(APP, engine=self.engine, live_updates=True)
        win.present()
        spin(lambda: win._loaded and not win._busy)
        self.assertEqual(win.status_rows["gtk4"][1].get_icon_name(),
                         "object-select-symbolic")
        (self.user_themes / "Fluent-Dark" / "gtk-4.0" / "gtk.css").write_text(
            "/* edited in place */")
        spin(lambda: win.status_rows["gtk4"][1].get_icon_name()
             == "dialog-warning-symbolic")
        win.fix_button.emit("clicked")
        spin(lambda: win.status_rows["gtk4"][1].get_icon_name()
             == "object-select-symbolic")
        win.destroy()


LIGHT_CSS = "@define-color theme_bg_color #F2F2F2;\n"
DARK_CSS = "@define-color theme_bg_color #212121;\n"
SIDEBAR_CSS = (".nautilus-window .sidebar-pane > toolbarview > placessidebar > "
               "scrolledwindow > viewport > list.navigation-sidebar > row.activatable "
               "{ padding: 0; margin: -8px 0 -8px 0; }\n")


class SplitWindowTest(FakeHomeTest):
    """0.2.1: the half-dark desktop shows on the light/dark row, and Fix All
    clears it."""

    def setUp(self) -> None:
        super().setUp()
        d = self.user_themes / "Orchis"
        for folder in ("gtk-3.0", "gtk-4.0"):
            extra = SIDEBAR_CSS if folder == "gtk-4.0" else ""
            self.write(d / folder / "gtk.css", LIGHT_CSS + extra)
            self.write(d / folder / "gtk-dark.css", DARK_CSS + extra)
        gtk4.apply("Orchis", d)       # light, as 0.2.0 left it
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        self.backend = memory_settings(style="Orchis", scheme="prefer-dark")
        self.engine = Engine(Settings(self.backend), FakeShell("active"),
                             FakeFlatpak(shared=True))
        self.win = Window(APP, engine=self.engine, live_updates=False)
        self.win.present()
        spin(lambda: self.win._loaded and not self.win._busy)

    def tearDown(self) -> None:
        self.win.destroy()
        super().tearDown()

    def test_scheme_row_shows_split_and_fix_all_clears_it(self) -> None:
        from consistency import settings_ini
        row, icon = self.win.status_rows["scheme"]
        self.assertEqual(icon.get_icon_name(), "dialog-warning-symbolic")
        self.assertIn("GTK 3", row.get_subtitle())
        self.assertTrue(self.win.fix_button.get_visible())
        self.win.fix_button.emit("clicked")
        spin(lambda: self.win._loaded and not self.win._busy)
        self.assertEqual(self.win.status_rows["scheme"][1].get_icon_name(),
                         "object-select-symbolic")
        self.assertFalse(self.win.fix_button.get_visible())
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertTrue(self.win.dark_row.get_active())


class CompatCssParseTest(FakeHomeTest):
    """The managed Files sidebar block must load in GTK 4 without errors."""

    def parse_errors(self, css: str) -> list[str]:
        errors = []
        provider = Gtk.CssProvider()
        provider.connect("parsing-error",
                         lambda _p, _section, error: errors.append(error.message))
        provider.load_from_string(css)
        return errors

    def test_block_parses_cleanly(self) -> None:
        from consistency import compat
        for fix in compat.FIXES:
            self.assertEqual(self.parse_errors(compat.block(fix)), [], fix)
        out, fixes = compat.apply(LIGHT_CSS + SIDEBAR_CSS)
        self.assertEqual(fixes, ["nautilus-sidebar"])
        self.assertEqual(self.parse_errors(out), [])
        self.assertEqual(self.parse_errors(out.replace("\n", "\r\n")), [])


class WatcherTest(FakeHomeTest):
    def test_replaced_directory_is_rearmed(self) -> None:
        target = self.user_themes / "Watched"
        target.mkdir(parents=True)
        (target / "file.css").write_text("/* one */")
        events = []
        watcher = Watcher(lambda: events.append(True))
        try:
            watcher.set_paths([target])
            replacement = self.user_themes / "Replacement"
            replacement.mkdir()
            (replacement / "file.css").write_text("/* two */")
            backup = self.user_themes / "Backup"
            os.replace(target, backup)
            os.replace(replacement, target)
            watcher.set_paths([target])
            ctx = GLib.MainContext.default()
            for _ in range(20):
                ctx.iteration(False)
            events.clear()
            (target / "file.css").write_text("/* three */")
            spin(lambda: bool(events), timeout=5)
        finally:
            watcher.close()


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
