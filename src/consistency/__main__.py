# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""GUI by default; CLI subcommands without importing GTK."""

import sys

from . import __version__


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("status", "apply", "fix", "dark"):
        from .cli import main as cli_main
        return cli_main(args)
    if args and args[0] in ("-h", "--help"):
        from .cli import main as cli_main
        try:
            cli_main(["--help"])
        except SystemExit as exc:
            return int(exc.code or 0)
        return 0
    if args and args[0] in ("--version", "-V"):
        print(f"consistency {__version__}")
        return 0
    from .app import main as app_main
    return app_main()


if __name__ == "__main__":
    sys.exit(main())