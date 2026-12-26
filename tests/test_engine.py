# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from util import FakeFlatpak, FakeHomeTest, memory_settings

from consistency import engine, gtk4
from consistency.settings import INTERFACE, USER_THEME_SCHEMA, Settings
from consistency.shell import FakeShell


class EngineTest(FakeHomeTest):
    def make_engine(self, *, shell="active", flatpak=None, **values):
        self.backend = memory_settings(**values)
        self.fp = flatpak or FakeFlatpak()
        self.shell = FakeShell(shell)
        return engine.Engine(Settings(self.backend), self.shell, self.fp)

    def value(self, key, schema=INTERFACE):
        return self.backend.values[(schema, key)]

    def problem_keys(self, eng):
        return {c.key for c in eng.problems()}


class SchemeTest(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(engine.scheme_for("Fluent-Dark"), "prefer-dark")
        self.assertEqual(engine.scheme_for("WhiteSur-Dark-solid"), "prefer-dark")
        self.assertEqual(engine.scheme_for("Orchis-Light-Compact"), "default")
        self.assertIsNone(engine.scheme_for("Darkness"))
        self.assertIsNone(engine.scheme_for("Orchis"))


class ApplyStyleTest(EngineTest):
    def test_applies_everywhere(self):
        self.make_style("Fluent-Dark", shell=True)
        eng = self.make_engine()
        eng.apply_style("Fluent-Dark")
        self.assertEqual(self.value("gtk-theme"), "Fluent-Dark")
        self.assertEqual(gtk4.applied(), "Fluent-Dark")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "Fluent-Dark")
        self.assertEqual(self.fp.calls, [True])
        self.assertEqual(eng.problems(), [])

    def test_shell_left_alone_when_user_themes_is_off(self):
        self.make_style("Fluent-Dark", shell=True)
        eng = self.make_engine(shell="disabled")
        eng.apply_style("Fluent-Dark")
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "")

    def test_applying_again_writes_nothing(self):
        """Every settings write makes open apps reload their theme."""
        self.make_style("Fluent-Dark", shell=True)
        eng = self.make_engine()
        eng.apply_style("Fluent-Dark")
        self.backend.writes.clear()
        eng.apply_style("Fluent-Dark")
        self.assertEqual(self.backend.writes, [])

    def test_unknown_variant_keeps_scheme(self):
        self.make_style("Orchis")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")

    def test_theme_without_gtk4_puts_gtk4_back_to_default(self):
        """Not leaving GTK 4 apps on the previous theme."""
        self.make_style("New-Dark")
        self.make_style("Old-Light", gtk4=False)
        eng = self.make_engine()
        eng.apply_style("New-Dark")
        eng.apply_style("Old-Light")
        self.assertEqual(gtk4.applied(), "")
        self.assertNotIn("gtk4", self.problem_keys(eng))

    def test_default_style_resets_everything(self):
        self.make_style("Fluent-Dark")
        eng = self.make_engine()
        eng.apply_style("Fluent-Dark")
        eng.apply_style("Adwaita")
        self.assertEqual(self.value("gtk-theme"), "Adwaita")
        self.assertEqual(gtk4.applied(), "")
        self.assertEqual(self.value("color-scheme"), "default")

    def test_not_installed(self):
        eng = self.make_engine()
        with self.assertRaises(engine.ApplyError):
            eng.apply_style("Nope")
        self.assertEqual(self.backend.writes, [])

    def test_system_theme_copied_where_flatpak_apps_see_it(self):
        self.make_style("Sys-Dark", root=self.system / "themes")
        eng = self.make_engine()
        eng.apply_style("Sys-Dark")
        self.assertTrue((self.user_themes / "Sys-Dark" / "gtk-3.0" / "gtk.css").is_file())
        self.assertEqual(eng.installed.style("Sys-Dark").location, "user")
        self.assertNotIn("flatpak", self.problem_keys(eng))

    def test_system_theme_not_copied_without_flatpak(self):
        self.make_style("Sys-Dark", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(available=False))
        eng.apply_style("Sys-Dark")
        self.assertFalse((self.user_themes / "Sys-Dark").exists())
        self.assertEqual(self.fp.calls, [])

    def test_failure_rolls_everything_back(self):
        self.make_style("Fluent-Dark", shell=True)
        self.make_style("Before")
        eng = self.make_engine(style="Before")
        gtk4.apply("Before", self.user_themes / "Before")
        self.backend.fail_on.add((INTERFACE, "color-scheme"))
        with self.assertRaises(engine.ApplyError):
            eng.apply_style("Fluent-Dark")
        self.assertEqual(self.value("gtk-theme"), "Before")
        self.assertEqual(gtk4.applied(), "Before")

    def test_flatpak_failure_rolls_back(self):
        self.make_style("Fluent-Dark")
        fp = FakeFlatpak()
        fp.fail = True
        eng = self.make_engine(flatpak=fp)
        with self.assertRaises(engine.ApplyError):
            eng.apply_style("Fluent-Dark")
        self.assertEqual(self.value("gtk-theme"), "Adwaita")
        self.assertEqual(gtk4.applied(), "")


class UndoTest(EngineTest):
    def test_undo_restores_settings_and_gtk4(self):
        self.make_style("A-Light")
        self.make_style("B-Dark", shell=True)
        eng = self.make_engine(style="A-Light", shell="active")
        gtk4.apply("A-Light", self.user_themes / "A-Light")
        before = eng.apply_style("B-Dark")
        eng.restore(before)
        self.assertEqual(self.value("gtk-theme"), "A-Light")
        self.assertEqual(self.value("color-scheme"), "default")
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "")
        self.assertEqual(gtk4.applied(), "A-Light")

    def test_undo_puts_users_own_gtk4_files_back(self):
        self.write(self.config / "gtk-4.0" / "gtk.css", "/* mine */")
        self.make_style("B-Dark")
        eng = self.make_engine()
        before = eng.apply_style("B-Dark")
        eng.restore(before)
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(), "/* mine */")


class StatusTest(EngineTest):
    def test_whitesur_mismatch_regression(self):
        """Regression: GTK 3 on WhiteSur, GTK 4 styles copied as a
        gresource stub (what Looky 1.8 did), Flatpak apps left out:
        Slack showed traffic lights, Files showed round grey buttons."""
        self.make_gresource_style("WhiteSur-Dark")
        self.write(self.config / "gtk-4.0" / "gtk.css",
                   '@import url("resource:///org/gnome/theme/gtk.css");')
        eng = self.make_engine(style="WhiteSur-Dark", scheme="prefer-dark")
        self.assertEqual(self.problem_keys(eng), {"gtk4", "flatpak"})
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertNotIn("resource://", (self.config / "gtk-4.0" / "gtk.css").read_text())

    def test_hand_copied_gtk4_styles_flagged(self):
        self.make_style("Fluent-Dark")
        self.write(self.config / "gtk-4.0" / "gtk.css", "/* copied by hand */")
        eng = self.make_engine(style="Fluent-Dark", scheme="prefer-dark",
                               flatpak=FakeFlatpak(shared=True))
        self.assertEqual(self.problem_keys(eng), {"gtk4"})
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        # the hand-made files are kept in the backup, not deleted
        self.assertEqual((self.config / "gtk-4.0" / ".consistency-backup" / "gtk.css")
                         .read_text(), "/* copied by hand */")

    def test_gtk3_and_gtk4_on_different_themes(self):
        self.make_style("A")
        self.make_style("B")
        gtk4.apply("A", self.user_themes / "A")
        eng = self.make_engine(style="B", flatpak=FakeFlatpak(shared=True))
        self.assertEqual(self.problem_keys(eng), {"gtk4"})

    def test_style_not_installed(self):
        eng = self.make_engine(style="Gone")
        keys = self.problem_keys(eng)
        self.assertIn("gtk3", keys)
        self.assertIn("electron", keys)
        with self.assertRaises(engine.ApplyError):
            eng.fix_all()

    def test_light_dark_mismatch(self):
        self.make_style("Fluent-Dark")
        gtk4.apply("Fluent-Dark", self.user_themes / "Fluent-Dark")
        eng = self.make_engine(style="Fluent-Dark", scheme="default",
                               flatpak=FakeFlatpak(shared=True))
        self.assertEqual(self.problem_keys(eng), {"scheme"})

    def test_shell_mismatch(self):
        self.make_style("Fluent-Dark", shell=True)
        gtk4.apply("Fluent-Dark", self.user_themes / "Fluent-Dark")
        eng = self.make_engine(style="Fluent-Dark", scheme="prefer-dark",
                               flatpak=FakeFlatpak(shared=True), shell="active")
        self.assertEqual(self.problem_keys(eng), {"shell"})
        eng.fix_all()
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "Fluent-Dark")

    def test_shell_missing_is_info_not_problem(self):
        self.make_style("Fluent-Dark", shell=True)
        eng = self.make_engine(shell="missing")
        shell = next(c for c in eng.status() if c.key == "shell")
        self.assertEqual(shell.state, "info")

    def test_theme_in_system_folder_flagged_for_flatpak(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(style="Sys", flatpak=FakeFlatpak(shared=True))
        self.assertIn("flatpak", self.problem_keys(eng))
        eng.fix_all()
        self.assertNotIn("flatpak", self.problem_keys(eng))

    def test_legacy_icons_flagged_and_fixed(self):
        self.make_icons("OldIcons", root=self.home / ".icons")
        eng = self.make_engine(icons="OldIcons")
        self.assertIn("icons", self.problem_keys(eng))
        eng.fix_all()
        self.assertTrue((self.user_icons / "OldIcons" / "index.theme").is_file())
        self.assertNotIn("icons", self.problem_keys(eng))

    def test_without_flatpak_nothing_flatpak_related(self):
        self.make_icons("OldIcons", root=self.home / ".icons")
        self.make_style("Fluent-Dark")
        gtk4.apply("Fluent-Dark", self.user_themes / "Fluent-Dark")
        eng = self.make_engine(style="Fluent-Dark", scheme="prefer-dark", icons="OldIcons",
                               flatpak=FakeFlatpak(available=False))
        self.assertEqual(eng.problems(), [])

    def test_default_everything_is_clean(self):
        eng = self.make_engine()
        self.assertEqual(eng.problems(), [])

    def test_qt_always_listed_as_not_covered(self):
        qt = next(c for c in self.make_engine().status() if c.key == "qt")
        self.assertEqual(qt.state, "info")


class OtherRolesTest(EngineTest):
    def test_icons_cursor_and_default(self):
        self.make_icons("Tela")
        self.make_icons("Bibata", cursors=True)
        eng = self.make_engine()
        eng.apply_icons("Tela")
        eng.apply_cursor("Bibata")
        self.assertEqual(self.value("icon-theme"), "Tela")
        self.assertEqual(self.value("cursor-theme"), "Bibata")
        before = eng.apply_icons("Adwaita")
        self.assertEqual(self.value("icon-theme"), "Adwaita")
        eng.restore(before)
        self.assertEqual(self.value("icon-theme"), "Tela")

    def test_shell_needs_user_themes(self):
        eng = self.make_engine(shell="missing")
        with self.assertRaises(engine.ApplyError):
            eng.apply_shell("X")

    def test_dark_switch(self):
        eng = self.make_engine()
        before = eng.set_dark(True)
        self.assertTrue(eng.current().dark)
        eng.restore(before)
        self.assertFalse(eng.current().dark)


class AccessTest(FakeHomeTest):
    def test_repair_access(self):
        fp = FakeFlatpak(shared=True)
        eng = engine.Engine(Settings(memory_settings()), FakeShell(), fp)
        self.assertFalse(eng.repair_access())
        fp.locked_out = True
        self.assertTrue(eng.repair_access())

    def test_no_flatpak_no_repair(self):
        fp = FakeFlatpak(available=False)
        eng = engine.Engine(Settings(memory_settings()), FakeShell(), fp)
        self.assertFalse(eng.repair_access())
        self.assertEqual(fp.repairs, 0)


if __name__ == "__main__":
    unittest.main()
