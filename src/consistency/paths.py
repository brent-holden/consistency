# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Where things live on the *host*, whether we run natively or in a Flatpak.

Inside the Flatpak, XDG_DATA_HOME and XDG_CONFIG_HOME point into
~/.var/app/<id>, which the desktop never reads.  Everything Consistency
changes has to land in the host's folders instead (the manifest grants
them).  The host's /usr is visible at /run/host/usr (--filesystem=host-os).
"""

from __future__ import annotations

import os
from pathlib import Path


def in_flatpak() -> bool:
    return os.path.exists("/.flatpak-info")


def data_home() -> Path:
    if in_flatpak():
        return Path(os.environ.get("HOST_XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def config_home() -> Path:
    if in_flatpak():
        return Path(os.environ.get("HOST_XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def state_home() -> Path:
    """Consistency's own records (private to the app inside the Flatpak)."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "consistency"


def themes_dir() -> Path:
    """GTK and Shell themes.  Flatpak apps can be given this folder."""
    return data_home() / "themes"


def icons_dir() -> Path:
    """Icon and cursor themes.  Flatpak shows this folder to every app."""
    return data_home() / "icons"


def legacy_themes_dir() -> Path:
    return Path.home() / ".themes"


def legacy_icons_dir() -> Path:
    return Path.home() / ".icons"


def system_share_dirs() -> list[Path]:
    """The host's shared data folders (themes and icons for all users)."""
    if os.environ.get("CONSISTENCY_SYSTEM_SHARE"):   # tests
        return [Path(p) for p in os.environ["CONSISTENCY_SYSTEM_SHARE"].split(":") if p]
    if in_flatpak():
        return [Path("/run/host/usr/share"), Path("/run/host/usr/local/share")]
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(p) for p in dirs.split(":") if p]


def gtk4_config_dir() -> Path:
    return config_home() / "gtk-4.0"


def flatpak_overrides_dir() -> Path:
    return data_home() / "flatpak" / "overrides"
