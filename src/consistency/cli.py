# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Command-line control for Consistency.

All writes go through :class:`consistency.engine.Engine`; ``status`` is
read-only.  This module deliberately imports no GTK, so it works headless.
"""

from __future__ import annotations

import argparse
import json
import sys

from .engine import ApplyError, Engine
from .i18n import _, ngettext


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="consistency",
        description=_("Use one GTK theme for every app."))
    sub = parser.add_subparsers(dest="command")
    status = sub.add_parser("status", help=_("show which apps match"))
    status.add_argument("--json", action="store_true",
                        help=_("machine-readable output"))
    apply_parser = sub.add_parser("apply", help=_("apply a GTK theme"))
    apply_parser.add_argument("theme", help=_("theme name"))
    sub.add_parser("fix", help=_("make every app match the current theme"))
    dark = sub.add_parser("dark", help=_("turn the dark style on or off"))
    dark.add_argument("mode", choices=("on", "off"))
    return parser


def main(argv=None, engine_factory=None) -> int:
    args = _parser().parse_args(argv)
    if not args.command:
        _parser().print_help(sys.stderr)
        return 2
    factory = engine_factory or Engine
    try:
        engine = factory()
        if args.command == "status":
            checks = engine.status()
            if args.json:
                print(json.dumps([
                    {"key": c.key, "title": c.title, "state": c.state,
                     "detail": c.detail} for c in checks
                ], indent=1))
            else:
                for check in checks:
                    print(f"{check.title}: {check.state}: {check.detail}")
            return 1 if any(c.state == "problem" for c in checks) else 0
        if args.command == "apply":
            engine.apply_style(args.theme)
            return 0
        if args.command == "fix":
            engine.fix_all()
            remaining = engine.problems()
            if not remaining:
                print(_("Every app now matches"))
                return 0
            print(ngettext("Fixed what it could; {n} thing still doesn't match",
                           "Fixed what it could; {n} things still don't match",
                           len(remaining)).format(n=len(remaining)),
                  file=sys.stderr)
            for check in remaining:
                print(f"{check.title}: {check.detail}", file=sys.stderr)
            return 1
        if args.command == "dark":
            engine.set_dark(args.mode == "on")
            return 0
    except ApplyError as exc:
        print(f"consistency: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 (reported to the user)
        print(f"consistency: {exc}", file=sys.stderr)
        return 1
    return 2