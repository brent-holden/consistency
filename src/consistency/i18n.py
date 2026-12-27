# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""gettext scaffolding.

No catalogs are shipped yet; ``_`` returns the English source strings.
The Flatpak build will install catalogs under /app/share/locale later.
"""

from __future__ import annotations

import gettext
from pathlib import Path

from . import paths

DOMAIN = "consistency"


def _locale_dir() -> str:
    if paths.in_flatpak():
        return "/app/share/locale"
    return str(Path(__file__).resolve().parents[2] / "locale")


gettext.bindtextdomain(DOMAIN, _locale_dir())
gettext.textdomain(DOMAIN)
_ = gettext.gettext
ngettext = gettext.ngettext