# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the window (with a fake desktop) to docs/screenshot.png.

    tests/headless.sh python3 -I tests/render_screenshot.py [dark] [out.png]

Uses a throwaway home with a few fake themes, so it shows nothing of
yours and changes nothing.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from util import FakeFlatpak, FakeHomeTest, memory_settings  # noqa: E402

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from consistency.engine import Engine  # noqa: E402
from consistency.settings import Settings  # noqa: E402
from consistency.shell import FakeShell  # noqa: E402
from consistency.window import Window  # noqa: E402

args = sys.argv[1:]
DARK = "dark" in args
OUT = Path(next((a for a in args if a.endswith(".png")),
                Path(__file__).resolve().parent.parent / "docs" / "screenshot.png"))


class Render(FakeHomeTest):
    def runTest(self) -> None:
        for name in ("Fluent-Dark", "Fluent-Light", "Orchis-Dark"):
            self.make_style(name, shell=True)
        self.make_icons("Papirus-Dark")
        self.make_icons("Bibata-Modern-Classic", cursors=True)
        backend = memory_settings(style="Fluent-Dark", icons="Papirus-Dark",
                                  scheme="prefer-dark", shell="Fluent-Dark")
        engine = Engine(Settings(backend), FakeShell("active"), FakeFlatpak())
        engine.apply_style("Fluent-Dark")     # so everything shows as matching
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if DARK else Adw.ColorScheme.FORCE_LIGHT)
        app = Adw.Application(application_id="io.github.brent_holden.Consistency.Shot")
        app.register(None)
        win = Window(app, engine=engine)
        win.present()
        ctx = GLib.MainContext.default()
        while not (win._loaded and not win._busy):
            ctx.iteration(True)
        GLib.timeout_add(600, lambda: loop.quit() or False)
        loop = GLib.MainLoop()
        loop.run()
        width, height = win.get_width(), win.get_height()
        paintable = Gtk.WidgetPaintable.new(win)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, width, height)
        texture = win.get_renderer().render_texture(snap.to_node(), None)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        texture.save_to_png(str(OUT))
        print(f"wrote {OUT}")


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(Render())
    sys.exit(not result.wasSuccessful())
