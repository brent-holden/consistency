# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""GNOME Shell themes need the User Themes extension."""

from __future__ import annotations

from .i18n import _
from .settings import USER_THEME_UUID, SettingsError


class ShellExtensions:
    """Talks to GNOME Shell over D-Bus."""

    def _call(self, method: str, reply_type: str):
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return bus.call_sync(
            "org.gnome.Shell.Extensions", "/org/gnome/Shell/Extensions",
            "org.gnome.Shell.Extensions", method,
            GLib.Variant("(s)", (USER_THEME_UUID,)), GLib.VariantType.new(reply_type),
            Gio.DBusCallFlags.NONE, 5000, None,
        ).unpack()

    def user_theme_status(self) -> str:
        """"active", "disabled", "error", "missing" or "unknown"."""
        try:
            (info,) = self._call("GetExtensionInfo", "(a{sv})")
        except Exception:  # noqa: BLE001 (no Shell, no D-Bus access, …)
            return "unknown"
        if not info:
            return "missing"
        if info.get("state") == 1:
            return "active"
        return "disabled" if not info.get("enabled") else "error"

    def enable_user_theme(self) -> None:
        try:
            (ok,) = self._call("EnableExtension", "(b)")
        except Exception as exc:  # noqa: BLE001
            raise SettingsError(_(
                "Couldn't turn on User Themes: {error}").format(error=exc)) from exc
        if not ok:
            raise SettingsError(_(
                "GNOME Shell refused to turn on User Themes."))


class FakeShell:
    def __init__(self, status: str = "active") -> None:
        self.status = status

    def user_theme_status(self) -> str:
        return self.status

    def enable_user_theme(self) -> None:
        if self.status == "missing":
            raise SettingsError(_("not installed"))
        self.status = "active"
