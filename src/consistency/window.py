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
import weakref

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import monitor, themes  # noqa: E402
from .engine import Engine  # noqa: E402
from .i18n import _, ngettext  # noqa: E402
from .settings import USER_THEME_URL  # noqa: E402

STATE_ICONS = {"ok": "object-select-symbolic", "problem": "dialog-warning-symbolic",
               "info": "dialog-information-symbolic"}

CSS = """
.status-ok { color: @success_color; }
.status-problem { color: @warning_color; }
.status-info { color: alpha(currentColor, 0.55); }
/* A faint outline keeps white/black swatches visible on any row. */
.swatch { border-radius: 4px; box-shadow: inset 0 0 0 1px alpha(gray, 0.5); }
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
                labels = [(_("Default") if n == "" else
                           _("{name} (Default)").format(name=n))
                          if n == default else n for n in options]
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
    def __init__(self, app: Adw.Application, engine: Engine | None = None,
                 live_updates: bool = True) -> None:
        super().__init__(application=app, title="Consistency")
        self.set_default_size(560, 860)
        self.engine = engine
        self._busy = False
        self._loaded = False
        self._reload_pending = False
        self._closed = False
        self._watcher = None
        self._poll_id = 0
        self.last_change: dict | None = None

        if live_updates:
            ref = weakref.ref(self)

            def changed(ref=ref) -> None:
                win = ref()
                if win is not None:
                    GLib.idle_add(win._on_files_changed)

            self._watcher = monitor.Watcher(changed)
            self._poll_id = GLib.timeout_add_seconds(60, self._poll_tick)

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
        menu.append(_("Undo Last Change"), "win.undo")
        menu.append(_("Refresh"), "win.refresh")
        menu.append(_("About Consistency"), "app.about")
        self._undo_action = Gio.SimpleAction.new("undo", None)
        self._undo_action.set_enabled(False)
        self._undo_action.connect("activate", lambda *_: self.undo(self.last_change))
        self.add_action(self._undo_action)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text=_("Main Menu")))
        view.add_top_bar(header)
        self._banner = Adw.Banner(title=_("Restart open apps to see the new look"),
                                  button_label=_("Dismiss"))
        self._banner.connect("button-clicked", lambda b: b.set_revealed(False))
        view.add_top_bar(self._banner)
        # Flatpak's global override was locking us out of the theme folders;
        # the fix (our own override) only takes effect after a restart.
        self._restart_banner = Adw.Banner(
            title=_("Restart Consistency to finish setting up"),
            button_label=_("_Quit"))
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
        self.connect("unrealize", lambda *_: self._close_watchers())
        self.connect("close-request", self._on_close_request)
        self._page.set_sensitive(False)
        if self.engine is None:
            self._run(Engine, self._engine_ready,
                      error_title=_("Couldn't read your themes"))
        else:
            self._engine_ready(self.engine)

    # --- building -----------------------------------------------------------

    def _build_theme_group(self) -> None:
        group = Adw.PreferencesGroup(
            title=_("Theme"),
            description=_("Pick a theme and every app uses it."))
        self.style_row = ThemeRow(
            _("Style"), _("GTK 3, GTK 4, Electron and Flatpak apps"),
            lambda name: self._apply("style", name))
        self.preview_row = Adw.ActionRow(
            title=_("Colors"), subtitle=_("From the theme's stylesheet"))
        # Plain boxes colored with CSS: no draw function, so no dependency
        # on pycairo's foreign-struct converter.
        self._swatches: list[Gtk.Box] = []
        self._swatch_prefix = f"swatch-{id(self):x}"
        self._swatch_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), self._swatch_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        swatch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                             valign=Gtk.Align.CENTER)
        for index in range(6):
            swatch = Gtk.Box(width_request=28, height_request=28,
                             valign=Gtk.Align.CENTER)
            swatch.add_css_class("swatch")
            swatch.add_css_class(f"{self._swatch_prefix}-{index}")
            self._swatches.append(swatch)
            swatch_box.append(swatch)
        self.preview_row.add_suffix(swatch_box)
        self.dark_row = Adw.SwitchRow(
            title=_("Dark Style"),
            subtitle=_("Set for you when a theme is “…-Dark” or “…-Light”"))
        self._dark_quiet = False
        self.dark_row.connect("notify::active", self._dark_changed)
        self.icons_row = ThemeRow(_("Icons"), "",
                                  lambda name: self._apply("icons", name))
        self.cursor_row = ThemeRow(_("Cursor"), "",
                                   lambda name: self._apply("cursor", name))
        self.shell_row = ThemeRow(
            _("Shell"), _("GNOME Shell's top bar, menus and overview"),
            lambda name: self._apply("shell", name))
        self.shell_off_row = Adw.ActionRow(title=_("Shell"), visible=False)
        self._shell_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self._shell_button.connect("clicked", self._shell_button_clicked)
        self.shell_off_row.add_suffix(self._shell_button)
        self.flatpak_row = Adw.SwitchRow(
            title=_("Flatpak Apps"),
            subtitle=_("Let Flatpak apps see your themes (applying a theme or Fix All "
                       "turns this back on)"))
        self._flatpak_quiet = False
        self.flatpak_row.connect("notify::active", self._flatpak_changed)
        self.copies_row = Adw.ActionRow(
            title=_("Theme Copies"),
            subtitle=_("Undo restores settings and sharing; copies are maintained here."),
            visible=False)
        self._cleanup_button = Gtk.Button(label=_("Clean Up"),
                                          valign=Gtk.Align.CENTER)
        self._cleanup_button.connect("clicked", lambda *_: self._cleanup_copies())
        self._repair_button = Gtk.Button(label=_("Repair"),
                                         valign=Gtk.Align.CENTER)
        self._repair_button.connect("clicked", lambda *_: self._repair_copies())
        self.copies_row.add_suffix(self._cleanup_button)
        self.copies_row.add_suffix(self._repair_button)
        for row in (self.style_row, self.preview_row, self.dark_row, self.icons_row,
                    self.cursor_row, self.shell_row, self.shell_off_row,
                    self.flatpak_row, self.copies_row):
            group.add(row)
        self._page.add(group)

    def _build_status_group(self) -> None:
        self._status_group = Adw.PreferencesGroup(title=_("Applies To"))
        self.fix_button = Gtk.Button(label=_("Fix All"), valign=Gtk.Align.CENTER,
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

    def _set_swatches(self, palette) -> None:
        self.preview_row.set_visible(bool(palette))
        rules = []
        for index, swatch in enumerate(self._swatches):
            if index < len(palette):
                role, raw = palette[index]
                r, g, b = themes.parse_color(raw) or (0, 0, 0)
                rules.append(f".{self._swatch_prefix}-{index} "
                             f"{{ background-color: rgb({r}, {g}, {b}); }}")
                label = _("{role}: {color}").format(
                    role=role.replace("_", " "), color=raw)
                swatch.set_tooltip_text(label)
                swatch.update_property([Gtk.AccessibleProperty.LABEL], [label])
                swatch.set_visible(True)
            else:
                swatch.set_visible(False)
        if self._swatch_css is not None:
            self._swatch_css.load_from_string("\n".join(rules))

    # --- background work ----------------------------------------------------

    def _run(self, work, done, error_title: str = _("Something went wrong"),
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
            if self._reload_pending and not self._closed:
                self._reload_pending = False
                self.reload()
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

    def _on_close_request(self, *_args) -> bool:
        self._close_watchers()
        return False

    def _close_watchers(self) -> None:
        self._closed = True
        if self._swatch_css is not None:
            display = self.get_display()
            if display is not None:
                Gtk.StyleContext.remove_provider_for_display(display, self._swatch_css)
            self._swatch_css = None
        if self._watcher is not None:
            self._watcher.close()
            self._watcher = None
        if self._poll_id:
            GLib.source_remove(self._poll_id)
            self._poll_id = 0

    def _poll_tick(self) -> bool:
        if self._closed:
            return False
        if self._busy:
            self._reload_pending = True
        else:
            self.reload()
        return True

    def _on_files_changed(self) -> bool:
        if self._closed:
            return False
        if self._busy:
            self._reload_pending = True
        else:
            self.reload()
        return False

    def _engine_ready(self, engine: Engine) -> None:
        self.engine = engine
        self._run(engine.repair_access, self._access_checked,
                  error_title=_("Couldn't check Flatpak's settings"),
                  on_error=self.reload)

    def _access_checked(self, restart: bool) -> None:
        self._restart_banner.set_revealed(restart)
        self.reload()

    def reload(self) -> None:
        if self.engine is None or self._closed:
            return
        self._reload_pending = False
        engine = self.engine

        def work():
            engine.refresh()
            cur = engine.current()
            return (cur, engine.status(cur), engine.preview_palette(cur),
                    engine.has_copy_records(), engine.watch_paths(cur))

        if not self._run(work, self._show,
                         error_title=_("Couldn't read your themes")):
            self._reload_pending = True

    def _show(self, result) -> None:
        cur, checks = result[0], result[1]
        third = result[2] if len(result) > 2 else None
        if isinstance(third, bool):   # Stage A's (cur, checks, has_copies)
            self._preview_palette = None
            has_copies = third
            watch_paths = result[3] if len(result) > 3 else None
        else:
            self._preview_palette = third
            has_copies = result[3] if len(result) > 3 else False
            watch_paths = result[4] if len(result) > 4 else None
        if self._watcher is not None:
            self._watcher.set_paths(
                watch_paths if watch_paths is not None
                else self.engine.watch_paths(cur))
        installed = self.engine.installed
        self._loaded = True
        self._set_swatches(self._preview_palette or [])
        self.style_row.update([t.name for t in installed.styles], cur.style,
                              themes.DEFAULT_STYLE)
        self.icons_row.update([t.name for t in installed.icons], cur.icons,
                              themes.DEFAULT_ICONS)
        self.cursor_row.update([t.name for t in installed.cursors], cur.cursor,
                               themes.DEFAULT_CURSOR)
        self._dark_quiet = True
        self.dark_row.set_active(cur.dark)
        self._dark_quiet = False
        self._flatpak_quiet = True
        self.flatpak_row.set_visible(cur.flatpak_available)
        self.flatpak_row.set_active(cur.flatpak_shared)
        self._flatpak_quiet = False
        self.copies_row.set_visible(cur.flatpak_available and has_copies)

        active = cur.shell_status == "active"
        self.shell_row.set_visible(active)
        self.shell_off_row.set_visible(not active)
        if active:
            self.shell_row.update([t.name for t in installed.shells], cur.shell, "")
        else:
            self._shell_status = cur.shell_status
            self.shell_off_row.set_subtitle({
                "missing": _("Shell themes need the User Themes extension"),
                "disabled": _("Needs the User Themes extension, which is turned off"),
                "error": _("The User Themes extension isn't working"),
            }.get(cur.shell_status, _("GNOME Shell isn't reachable")))
            self._shell_button.set_label(_("Get Extension")
                                         if cur.shell_status == "missing"
                                         else _("Turn On"))
            self._shell_button.set_visible(cur.shell_status in ("missing", "disabled"))

        for check in checks:
            row, icon = self._status_row(check.key, check.title)
            row.set_subtitle(check.detail)
            icon.set_from_icon_name(STATE_ICONS[check.state])
            for state in STATE_ICONS:
                icon.remove_css_class(f"status-{state}")
            icon.add_css_class(f"status-{check.state}")
            label = {"ok": _("Matches"), "problem": _("Doesn't match"),
                     "info": _("Information")}[check.state]
            icon.set_tooltip_text(label)
            icon.update_property([Gtk.AccessibleProperty.LABEL], [label])
        seen = {c.key for c in checks}
        for key, (row, _icon) in self.status_rows.items():
            row.set_visible(key in seen)
        problems = [c for c in checks if c.state == "problem"]
        self.fix_button.set_visible(bool(problems))
        if problems:
            self._status_group.set_description(
                ngettext("{n} thing doesn't match", "{n} things don't match",
                         len(problems)).format(n=len(problems)))
        else:
            self._status_group.set_description(_("Everything matches"))

    # --- actions ------------------------------------------------------------

    def _apply(self, role: str, name: str) -> None:
        engine = self.engine
        if engine is None:
            return
        method = {"style": engine.apply_style, "icons": engine.apply_icons,
                  "cursor": engine.apply_cursor, "shell": engine.apply_shell}[role]
        label = {"style": _("Style"), "icons": _("Icons"),
                 "cursor": _("Cursor"), "shell": _("Shell")}[role]
        shown = name or _("Default")

        def done(before: dict) -> None:
            self._applied(_("{label} set to “{name}”").format(
                label=label, name=shown), before)

        if not self._run(lambda: method(name), done,
                         error_title=_("Couldn't apply the theme"),
                         on_error=self.reload):
            self.reload()   # busy: put the dropdown back to what's in use

    def _dark_changed(self, *_args) -> None:
        if self._dark_quiet or self.engine is None:
            return
        dark = self.dark_row.get_active()
        engine = self.engine
        if not self._run(lambda: engine.set_dark(dark),
                         lambda before: self._applied(_("Dark style on") if dark
                                                      else _("Dark style off"), before),
                         error_title=_("Couldn't change the style"),
                         on_error=self.reload):
            self.reload()

    def _flatpak_changed(self, *_args) -> None:
        if self._flatpak_quiet or self.engine is None:
            return
        on = self.flatpak_row.get_active()
        engine = self.engine
        if not self._run(lambda: engine.set_flatpak_shared(on),
                         lambda _r: (self._forget_undo(), self.reload()),
                         error_title=_("Couldn't change Flatpak sharing"),
                         on_error=self.reload):
            self.reload()

    def _forget_undo(self) -> None:
        """A newer change that undo can't reverse: drop the undo snapshot so
        Ctrl+Z or an old toast can't revert past it."""
        self.last_change = None
        self._undo_action.set_enabled(False)

    def _cleanup_copies(self) -> None:
        if self.engine is None:
            return
        engine = self.engine

        def work():
            counts = engine.cleanup_copies()
            return counts, engine.problems()

        self._run(work, lambda result: self._copies_done("removed", result[0],
                                                         result[1]),
                  error_title=_("Couldn't clean up copies"), on_error=self.reload)

    def _repair_copies(self) -> None:
        if self.engine is None:
            return
        engine = self.engine

        def work():
            counts = engine.repair_copies()
            return counts, engine.problems()

        self._run(work, lambda result: self._copies_done("repaired", result[0],
                                                         result[1]),
                  error_title=_("Couldn't repair copies"), on_error=self.reload)

    def _copies_done(self, verb: str, counts, remaining=()) -> None:
        count, skipped = counts
        if verb == "removed":
            text = ngettext("Removed {n} copy", "Removed {n} copies",
                            count).format(n=count)
        else:
            text = ngettext("Repaired {n} copy", "Repaired {n} copies",
                            count).format(n=count)
        if skipped:
            text += ngettext("; {n} left alone", "; {n} left alone",
                             skipped).format(n=skipped)
        if remaining:
            text += ngettext("; {n} thing still doesn't match",
                             "; {n} things still don't match",
                             len(remaining)).format(n=len(remaining))
        self._toasts.add_toast(Adw.Toast(title=text))
        self.reload()

    def _fix_all(self) -> None:
        engine = self.engine

        def work():
            before = engine.fix_all()
            return before, bool(engine.problems())

        def done(result) -> None:
            before, remaining = result
            self._applied(_("Fixed what it could") if remaining
                          else _("Every app now matches"), before)

        self._run(work, done, error_title=_("Couldn't fix everything"),
                  on_error=self.reload)

    def _applied(self, text: str, before: dict) -> None:
        self._banner.set_revealed(True)
        toast = Adw.Toast(title=text, button_label=_("_Undo"), timeout=8)
        toast.set_use_markup(False)
        self.last_change = before
        self._undo_action.set_enabled(True)
        toast.connect("button-clicked", lambda *_: self._undo_from_toast(before))
        self._toasts.add_toast(toast)
        self.reload()

    def _undo_from_toast(self, before: dict) -> None:
        if before is not self.last_change:
            self._toasts.add_toast(Adw.Toast(
                title=_("That change was replaced by a newer one")))
            return
        self.undo(before)

    def undo(self, before: dict | None) -> None:
        """Put back the settings saved just before a change."""
        if before is None:
            return
        engine = self.engine

        def done(_result) -> None:
            if self.last_change is before:
                self.last_change = None
                self._undo_action.set_enabled(False)
            self._toasts.add_toast(Adw.Toast(title=_("Undone")))
            self.reload()

        self._run(lambda: engine.restore(before), done,
                  error_title=_("Couldn't undo"), on_error=self.reload)

    def _shell_button_clicked(self, *_args) -> None:
        if getattr(self, "_shell_status", "") == "missing":
            Gtk.UriLauncher.new(USER_THEME_URL).launch(self, None, None, None)
            return
        engine = self.engine
        self._run(engine.shell.enable_user_theme,
                  lambda _r: (self._forget_undo(), self._toasts.add_toast(
                      Adw.Toast(title=_("User Themes turned on"))),
                      GLib.timeout_add(500, lambda: self.reload() or False)),
                  error_title=_("Couldn't turn on User Themes"))

    def _alert(self, title: str, message: str) -> None:
        dialog = Adw.AlertDialog(heading=title, body=message)
        dialog.add_response("ok", _("_OK"))
        dialog.present(self)
