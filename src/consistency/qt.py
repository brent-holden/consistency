# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Read-only Qt theming guidance.

Qt does not use GTK themes directly.  Consistency never writes Qt
configuration; it only reports what it can see and suggests the usual
GTK platform theme.  Inside the Flatpak the host's configuration is not
visible, so absence is never claimed there.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import paths
from .i18n import _


def _host_tool_present() -> bool:
    for directory in ("/run/host/usr/bin", "/run/host/usr/local/bin"):
        for name in ("qt5ct", "qt6ct"):
            if (Path(directory) / name).exists():
                return True
    return False


def _native_tool_present() -> bool:
    return bool(shutil.which("qt5ct") or shutil.which("qt6ct"))


def _native_config_present() -> bool:
    return any((paths.config_home() / name).exists()
               for name in ("qt5ct", "qt6ct"))


def status() -> tuple[str, str]:
    """Always informational; never writes Qt configuration."""
    if paths.in_flatpak():
        if _host_tool_present():
            return "info", _(
                "qt5ct/qt6ct is installed on the host; set "
                "QT_QPA_PLATFORMTHEME=gtk3 in your session so Qt apps follow GTK.")
        return "info", _(
            "Consistency can't inspect Qt settings from the Flatpak; "
            "Qt apps don't use GTK themes.")
    platform = os.environ.get("QT_QPA_PLATFORMTHEME", "")
    if platform in ("gtk2", "gtk3", "gnome"):
        return "info", _(
            "Qt apps follow GTK through QT_QPA_PLATFORMTHEME={value}").format(
                value=platform)
    if _native_tool_present():
        return "info", _(
            "qt5ct/qt6ct is installed; set QT_QPA_PLATFORMTHEME=gtk3 and "
            "choose the GTK theme in qt5ct.")
    if _native_config_present():
        return "info", _(
            "qt5ct/qt6ct settings found, but the tool isn't installed; "
            "install it and set QT_QPA_PLATFORMTHEME=gtk3 so Qt apps follow GTK.")
    return "info", _(
        "Not covered: Qt apps don't use GTK themes. Install qt5ct or qt6ct "
        "and set QT_QPA_PLATFORMTHEME=gtk3.")