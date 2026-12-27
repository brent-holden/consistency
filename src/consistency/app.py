# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402

from . import APP_ID, __version__  # noqa: E402
from .i18n import _  # noqa: E402


class Application(Adw.Application):
    def __init__(self, engine_factory=None) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self._engine_factory = engine_factory
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._on_about)
        self.add_action(about)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("win.undo", ["<Control>z"])

    def do_activate(self) -> None:
        from .window import Window

        window = self.get_active_window()
        if window is None:
            factory = self._engine_factory
            window = Window(self, engine=factory() if factory else None)
        window.present()

    def _on_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name="Consistency",
            application_icon=APP_ID,
            developer_name="Brent Holden",
            version=__version__,
            comments=_("One theme for every app: GTK 3, GTK 4, Electron, Flatpak "
                       "and the Shell."),
            website="https://github.com/brent-holden/consistency",
            license_type=gi.repository.Gtk.License.GPL_3_0,
        )
        about.present(self.get_active_window())


def main() -> int:
    return Application().run(sys.argv)
