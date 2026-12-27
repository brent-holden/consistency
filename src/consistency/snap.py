# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Read-only Snap theming guidance.

Snap apps get themes from theme snaps; Consistency does not manage them.
Inside the Flatpak the host's Snap installation may be invisible, so it is
never reported as absent just because the sandbox cannot see it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from . import paths
from .i18n import _


def status() -> tuple[str, str]:
    """Always informational; never runs ``snap`` or writes anything."""
    if paths.in_flatpak():
        if Path("/run/host/snap").exists() \
                or Path("/run/host/usr/bin/snap").exists():
            return "info", _(
                "Snap is present on the host; Snap apps use theme snaps, "
                "which Consistency doesn't manage.")
        return "info", _(
            "Consistency can't inspect Snap from the Flatpak.")
    if shutil.which("snap") or Path("/snap").is_dir():
        return "info", _(
            "Snap apps get themes from theme snaps (gtk-common-themes); "
            "Consistency doesn't manage them.")
    return "info", _("Snap isn't in use")