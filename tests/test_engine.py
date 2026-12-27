# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import shutil
import unittest
from pathlib import Path

from util import FakeFlatpak, FakeHomeTest, memory_settings

from consistency import engine, gtk4, paths, themes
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

    def test_style_without_shell_part_leaves_shell_choice(self):
        self.make_style("With-Shell", shell=True)
        self.make_style("No-Shell")
        eng = self.make_engine()
        eng.apply_style("With-Shell")
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "With-Shell")
        eng.apply_style("No-Shell")
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "With-Shell")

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


class CssSchemeTest(EngineTest):
    def test_dark_css_sets_prefer_dark_without_a_dark_name(self):
        d = self.make_style("Nordic")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #2e3440;")
        eng = self.make_engine()
        eng.apply_style("Nordic")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")

    def test_light_css_sets_default(self):
        d = self.make_style("Paper")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #fafafa;")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Paper")
        self.assertEqual(self.value("color-scheme"), "default")

    def test_dark_only_theme_with_gtk_dark_css_is_dark(self):
        d = self.make_style("Polar")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #202020;")
        self.write(d / "gtk-3.0" / "gtk-dark.css",
                   "@define-color theme_bg_color #101010;")
        eng = self.make_engine()
        eng.apply_style("Polar")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")

    def test_dual_variant_theme_leaves_scheme_alone(self):
        d = self.make_style("DayNight")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #fafafa;"
                   "@media (prefers-color-scheme: dark) {"
                   "@define-color theme_bg_color #202020; }")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("DayNight")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")

    def test_css_import_with_nul_does_not_break_status(self):
        d = self.make_style("NulImport")
        self.write(d / "gtk-3.0" / "gtk.css",
                   '@import url("foo\x00bar.css");\n'
                   "@define-color theme_bg_color #2e3440;")
        eng = self.make_engine()
        eng.apply_style("NulImport")
        self.assertEqual(self.value("color-scheme"), "prefer-dark")
        self.assertIsNotNone(eng.status())

    def test_name_variant_selects_matching_css_variant(self):
        d = self.make_style("Thing-Light")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #fafafa;"
                   "@media (prefers-color-scheme: dark) {"
                   "@define-color theme_bg_color #202020; }")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Thing-Light")
        self.assertEqual(self.value("color-scheme"), "default")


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

    def test_style_not_installed_still_reports_gtk4(self):
        eng = self.make_engine(style="Gone")
        checks = {c.key: c for c in eng.status()}
        self.assertIn("gtk4", checks)
        self.assertEqual(checks["gtk4"].state, "info")
        gtk4.apply("Old", self.make_style("Old"))
        eng = self.make_engine(style="Gone")
        checks = {c.key: c for c in eng.status()}
        self.assertEqual(checks["gtk4"].state, "problem")

    def test_status_always_emits_every_key(self):
        expected = {"gtk3", "gtk4", "electron", "flatpak", "icons", "cursor",
                    "shell", "scheme", "qt", "snap"}
        for values in ({}, {"style": "Gone"},
                       {"icons": "Missing-Icons", "cursor": "Missing-Cursor"},
                       {"style": "Gone", "icons": "Missing-Icons",
                        "cursor": "Missing-Cursor"}):
            eng = self.make_engine(**values)
            self.assertEqual({c.key for c in eng.status()}, expected)
        eng = self.make_engine(flatpak=FakeFlatpak(available=False))
        self.assertEqual({c.key for c in eng.status()}, expected)

    def test_missing_icon_and_cursor_themes_are_problems(self):
        eng = self.make_engine(icons="No-Icons", cursor="No-Cursor")
        self.assertEqual(self.problem_keys(eng), {"icons", "cursor"})
        with self.assertRaises(engine.ApplyError):
            eng.fix_all()

    def test_light_dark_mismatch(self):
        self.make_style("Fluent-Dark")
        gtk4.apply("Fluent-Dark", self.user_themes / "Fluent-Dark")
        eng = self.make_engine(style="Fluent-Dark", scheme="default",
                               flatpak=FakeFlatpak(shared=True))
        self.assertEqual(self.problem_keys(eng), {"scheme"})

    def test_shell_is_independent(self):
        self.make_style("Fluent-Dark", shell=True)
        gtk4.apply("Fluent-Dark", self.user_themes / "Fluent-Dark")
        eng = self.make_engine(style="Fluent-Dark", scheme="prefer-dark",
                               flatpak=FakeFlatpak(shared=True), shell="active")
        shell = next(c for c in eng.status() if c.key == "shell")
        self.assertEqual(shell.state, "info")
        self.assertIn("set separately", shell.detail)
        self.assertNotIn("shell", self.problem_keys(eng))
        eng.fix_all()
        self.assertEqual(self.value("name", USER_THEME_SCHEMA), "")

    def test_shell_unknown_is_info(self):
        eng = self.make_engine(shell="unknown")
        self.backend.set(USER_THEME_SCHEMA, "name", "SomeShell")
        eng.refresh()
        shell = next(c for c in eng.status() if c.key == "shell")
        self.assertEqual(shell.state, "info")
        self.assertIn("GNOME Shell isn't reachable", shell.detail)
        self.assertNotIn("shell", self.problem_keys(eng))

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


class CopyMaintenanceTest(EngineTest):
    def apply_system(self, name="Sys", flatpak=None):
        self.make_style(name, root=self.system / "themes")
        eng = self.make_engine(flatpak=flatpak or FakeFlatpak(shared=True))
        eng.apply_style(name)
        return eng, self.user_themes / name

    def test_undo_restores_sharing_and_leaves_copies(self):
        fp = FakeFlatpak(shared=True)
        eng, copy = self.apply_system(flatpak=fp)
        before = eng.snapshot()
        eng.set_flatpak_shared(False)
        self.assertFalse(fp.shared())
        self.assertTrue(copy.is_dir())
        eng.restore(before)
        self.assertTrue(fp.shared())
        self.assertTrue(copy.is_dir())
        self.assertIn("themes/Sys", eng._read_copies()["copies"])

    def test_undo_leaves_copies(self):
        fp = FakeFlatpak()
        eng, copy = self.apply_system(flatpak=fp)
        # the snapshot returned by apply is the state before that change
        self.make_style("Other")
        eng.refresh()
        before = eng.apply_style("Other")
        self.assertTrue(copy.is_dir())
        eng.restore(before)
        self.assertTrue(copy.is_dir())
        self.assertIn("themes/Sys", eng._read_copies()["copies"])

    def test_metadata_preserving_edit_survives_cleanup_and_repair(self):
        eng, copy = self.apply_system()
        target = copy / "gtk-3.0" / "gtk.css"
        info = target.stat()
        target.write_text("X" * info.st_size)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        eng.apply_style("Adwaita")
        self.assertEqual(eng.cleanup_copies(), (0, 1))
        self.assertTrue(copy.is_dir())
        self.assertEqual(eng.repair_copies(), (0, 1))
        self.assertTrue(copy.is_dir())

    def test_untracked_destination_is_not_adopted(self):
        self.make_style("Sys", root=self.system / "themes")
        dest = self.user_themes / "Sys"
        dest.mkdir(parents=True)
        (dest / "mine").write_text("mine")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        self.assertEqual((dest / "mine").read_text(), "mine")
        self.assertEqual(eng._read_copies()["copies"], {})

    def test_very_long_theme_name_can_be_copied_and_cleaned(self):
        name = "L" * 250
        self.make_style(name, root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style(name)
        self.assertTrue((self.user_themes / name / "gtk-3.0" / "gtk.css").is_file())
        eng.apply_style("Adwaita")
        self.assertEqual(eng.cleanup_copies(), (1, 0))
        self.assertFalse((self.user_themes / name).exists())

    def test_copy_failure_does_not_remove_destination(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        dest = self.user_themes / "Sys"
        real = engine.shutil.copytree

        def fail(src, dst, **kwargs):
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "user").write_text("keep")
            raise OSError("boom")

        engine.shutil.copytree = fail
        try:
            with self.assertRaises(engine.ApplyError):
                eng.apply_style("Sys")
        finally:
            engine.shutil.copytree = real
        self.assertEqual((dest / "user").read_text(), "keep")
        self.assertEqual(eng._read_copies()["copies"], {})

    def test_post_publication_edit_is_not_blessed(self):
        eng, copy = self.apply_system()
        real = engine.os.replace

        # apply again after removing the copy, editing it right after the
        # atomic rename publishes it
        shutil.rmtree(copy)
        eng.refresh()
        dest = copy

        def edit_after(src, dst):
            real(src, dst)
            if Path(dst) == dest:
                (dest / "gtk-3.0" / "gtk.css").write_text("/* edited after */")

        engine.os.replace = edit_after
        try:
            eng._copy_into(eng.installed.style("Sys"),
                           eng._copy_root("themes"), "themes")
        finally:
            engine.os.replace = real
        record = eng._read_copies()["copies"]["themes/Sys"]
        self.assertNotEqual(record["copy_hash"], themes.tree_hash(dest))
        eng.apply_style("Adwaita")
        self.assertEqual(eng.cleanup_copies(), (0, 1))
        self.assertTrue(dest.is_dir())

    def test_cleanup_removes_only_unused_unchanged_copies(self):
        for name in ("Sys-A", "Sys-B", "Sys-C", "Sys-D"):
            self.make_style(name, root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        for name in ("Sys-A", "Sys-B", "Sys-C", "Sys-D"):
            eng.apply_style(name)
        eng.apply_style("Sys-A")
        (self.user_themes / "Sys-C" / "gtk-3.0" / "gtk.css").write_text("modified")
        shutil.rmtree(self.system / "themes" / "Sys-D")
        removed, skipped = eng.cleanup_copies()
        self.assertEqual((removed, skipped), (1, 2))
        self.assertTrue((self.user_themes / "Sys-A").is_dir())
        self.assertFalse((self.user_themes / "Sys-B").exists())
        self.assertTrue((self.user_themes / "Sys-C").is_dir())
        self.assertTrue((self.user_themes / "Sys-D").is_dir())
        self.assertEqual(set(eng._read_copies()["copies"]),
                         {"themes/Sys-A", "themes/Sys-C", "themes/Sys-D"})

    def test_cleanup_keeps_default_named_legacy_icon_copy(self):
        legacy = self.make_icons("Adwaita", root=self.home / ".icons")
        (legacy / "cursors").mkdir(exist_ok=True)
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.fix_all()
        copy = self.user_icons / "Adwaita"
        self.assertTrue(copy.is_dir())
        self.assertIn("icons/Adwaita", eng._read_copies()["copies"])
        self.assertEqual(eng.cleanup_copies(), (0, 0))
        self.assertTrue(copy.is_dir())
        self.assertIn("icons/Adwaita", eng._read_copies()["copies"])

    def test_cleanup_aborts_when_in_use_changes(self):
        for name in ("Sys-A", "Sys-B"):
            self.make_style(name, root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        for name in ("Sys-A", "Sys-B"):
            eng.apply_style(name)
        eng.apply_style("Adwaita")
        calls = {"n": 0}
        real = eng._in_use_copies

        def changing():
            calls["n"] += 1
            return set() if calls["n"] == 1 else {"themes/Sys-A"}

        eng._in_use_copies = changing
        try:
            self.assertEqual(eng.cleanup_copies(), (0, 0))
        finally:
            eng._in_use_copies = real
        self.assertTrue((self.user_themes / "Sys-A").is_dir())
        self.assertTrue((self.user_themes / "Sys-B").is_dir())

    def test_repair_updates_stale_and_recreates_missing(self):
        eng, copy = self.apply_system()
        source_css = self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css"
        source_css.write_text("/* new source */")
        self.assertEqual(eng.repair_copies(), (1, 0))
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(), "/* new source */")
        shutil.rmtree(copy)
        self.assertEqual(eng.repair_copies(), (1, 0))
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(), "/* new source */")

    def test_repair_leaves_modified_copy(self):
        eng, copy = self.apply_system()
        target = copy / "gtk-3.0" / "gtk.css"
        target.write_text("/* mine */")
        self.assertEqual(eng.repair_copies(), (0, 1))
        self.assertEqual(target.read_text(), "/* mine */")

    def test_source_change_during_copy_is_retried(self):
        self.make_style("Sys", root=self.system / "themes")
        source_css = self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css"
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        real = engine.shutil.copytree
        calls = {"n": 0}

        def changing(src, dst, *args, **kwargs):
            result = real(src, dst, *args, **kwargs)
            if calls["n"] == 0:
                source_css.write_text("/* v2 */")
            calls["n"] += 1
            return result

        engine.shutil.copytree = changing
        try:
            eng.apply_style("Sys")
        finally:
            engine.shutil.copytree = real
        copy_css = self.user_themes / "Sys" / "gtk-3.0" / "gtk.css"
        self.assertEqual(copy_css.read_text(), "/* v2 */")
        record = eng._read_copies()["copies"]["themes/Sys"]
        self.assertEqual(
            record["source_fp"],
            eng._copy_fingerprint("themes", self.system / "themes" / "Sys"))
        self.assertEqual(eng.repair_copies(), (0, 0))

    def test_symlinked_theme_root_repair_detects_target_changes(self):
        real = self.make_style("Real", root=self.home / ".themes")
        linked = self.home / ".themes" / "Linked"
        linked.symlink_to(real, target_is_directory=True)
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Linked")
        copy = self.user_themes / "Linked"
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(),
                         "/* Real gtk3 */")
        (real / "gtk-3.0" / "gtk.css").write_text("/* v2 */")
        self.assertEqual(eng.repair_copies(), (1, 0))
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(), "/* v2 */")

    def test_repair_skips_file_and_dangling_symlink(self):
        eng, copy = self.apply_system()
        shutil.rmtree(copy)
        copy.write_text("a file")
        self.assertEqual(eng.repair_copies(), (0, 1))
        self.assertEqual(copy.read_text(), "a file")
        copy.unlink()
        copy.symlink_to(self.home / "nowhere")
        self.assertEqual(eng.repair_copies(), (0, 1))
        self.assertTrue(copy.is_symlink())

    def test_malformed_records_are_ignored(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        stray = self.user_themes / "Stray"
        stray.mkdir(parents=True)
        (stray / "keep").write_text("keep")
        source = str(self.system / "themes" / "Sys")
        state = paths.state_home()
        state.mkdir(parents=True, exist_ok=True)
        records = {
            "themes/Stray": {"source": "", "copy_hash": "x"},
            "themes/Rel": {"source": ".", "copy_hash": "x"},
            "themes/Outside": {"source": "/etc", "copy_hash": "x"},
            "themes/Bad": {"source": source, "copy_hash": 3},
            "../evil": {"source": source},
            "themes/NulSource": {"source": source + "\x00x", "copy_hash": "x"},
            "themes/SurrogateSource": {"source": source + "\ud800",
                                       "copy_hash": "x"},
            "themes/Nul\x00Name": {"source": source, "copy_hash": "x"},
            "themes/Surrogate\ud800Name": {"source": source, "copy_hash": "x"},
        }
        (state / "copies.json").write_text(
            json.dumps({"themes": ["Stray"], "copies": records}))
        self.assertFalse(paths.is_copy_source(source + "\x00x", "themes"))
        self.assertFalse(paths.is_copy_source(source + "\ud800", "themes"))
        self.assertFalse(eng.has_copy_records())
        self.assertEqual(eng.cleanup_copies(), (0, 0))
        self.assertTrue((stray / "keep").is_file())
        self.assertEqual(eng.repair_copies(), (0, 0))
        self.assertTrue((stray / "keep").is_file())
        self.assertEqual(eng._read_copies()["copies"], {})

    def test_fix_all_leaves_modified_copy(self):
        # B1: a user-replaced theme copy is forgotten (record only) and
        # treated as the user's own theme; the files are never touched.
        eng, copy = self.apply_system()
        target = copy / "gtk-3.0" / "gtk.css"
        target.write_text("/* mine */")
        eng.fix_all()
        self.assertEqual(target.read_text(), "/* mine */")
        self.assertNotIn("themes/Sys", eng._read_copies()["copies"])
        self.assertEqual(eng.problems(), [])


class CopyStateTest(EngineTest):
    def apply_system(self, name="Sys"):
        self.make_style(name, root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style(name)
        return eng, self.user_themes / name

    def test_apply_does_not_self_heal_stale_copy(self):
        eng, copy = self.apply_system()
        (self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css").write_text("/* v2 */")
        (self.system / "themes" / "Sys" / "gtk-4.0" / "gtk.css").write_text("/* v2 */")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "stale")
        eng.apply_style("Sys")
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(),
                         "/* Sys gtk3 */")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "stale")
        self.assertEqual(self.problem_keys(eng), {"flatpak", "gtk4"})

    def test_modified_copy_with_missing_source_is_ok(self):
        eng, copy = self.apply_system()
        (copy / "gtk-3.0" / "gtk.css").write_text("/* mine */")
        shutil.rmtree(self.system / "themes" / "Sys")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "ok")
        self.assertNotIn("flatpak", self.problem_keys(eng))

    def test_touched_copy_with_changed_source_is_stale(self):
        eng, copy = self.apply_system()
        target = copy / "gtk-3.0" / "gtk.css"
        info = target.stat()
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
        (self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css").write_text("/* v2 */")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "stale")

    def test_metadata_preserving_edit_with_changed_source_is_modified(self):
        eng, copy = self.apply_system()
        target = copy / "gtk-3.0" / "gtk.css"
        info = target.stat()
        target.write_text("X" * info.st_size)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        (self.system / "themes" / "Sys" / "gtk-3.0" / "gtk.css").write_text("/* v2 */")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "modified")
        flatpak = next(c for c in eng.status() if c.key == "flatpak")
        self.assertIn("changed", flatpak.detail)

    def test_copy_path_file_is_blocked_then_missing(self):
        eng, copy = self.apply_system()
        shutil.rmtree(copy)
        copy.write_text("a file")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "blocked")
        copy.unlink()
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "missing")

    def test_copy_path_dangling_symlink_is_blocked_then_missing(self):
        eng, copy = self.apply_system()
        shutil.rmtree(copy)
        copy.symlink_to(self.home / "nowhere")
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "blocked")
        copy.unlink()
        eng.refresh()
        self.assertEqual(eng._copy_state("themes", "Sys"), "missing")

    def test_no_record_blocked_path_and_fix_after_move(self):
        self.make_style("Sys", root=self.system / "themes")
        blocked = self.user_themes / "Sys"
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_text("a file")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        self.assertIn("flatpak", self.problem_keys(eng))
        blocked.unlink()
        eng.refresh()
        eng.fix_all()
        self.assertNotIn("flatpak", self.problem_keys(eng))
        self.assertTrue((self.user_themes / "Sys" / "gtk-3.0" / "gtk.css").is_file())

    def test_default_style_ignores_blocking_path(self):
        blocked = self.user_themes / "Adwaita"
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_text("a file")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        self.assertNotIn("flatpak", self.problem_keys(eng))


class WatchPathsTest(EngineTest):
    def test_watch_paths_cover_theme_and_missing_parents(self):
        self.make_style("Mine")
        eng = self.make_engine(style="Mine")
        paths = eng.watch_paths(eng.current())
        self.assertIn(self.user_themes / "Mine", paths)
        self.assertIn(self.user_themes / "Mine" / "gtk-4.0", paths)
        self.data.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(self.user_themes)
        paths = eng.watch_paths(eng.current())
        self.assertIn(self.data, paths)

    def test_missing_data_home_under_config_home_is_covered(self):
        os.environ["XDG_DATA_HOME"] = str(self.config / "data")
        self.config.mkdir(parents=True, exist_ok=True)
        eng = self.make_engine()
        paths = eng.watch_paths(eng.current())
        self.assertIn(self.config, paths)

    def test_symlinked_theme_dir_to_home_is_not_watched(self):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "themes").symlink_to(self.home, target_is_directory=True)
        eng = self.make_engine()
        paths = eng.watch_paths(eng.current())
        self.assertFalse(any(p == self.home or p in self.home.parents
                             for p in paths))

    def test_ancestor_xdg_base_is_not_watched(self):
        os.environ["XDG_DATA_HOME"] = str(self.home / "..")
        eng = self.make_engine()
        paths = eng.watch_paths(eng.current())
        self.assertFalse(any(p == self.home or p in self.home.parents
                             for p in paths))

    def test_dotdot_xdg_does_not_watch_home(self):
        (self.home / "foo").mkdir()
        os.environ["XDG_DATA_HOME"] = str(self.home / "foo" / ".." / "data")
        eng = self.make_engine()
        paths = eng.watch_paths(eng.current())
        self.assertFalse(any(p == self.home for p in paths))

    def test_symlinked_xdg_does_not_watch_home(self):
        link = self.home / "home-link"
        link.symlink_to(self.home, target_is_directory=True)
        os.environ["XDG_DATA_HOME"] = str(link / "data")
        eng = self.make_engine()
        paths = eng.watch_paths(eng.current())
        self.assertFalse(any(p == self.home for p in paths))

    def test_preview_palette_uses_variant_colors(self):
        d = self.make_style("Mine")
        self.write(d / "gtk-3.0" / "gtk.css",
                   "@define-color theme_bg_color #123456;")
        eng = self.make_engine(style="Mine")
        eng.refresh()
        colors = eng.preview_palette(eng.current())
        self.assertIn(("theme_bg_color", "#123456"), colors)


class CopyIdentityTest(EngineTest):
    def test_replaced_copy_is_forgotten_and_user_gtk4_applied(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        shutil.rmtree(copy)
        self.write(copy / "gtk-3.0" / "gtk.css", "/* user theme */")
        self.write(copy / "gtk-4.0" / "gtk.css", "/* user gtk4 */")
        eng.refresh()
        record = eng._copy_record("themes", "Sys")
        self.assertIsNotNone(record)
        self.assertFalse(eng._copy_identity_matches("themes", "Sys", record, copy))
        gtk4_check = next(c for c in eng.status() if c.key == "gtk4")
        self.assertEqual(gtk4_check.state, "problem")
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* user gtk4 */")
        self.assertIsNone(eng._copy_record("themes", "Sys"))
        self.assertEqual(eng.problems(), [])

    def test_failed_forced_apply_is_retried(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        (copy / "gtk-4.0" / "gtk.css").write_text("/* user gtk4 */")
        real_apply = engine.gtk4.apply
        calls = {"n": 0}

        def fail_once(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                (self.config / "gtk-4.0" / "gtk.css").write_text("/* partial */")
                raise engine.gtk4.Gtk4Error("boom")
            return real_apply(*args, **kwargs)

        engine.gtk4.apply = fail_once
        try:
            with self.assertRaises(engine.ApplyError):
                eng.fix_all()
        finally:
            engine.gtk4.apply = real_apply
        # The record was not forgotten; the retry must still be safe even
        # though the guarded rollback already repaired the config.
        self.assertIsNotNone(eng._copy_record("themes", "Sys"))
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* user gtk4 */")
        self.assertEqual(eng._gtk4_pending(), "")
        self.assertIsNone(eng._copy_record("themes", "Sys"))

    def test_symlinked_theme_outside_roots_is_not_reapplied_every_time(self):
        outside = self.home / "outside"
        self.make_style("Outside", root=outside)
        link = self.home / ".themes" / "Outside"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside / "Outside", target_is_directory=True)
        eng = self.make_engine(flatpak=FakeFlatpak(available=False))
        eng.refresh()
        eng.apply_style("Outside")
        real_apply = engine.gtk4.apply
        calls = {"n": 0}

        def counting(*args, **kwargs):
            calls["n"] += 1
            return real_apply(*args, **kwargs)

        engine.gtk4.apply = counting
        try:
            eng.apply_style("Outside")
        finally:
            engine.gtk4.apply = real_apply
        self.assertEqual(calls["n"], 0)

    def test_pending_other_theme_is_a_problem_and_fix_clears_it(self):
        self.make_style("A")
        self.make_style("B")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("B")
        eng._mark_gtk4_pending("A")
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.fix_all()
        self.assertEqual(eng._gtk4_pending(), "")
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* B gtk4 */")
        self.assertEqual(eng.problems(), [])

    def test_pending_marker_is_a_problem_and_fix_clears_it(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        shutil.rmtree(self.user_themes / "Sys")
        (self.config / "gtk-4.0" / "gtk.css").write_text("/* partial */")
        eng._mark_gtk4_pending("Sys")
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* Sys gtk4 */")
        self.assertEqual(eng._gtk4_pending(), "")
        self.assertEqual(eng.problems(), [])

    def test_incomplete_install_is_a_problem_and_fix_repairs(self):
        self.make_style("Mine")
        eng = self.make_engine()
        eng.apply_style("Mine")
        (self.config / "gtk-4.0" / "gtk.css").unlink()
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* Mine gtk4 */")
        self.assertEqual(eng.problems(), [])

    def test_replaced_copy_without_gtk4_forgets_record(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        shutil.rmtree(copy)
        self.write(copy / "gtk-3.0" / "gtk.css", "/* user gtk3 */")
        eng.refresh()
        eng.fix_all()
        self.assertIsNone(eng._copy_record("themes", "Sys"))
        self.assertEqual((copy / "gtk-3.0" / "gtk.css").read_text(),
                         "/* user gtk3 */")
        self.assertEqual(eng.problems(), [])

    def test_legacy_theme_reapplies_when_source_path_changes(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(available=False))
        eng.apply_style("Sys")
        legacy = self.make_style("Sys", root=self.home / ".themes")
        (legacy / "gtk-4.0" / "gtk.css").write_text("/* legacy gtk4 */")
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.apply_style("Sys")
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* legacy gtk4 */")

    def test_deleted_user_copy_reapplies_system_source(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        (copy / "gtk-4.0" / "gtk.css").write_text("/* user gtk4 */")
        eng.refresh()
        eng.fix_all()   # forgets the replaced copy and applies user styles
        shutil.rmtree(copy)
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.apply_style("Sys")
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* Sys gtk4 */")

    def test_system_theme_moved_between_roots_reapplies(self):
        other = self.home / "other-share"
        self.make_style("Sys", root=self.system / "themes")
        os.environ["CONSISTENCY_SYSTEM_SHARE"] = f"{self.system}:{other}"
        eng = self.make_engine(flatpak=FakeFlatpak(available=False))
        eng.apply_style("Sys")
        shutil.copytree(self.system / "themes" / "Sys", other / "themes" / "Sys")
        (other / "themes" / "Sys" / "gtk-4.0" / "gtk.css").write_text(
            "/* other gtk4 */")
        shutil.rmtree(self.system / "themes" / "Sys")
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.apply_style("Sys")
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* other gtk4 */")

    def test_default_revert_marks_pending_and_recovers(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        real_revert = engine.gtk4.revert

        def fail_revert():
            (self.config / "gtk-4.0" / "gtk.css").unlink()
            raise OSError("boom")

        engine.gtk4.revert = fail_revert
        try:
            with self.assertRaises(OSError):
                eng._apply_gtk4(None)
        finally:
            engine.gtk4.revert = real_revert
        self.assertEqual(eng._gtk4_pending(), "Adwaita")
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.apply_style("Adwaita")
        self.assertEqual(eng._gtk4_pending(), "")
        self.assertEqual(eng.problems(), [])

    def test_pending_default_restores_crash_backup(self):
        cfg = self.config / "gtk-4.0"
        backup = cfg / ".consistency-backup"
        self.write(backup / "gtk.css", "/* user */")
        self.write(cfg / "gtk.css", "/* partial */")
        self.write(cfg / ".consistency-installing.json",
                   json.dumps({"theme": "Adwaita", "processed": ["gtk.css"]}))
        eng = self.make_engine()
        eng._mark_gtk4_pending("Adwaita")
        eng.apply_style("Adwaita")
        self.assertEqual((cfg / "gtk.css").read_text(), "/* user */")
        self.assertFalse(backup.exists())
        self.assertEqual(eng._gtk4_pending(), "")

    def test_repair_does_not_apply_adwaita_when_default(self):
        self.make_style("Adwaita", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng._mark_gtk4_pending("Adwaita")
        eng.repair_copies()
        self.assertEqual(gtk4.applied(), "")
        self.assertNotIn("gtk4", self.problem_keys(eng))
        # Also when the default-named copy itself was repaired.
        eng._copy_into(eng.installed.style("Adwaita"),
                       eng._copy_root("themes"), "themes")
        (self.system / "themes" / "Adwaita" / "gtk-3.0" / "gtk.css").write_text(
            "/* v2 */")
        eng.repair_copies()
        self.assertEqual(gtk4.applied(), "")
        self.assertNotIn("gtk4", self.problem_keys(eng))

    def test_pending_apply_is_honored_by_repair(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        (copy / "gtk-4.0" / "gtk.css").write_text("/* user gtk4 */")
        real_apply = engine.gtk4.apply
        calls = {"n": 0}

        def fail_once(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise engine.gtk4.Gtk4Error("boom")
            return real_apply(*args, **kwargs)

        engine.gtk4.apply = fail_once
        try:
            with self.assertRaises(engine.ApplyError):
                eng.fix_all()
        finally:
            engine.gtk4.apply = real_apply
        eng._mark_gtk4_pending("Sys")
        eng.repair_copies()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* user gtk4 */")
        self.assertEqual(eng._gtk4_pending(), "")

    def test_name_only_user_copy_reapplies_current_theme(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        copy = self.user_themes / "Sys"
        (copy / "gtk-4.0" / "gtk.css").write_text("/* user gtk4 */")
        state = paths.state_home()
        state.mkdir(parents=True, exist_ok=True)
        (state / "copies.json").write_text(
            json.dumps({"themes": ["Sys"], "icons": []}))
        eng.refresh()
        self.assertIn("gtk4", self.problem_keys(eng))
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* user gtk4 */")
        self.assertEqual(eng.problems(), [])

    def test_restore_does_not_write_copies_json(self):
        self.make_style("Sys", root=self.system / "themes")
        self.make_style("Other")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        before = eng.snapshot()
        eng.apply_style("Other")
        copy = self.user_themes / "Sys"
        (copy / "gtk-4.0" / "gtk.css").write_text("/* user gtk4 */")
        eng.refresh()
        copies_json = paths.state_home() / "copies.json"
        before_bytes = copies_json.read_bytes()
        eng.restore(before)
        self.assertEqual(copies_json.read_bytes(), before_bytes)
        self.assertEqual((copy / "gtk-4.0" / "gtk.css").read_text(),
                         "/* user gtk4 */")

    def test_fix_recreated_copy_reapplies_unchanged_source(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        (self.config / "gtk-4.0" / "gtk.css").write_text("/* stale */")
        shutil.rmtree(self.user_themes / "Sys")
        eng.refresh()
        eng.fix_all()
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* Sys gtk4 */")

    def test_repair_recreated_copy_reapplies_unchanged_source(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        (self.config / "gtk-4.0" / "gtk.css").write_text("/* stale */")
        shutil.rmtree(self.user_themes / "Sys")
        eng.refresh()
        self.assertEqual(eng.repair_copies(), (1, 0))
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* Sys gtk4 */")

    def test_repair_replaced_copy_reapplies_gtk4(self):
        self.make_style("Sys", root=self.system / "themes")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True))
        eng.apply_style("Sys")
        (self.system / "themes" / "Sys" / "gtk-4.0" / "gtk.css").write_text(
            "/* v2 */")
        self.assertEqual(eng.repair_copies(), (1, 0))
        self.assertEqual((self.config / "gtk-4.0" / "gtk.css").read_text(),
                         "/* v2 */")

    def test_modified_icon_copy_remains_a_problem_after_fix_all(self):
        self.make_icons("Old", root=self.home / ".icons")
        eng = self.make_engine(flatpak=FakeFlatpak(shared=True), icons="Old")
        eng.fix_all()
        copy = self.user_icons / "Old"
        (copy / "index.theme").write_text("[Icon Theme]\nName=Changed\n")
        eng.refresh()
        eng.fix_all()
        self.assertIn("icons", self.problem_keys(eng))
        self.assertTrue(copy.is_dir())


if __name__ == "__main__":
    unittest.main()
