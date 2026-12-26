# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""The one window: pick a theme, see which apps follow it.

Widgets are built once and updated in place (no rebuilding, so nothing
flickers or jumps).  Anything that touches the desktop runs on a worker
thread, one thing at a time, and the dropdowns ignore the changes made
while their values are being refreshed.
"""

from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import themes  # noqa: E402
from .engine import Engine  # noqa: E402
from .settings import USER_THEME_URL  # noqa: E402

STATE_ICONS = {"ok": "object-select-symbolic", "problem": "dialog-warning-symbolic",
               "info": "dialog-information-symbolic"}

CSS = """
.status-ok { color: @success_color; }
.status-problem { color: @warning_color; }
.status-info { color: alpha(currentColor, 0.55); }
"""


class ThemeRow(Adw.ComboRow):
    """A dropdown of theme names whose value can be set without it
    counting as the user picking something."""

    def __init__(self, title: str, subtitle: str, on_pick) -> None:
        super().__init__(title=title, subtitle=subtitle, use_subtitle=False)
        self.names: list[str] = []
        self._model = Gtk.StringList()
        self.set_model(self._model)
        self.set_enable_search(True)
        self._quiet = False
        self._on_pick = on_pick
        self.connect("notify::selected", self._changed)

    def update(self, names: list[str], current: str, default: str) -> None:
        """Offer ``names`` (plus the default first) and show ``current``."""
        options = [default] + [n for n in names if n != default]
        if current and current not in options:
            options.append(current)   # in use but not found: still show it
        self._quiet = True
        try:
            if options != self.names:
                self.names = options
                labels = [f"{n} (Default)" if n == default else n for n in options]
                self._model.splice(0, self._model.get_n_items(), labels)
            self.set_selected(options.index(current) if current in options else 0)
        finally:
            self._quiet = False

    def value(self) -> str:
        i = self.get_selected()
        return self.names[i] if 0 <= i < len(self.names) else ""

    def _changed(self, *_args) -> None:
        if not self._quiet and self.names:
            self._on_pick(self.value())


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, engine: Engine | None = None) -> None:
        super().__init__(application=app, title="Consistency")
        self.set_default_size(560, 860)
        self.engine = engine
        self._busy = False
        self._loaded = False
        self.last_change: dict | None = None

        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self._toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self._spinner = Adw.Spinner(visible=False)
        header.pack_start(self._spinner)
        menu = Gio.Menu()
        menu.append("Refresh", "win.refresh")
        menu.append("About Consistency", "app.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Main Menu"))
        view.add_top_bar(header)
        self._banner = Adw.Banner(title="Restart open apps to see the new look",
                                  button_label="Dismiss")
        self._banner.connect("button-clicked", lambda b: b.set_revealed(False))
        view.add_top_bar(self._banner)
        # Flatpak's global override was locking us out of the theme folders;
        # the fix (our own override) only takes effect after a restart.
        self._restart_banner = Adw.Banner(
            title="Restart Consistency to finish setting up", button_label="_Quit")
        self._restart_banner.set_use_markup(False)
        self._restart_banner.connect("button-clicked", lambda *_: app.quit())
        view.add_top_bar(self._restart_banner)

        refresh = Gio.SimpleAction.new("refresh", None)
        refresh.connect("activate", lambda *_: self.reload())
        self.add_action(refresh)

        self._page = Adw.PreferencesPage()
        self._build_theme_group()
        self._build_status_group()
        self._toasts.set_child(self._page)
        view.set_content(self._toasts)
        self.set_content(view)

        # pick up changes made elsewhere (Tweaks, Settings) when we come back
        self.connect("notify::is-active",
                     lambda *_: self.is_active() and self._loaded and self.reload())
        self._page.set_sensitive(False)
        if self.engine is None:
            self._run(Engine, self._engine_ready,
                      error_title="Couldn't read your themes")
        else:
            self._engine_ready(self.engine)

    # --- building -----------------------------------------------------------

    def _build_theme_group(self) -> None:
        group = Adw.PreferencesGroup(
            title="Theme",
            description="Pick a theme and every app uses it.")
        self.style_row = ThemeRow(
            "Style", "GTK 3, GTK 4, Electron and Flatpak apps",
            lambda name: self._apply("style", name))
        self.dark_row = Adw.SwitchRow(title="Dark Style",
                                      subtitle="Set for you when a theme is “…-Dark” "
                                               "or “…-Light”")
        self._dark_quiet = False
        self.dark_row.connect("notify::active", self._dark_changed)
        self.icons_row = ThemeRow("Icons", "", lambda name: self._apply("icons", name))
        self.cursor_row = ThemeRow("Cursor", "", lambda name: self._apply("cursor", name))
        self.shell_row = ThemeRow("Shell", "GNOME Shell's top bar, menus and overview",
                                  lambda name: self._apply("shell", name))
        self.shell_off_row = Adw.ActionRow(title="Shell", visible=False)
        self._shell_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self._shell_button.connect("clicked", self._shell_button_clicked)
        self.shell_off_row.add_suffix(self._shell_button)
        for row in (self.style_row, self.dark_row, self.icons_row, self.cursor_row,
                    self.shell_row, self.shell_off_row):
            group.add(row)
        self._page.add(group)

    def _build_status_group(self) -> None:
        self._status_group = Adw.PreferencesGroup(title="Applies To")
        self.fix_button = Gtk.Button(label="Fix All", valign=Gtk.Align.CENTER,
                                     visible=False)
        self.fix_button.add_css_class("suggested-action")
        self.fix_button.connect("clicked", lambda *_: self._fix_all())
        self._status_group.set_header_suffix(self.fix_button)
        self.status_rows: dict[str, tuple[Adw.ActionRow, Gtk.Image]] = {}
        self._page.add(self._status_group)

    def _status_row(self, key: str, title: str) -> tuple[Adw.ActionRow, Gtk.Image]:
        if key not in self.status_rows:
            row = Adw.ActionRow(title=title, use_markup=False)
            icon = Gtk.Image(valign=Gtk.Align.CENTER)
            row.add_prefix(icon)
            self._status_group.add(row)
            self.status_rows[key] = (row, icon)
        return self.status_rows[key]

    # --- background work ----------------------------------------------------

    def _run(self, work, done, error_title: str = "Something went wrong",
             on_error=None) -> bool:
        if self._busy:
            return False
        self._busy = True
        self._spinner.set_visible(True)
        self._page.set_sensitive(False)

        def finish(ok: bool, result) -> bool:
            self._busy = False
            self._spinner.set_visible(False)
            self._page.set_sensitive(True)
            if ok:
                done(result)
            else:
                if on_error:
                    on_error()
                self._alert(error_title, str(result))
            return False

        def thread() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 (shown to the user)
                GLib.idle_add(finish, False, exc)
                return
            GLib.idle_add(finish, True, result)

        threading.Thread(target=thread, daemon=True).start()
        return True

    def _engine_ready(self, engine: Engine) -> None:
        self.engine = engine
        self._run(engine.repair_access, self._access_checked,
                  error_title="Couldn't check Flatpak's settings", on_error=self.reload)

    def _access_checked(self, restart: bool) -> None:
        self._restart_banner.set_revealed(restart)
        self.reload()

    def reload(self) -> None:
        if self.engine is None:
            return
        engine = self.engine

        def work():
            engine.refresh()
            cur = engine.current()
            return cur, engine.status(cur)

        self._run(work, self._show, error_title="Couldn't read your themes")

    def _show(self, result) -> None:
        cur, checks = result
        installed = self.engine.installed
        self._loaded = True
        self.style_row.update([t.name for t in installed.styles], cur.style,
                              themes.DEFAULT_STYLE)
        self.icons_row.update([t.name for t in installed.icons], cur.icons,
                              themes.DEFAULT_ICONS)
        self.cursor_row.update([t.name for t in installed.cursors], cur.cursor,
                               themes.DEFAULT_CURSOR)
        self._dark_quiet = True
        self.dark_row.set_active(cur.dark)
        self._dark_quiet = False

        active = cur.shell_status == "active"
        self.shell_row.set_visible(active)
        self.shell_off_row.set_visible(not active)
        if active:
            self.shell_row.update([t.name for t in installed.shells], cur.shell, "")
        else:
            self._shell_status = cur.shell_status
            self.shell_off_row.set_subtitle({
                "missing": "Shell themes need the User Themes extension",
                "disabled": "Needs the User Themes extension, which is turned off",
                "error": "The User Themes extension isn't working",
            }.get(cur.shell_status, "GNOME Shell isn't reachable"))
            self._shell_button.set_label("Get Extension" if cur.shell_status == "missing"
                                         else "Turn On")
            self._shell_button.set_visible(cur.shell_status in ("missing", "disabled"))

        for check in checks:
            row, icon = self._status_row(check.key, check.title)
            row.set_subtitle(check.detail)
            icon.set_from_icon_name(STATE_ICONS[check.state])
            for state in STATE_ICONS:
                icon.remove_css_class(f"status-{state}")
            icon.add_css_class(f"status-{check.state}")
            icon.set_tooltip_text({"ok": "Matches", "problem": "Doesn't match",
                                   "info": ""}[check.state])
        problems = [c for c in checks if c.state == "problem"]
        self.fix_button.set_visible(bool(problems))
        self._status_group.set_description(
            f"{len(problems)} thing{'s' if len(problems) != 1 else ''} don't match"
            if len(problems) > 1 else "1 thing doesn't match" if problems
            else "Everything matches")

    # --- actions ------------------------------------------------------------

    def _apply(self, role: str, name: str) -> None:
        engine = self.engine
        if engine is None:
            return
        method = {"style": engine.apply_style, "icons": engine.apply_icons,
                  "cursor": engine.apply_cursor, "shell": engine.apply_shell}[role]
        label = {"style": "Style", "icons": "Icons", "cursor": "Cursor",
                 "shell": "Shell"}[role]
        shown = name or "Default"

        def done(before: dict) -> None:
            self._applied(f"{label} set to “{shown}”", before)

        if not self._run(lambda: method(name), done, error_title="Couldn't apply the theme",
                         on_error=self.reload):
            self.reload()   # busy: put the dropdown back to what's in use

    def _dark_changed(self, *_args) -> None:
        if self._dark_quiet or self.engine is None:
            return
        dark = self.dark_row.get_active()
        engine = self.engine
        if not self._run(lambda: engine.set_dark(dark),
                         lambda before: self._applied("Dark style on" if dark
                                                      else "Dark style off", before),
                         error_title="Couldn't change the style", on_error=self.reload):
            self.reload()

    def _fix_all(self) -> None:
        engine = self.engine
        self._run(engine.fix_all, lambda before: self._applied("Every app now matches", before),
                  error_title="Couldn't fix everything", on_error=self.reload)

    def _applied(self, text: str, before: dict) -> None:
        self._banner.set_revealed(True)
        toast = Adw.Toast(title=text, button_label="_Undo", timeout=8)
        toast.set_use_markup(False)
        self.last_change = before
        toast.connect("button-clicked", lambda *_: self.undo(before))
        self._toasts.add_toast(toast)
        self.reload()

    def undo(self, before: dict) -> None:
        """Put back the settings saved just before a change."""
        engine = self.engine
        self._run(lambda: engine.restore(before),
                  lambda _r: (self._toasts.add_toast(Adw.Toast(title="Undone")),
                              self.reload()),
                  error_title="Couldn't undo", on_error=self.reload)

    def _shell_button_clicked(self, *_args) -> None:
        if getattr(self, "_shell_status", "") == "missing":
            Gtk.UriLauncher.new(USER_THEME_URL).launch(self, None, None, None)
            return
        engine = self.engine
        self._run(engine.shell.enable_user_theme,
                  lambda _r: (self._toasts.add_toast(Adw.Toast(title="User Themes turned on")),
                              GLib.timeout_add(500, lambda: self.reload() or False)),
                  error_title="Couldn't turn on User Themes")

    def _alert(self, title: str, message: str) -> None:
        dialog = Adw.AlertDialog(heading=title, body=message)
        dialog.add_response("ok", "_OK")
        dialog.present(self)
