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


def gtk3_config_dir() -> Path:
    """~/.config/gtk-3.0: settings.ini decides GTK 3's light/dark variant."""
    return config_home() / "gtk-3.0"


def flatpak_overrides_dir() -> Path:
    return data_home() / "flatpak" / "overrides"


def resolve_host_path(path) -> Path:
    """Map a host path to where it is visible in this runtime.

    Inside the Flatpak the host's /usr is mounted at /run/host/usr; outside
    it, /run/host paths are not used.  Records stay valid across modes.
    """
    p = Path(path)
    text = str(p)
    if in_flatpak():
        for prefix in ("/usr/local", "/usr"):
            if text == prefix or text.startswith(prefix + "/"):
                return Path("/run/host" + text)
    else:
        for prefix in ("/run/host/usr/local", "/run/host/usr"):
            if text == prefix or text.startswith(prefix + "/"):
                return Path(text[len("/run/host"):])
    return p


def _under_any(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    for root in roots:
        try:
            if resolved.is_relative_to(root.resolve()):
                return True
        except (OSError, RuntimeError, ValueError):
            continue
    return False


def is_copy_source(path, kind: str) -> bool:
    """Whether ``path`` is a legitimate original for a Flatpak copy.

    User theme/icon folders are deliberately excluded: a copy made from
    another user copy would be unmanaged and could be deleted.
    """
    if kind == "themes":
        roots = [legacy_themes_dir()] + [d / "themes" for d in system_share_dirs()]
    elif kind == "icons":
        roots = [legacy_icons_dir()] + [d / "icons" for d in system_share_dirs()]
    else:
        return False
    return _under_any(resolve_host_path(path), roots)


def is_theme_source(path) -> bool:
    """Whether ``path`` is a discovered theme folder.

    Unlike :func:`is_copy_source`, this accepts the path lexically: a theme
    folder may be a symlink to somewhere else (a developer checkout, for
    example) and is still the theme the user picked.  ``..`` is normalized
    but the final symlink target is not resolved.
    """
    lexical = Path(os.path.normpath(str(resolve_host_path(path))))
    roots = [Path(os.path.normpath(str(root))) for root in
             ([themes_dir(), legacy_themes_dir()]
              + [d / "themes" for d in system_share_dirs()])]
    for root in roots:
        try:
            lexical.relative_to(root)
            return True
        except ValueError:
            continue
    return False
