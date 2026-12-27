# SPDX-License-Identifier: GPL-3.0-or-later
import contextlib
import io
import json
import unittest

from util import FakeFlatpak, FakeHomeTest, memory_settings

from consistency import cli
from consistency.__main__ import main as cli_entry
from consistency.engine import Engine
from consistency.settings import Settings
from consistency.shell import FakeShell


class CliTest(FakeHomeTest):
    def make_engine(self, **values):
        self.backend = memory_settings(**values)
        return Engine(Settings(self.backend), FakeShell("active"),
                      FakeFlatpak(shared=True))

    def run_cli(self, argv, engine):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv, engine_factory=lambda: engine)
        return code, out.getvalue(), err.getvalue()

    def test_status_text_and_json(self):
        self.make_style("Fluent-Dark")
        eng = self.make_engine()
        code, out, _err = self.run_cli(["status"], eng)
        self.assertEqual(code, 0)
        self.assertIn("GTK 3 apps", out)
        code, out, _err = self.run_cli(["status", "--json"], eng)
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn({"key", "title", "state", "detail"}, [set(item) for item in data])
        self.assertIn("gtk4", {item["key"] for item in data})

    def test_status_is_read_only_and_exits_one_for_problems(self):
        eng = self.make_engine(style="Missing")
        self.backend.writes.clear()
        code, _out, _err = self.run_cli(["status"], eng)
        self.assertEqual(code, 1)
        self.assertEqual(self.backend.writes, [])

    def test_apply_and_dark(self):
        self.make_style("Fluent-Dark", shell=True)
        eng = self.make_engine()
        code, _out, err = self.run_cli(["apply", "Fluent-Dark"], eng)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.backend.values[
            ("org.gnome.desktop.interface", "gtk-theme")], "Fluent-Dark")
        self.assertEqual(self.run_cli(["dark", "off"], eng)[0], 0)
        self.assertEqual(self.backend.values[
            ("org.gnome.desktop.interface", "color-scheme")], "default")
        self.assertEqual(self.run_cli(["dark", "on"], eng)[0], 0)
        self.assertEqual(self.backend.values[
            ("org.gnome.desktop.interface", "color-scheme")], "prefer-dark")

    def test_unknown_theme_is_an_error(self):
        eng = self.make_engine()
        code, _out, err = self.run_cli(["apply", "Nope"], eng)
        self.assertEqual(code, 1)
        self.assertIn("isn't installed", err)

    def test_fix_reports_remaining_problems(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine()
        eng.apply_style("Sys")
        (self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css").write_text("/* v2 */")
        eng.refresh()
        code, out, err = self.run_cli(["fix"], eng)
        self.assertEqual(code, 1)
        self.assertIn("Fixed what it could", err)
        self.assertIn("Repair Copies", err)

    def test_help_and_version_do_not_import_gtk(self):
        import sys
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli_entry(["--help"]), 0)
        self.assertIn("status", out.getvalue())
        self.assertNotIn("gi", sys.modules)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli_entry(["--version"]), 0)
        self.assertIn("consistency", out.getvalue())

    def test_usage_error_exits_two(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                cli.main(["bogus"])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()