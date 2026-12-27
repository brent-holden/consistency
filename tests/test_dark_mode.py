# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke tests for 0.2.1: light/dark agreement and the GTK 4 compat layer."""
import os
import unittest

from util import FakeFlatpak, FakeHomeTest, memory_settings

from consistency import compat, engine, gtk4, settings_ini
from consistency.settings import INTERFACE, Settings
from consistency.shell import FakeShell

SIDEBAR = (".nautilus-window flap.unfolded > placessidebar > scrolledwindow > "
           "viewport > list.navigation-sidebar > row.activatable,\n"
           ".nautilus-window .sidebar-pane > toolbarview > placessidebar > "
           "scrolledwindow > viewport > list.navigation-sidebar > row.activatable "
           "{\n  padding: 0;\n  margin: -8px 0 -8px 0;\n}\n"
           ".nautilus-window .sidebar-pane > toolbarview > placessidebar > "
           "scrolledwindow > viewport > list.navigation-sidebar > row.activatable "
           "label.sidebar-label {\n  min-height: 54px;\n}\n")
LIGHT = "@define-color theme_bg_color #F2F2F2;\n"
DARK = "@define-color theme_bg_color #212121;\n"


class DarkModeBase(FakeHomeTest):
    """Helpers only (no tests), so subclasses don't re-run DarkModeTest."""

    def make_engine(self, **values):
        self.backend = memory_settings(**values)
        return engine.Engine(Settings(self.backend), FakeShell("active"),
                             FakeFlatpak(shared=True))

    def make_orchis(self, name="Orchis", sidebar=True):
        d = self.user_themes / name
        extra = SIDEBAR if sidebar else ""
        self.write(d / "gtk-3.0" / "gtk.css", LIGHT)
        self.write(d / "gtk-3.0" / "gtk-dark.css", DARK)
        self.write(d / "gtk-4.0" / "gtk.css", LIGHT + extra)
        self.write(d / "gtk-4.0" / "gtk-dark.css", DARK + extra)
        return d

    def status(self, eng):
        return {c.key: c for c in eng.status()}

    def ini(self, which):
        p = settings_ini.path(which)
        return p.read_text() if p.exists() else None

    @property
    def gtk_css(self):
        return (self.config / "gtk-4.0" / "gtk.css").read_text()


class DarkModeTest(DarkModeBase):
    def test_orchis_split_is_detected_and_fixed(self):
        self.make_orchis()
        gtk4.apply("Orchis", self.user_themes / "Orchis")   # the 0.2.0 install
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=0\ngtk-font-name=X 11\n")
        eng = self.make_engine(style="Orchis", scheme="prefer-dark")
        checks = self.status(eng)
        self.assertEqual(checks["scheme"].state, "problem")
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertIn("#212121", self.gtk_css)
        self.assertEqual(self.ini("gtk3"), "[Settings]\ngtk-application-prefer-dark-theme=1\n"
                                           "gtk-font-name=X 11\n")
        self.assertTrue(settings_ini.prefer_dark("gtk4"))
        # one compat block, after the theme's rule
        self.assertEqual(self.gtk_css.count("consistency-compat:begin"), 1)
        self.assertGreater(self.gtk_css.index("consistency-compat:begin"),
                           self.gtk_css.index("margin: -8px"))
        self.assertEqual(self.status(eng)["gtk4"].state, "info")

    def test_dark_switch_swaps_variant_and_undo_restores_it(self):
        self.make_orchis()
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis")
        self.assertEqual(gtk4.applied_variant(), "dark")
        before = eng.set_dark(False)
        self.assertEqual(gtk4.applied_variant(), "light")
        self.assertIn("#F2F2F2", self.gtk_css)
        self.assertFalse(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(eng.problems(), [])
        eng.restore(before)
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(eng.problems(), [])
        # toggling our own file makes no backups
        self.assertFalse((self.home / ".local/state/consistency/backups").exists())

    def test_named_dark_variant_is_clean_with_settings_zero(self):
        self.make_orchis("Orchis-Dark")
        d = self.user_themes / "Orchis-Dark"
        self.write(d / "gtk-3.0" / "gtk.css", DARK)
        self.write(d / "gtk-4.0" / "gtk.css", DARK)
        gtk4.apply("Orchis-Dark", d)
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        eng = self.make_engine(style="Orchis-Dark", scheme="prefer-dark")
        self.assertNotEqual(self.status(eng)["scheme"].state, "problem")

    def test_default_dark_without_settings_ini(self):
        eng = self.make_engine(scheme="prefer-dark")
        self.assertEqual(self.status(eng)["scheme"].state, "problem")
        eng.fix_all()
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(eng.problems(), [])
        eng.set_dark(False)
        self.assertIn("=0", self.ini("gtk3"))

    def test_light_default_creates_no_settings_ini(self):
        eng = self.make_engine()
        eng.fix_all()
        eng.set_dark(False)
        self.assertFalse((self.config / "gtk-3.0").exists())
        self.assertFalse((self.config / "gtk-4.0" / "settings.ini").exists())

    def test_symlinked_settings_ini_only_reported_when_wrong(self):
        target = self.write(self.home / "dotfiles" / "settings.ini",
                            "[Settings]\ngtk-application-prefer-dark-theme=1\n")
        (self.config / "gtk-3.0").mkdir(parents=True)
        os.symlink(target, self.config / "gtk-3.0" / "settings.ini")
        eng = self.make_engine(scheme="prefer-dark")
        self.assertNotEqual(self.status(eng)["scheme"].state, "problem")
        target.write_text("[Settings]\ngtk-application-prefer-dark-theme=0\n")
        eng = self.make_engine(scheme="prefer-dark")
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "problem")
        self.assertIn("symbolic link", check.detail)
        eng.fix_all()   # doesn't raise, doesn't touch the link
        self.assertTrue((self.config / "gtk-3.0" / "settings.ini").is_symlink())
        self.assertIn("=0", target.read_text())

    def test_legacy_hand_block_is_adopted_once(self):
        d = self.make_orchis("Orchis-Dark")
        self.write(d / "gtk-4.0" / "gtk.css", DARK + SIDEBAR)
        gtk4.apply("Orchis-Dark", d)
        # simulate 0.2.0 state + the hand-applied block
        cfg = self.config / "gtk-4.0"
        legacy = ("/* consistency-compat:begin nautilus-sidebar\n * by hand\n */\n"
                  "a { margin: 0; }\n/* consistency-compat:end nautilus-sidebar */\n")
        (cfg / "gtk.css").write_text(DARK + SIDEBAR + "\n" + legacy)
        eng = self.make_engine(style="Orchis-Dark", scheme="prefer-dark")
        self.assertEqual(gtk4.compat_status(), "stale")
        self.assertIn("gtk4", {c.key for c in eng.problems()})
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertEqual(self.gtk_css.count("consistency-compat:begin"), 1)
        self.assertNotIn("by hand", self.gtk_css)
        backups = list((self.home / ".local/state/consistency/backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertIn("by hand", backups[0].read_text())
        eng.fix_all()   # no loop, no second backup
        self.assertEqual(len(list(backups[0].parent.iterdir())), 1)

    def test_edited_block_is_kept(self):
        self.make_orchis()
        eng = self.make_engine()
        eng.apply_style("Orchis")
        css = self.gtk_css.replace("min-height: 36px", "min-height: 40px")
        (self.config / "gtk-4.0" / "gtk.css").write_text(css)
        eng.refresh()
        self.assertEqual(self.status(eng)["gtk4"].state, "info")
        eng.fix_all()
        self.assertIn("min-height: 40px", self.gtk_css)

    def test_overlay_dark_file_is_rewritten_and_fixed(self):
        d = self.make_orchis("Overlay")
        self.write(d / "gtk-4.0" / "gtk-dark.css", '@import url("gtk.css");\n' + DARK)
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Overlay")
        cfg = self.config / "gtk-4.0"
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertIn('@import url("gtk-light.css")', self.gtk_css)
        self.assertIn("margin: -8px", (cfg / "gtk-light.css").read_text())
        self.assertEqual(self.gtk_css.count("consistency-compat:begin"), 1)
        self.assertEqual(eng.problems(), [])
        eng.apply_style("Adwaita")
        self.assertFalse((cfg / "gtk-light.css").exists())

    def test_self_import_is_limited_without_loop(self):
        d = self.make_orchis("Loop", sidebar=False)
        self.write(d / "gtk-4.0" / "gtk-dark.css", '@import url("common.css");\n' + DARK)
        self.write(d / "gtk-4.0" / "common.css", '@import url("gtk.css");\n')
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Loop")
        self.assertTrue(gtk4.variant_limited())
        self.assertEqual(gtk4.applied_variant(), "light")
        self.assertNotIn("scheme", {c.key for c in eng.problems()})
        self.assertEqual(self.status(eng)["scheme"].state, "info")

    def test_missing_theme_dark_switch_leaves_gtk4(self):
        d = self.make_orchis("Gone")
        gtk4.apply("Gone", d)
        import shutil
        shutil.rmtree(d)
        eng = self.make_engine(style="Gone")
        before = eng.set_dark(True)
        self.assertEqual(gtk4.applied(), "Gone")
        self.assertEqual(self.backend.values[(INTERFACE, "color-scheme")], "prefer-dark")
        eng.restore(before)
        self.assertEqual(gtk4.applied(), "Gone")

    def test_flatpak_hint_suggests_named_variant(self):
        self.make_orchis()
        self.make_orchis("Orchis-Dark")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis")
        check = self.status(eng)["flatpak"]
        self.assertEqual(check.state, "info")
        self.assertIn("Orchis-Dark", check.detail)


class ReviewRegressionTest(DarkModeBase):
    """Fix round 1 regressions (code-review.md H1, H2, M1, M2, L1-L3)."""

    def make_dual(self, name, settings=None):
        d = self.make_orchis(name, sidebar=False)
        if settings is not None:
            self.write(d / "gtk-4.0" / "settings.ini", settings)
        return d

    def test_h1_user_settings_ini_not_stranded_in_backup(self):
        self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        self.make_dual("U")
        ini = self.config / "gtk-4.0" / "settings.ini"
        self.write(ini, "[Settings]\ngtk-font-name=Mine 11\ngtk-cursor-blink=false\n")
        eng = self.make_engine(scheme="prefer-dark")
        eng.set_dark(True)
        ini.write_text(ini.read_text() + "gtk-enable-animations=false\n")   # not ours
        eng.apply_style("T")
        eng.apply_style("U")
        self.assertIn("gtk-font-name=Mine 11", ini.read_text())
        eng.apply_style("Adwaita")
        text = ini.read_text()
        for line in ("gtk-font-name=Mine 11", "gtk-cursor-blink=false",
                     "gtk-enable-animations=false"):
            self.assertIn(line, text)
        self.assertFalse((self.config / "gtk-4.0" / ".consistency-backup").exists())

    def test_h1_generated_file_never_blocks_revert(self):
        self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        self.make_dual("U")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("U")          # creates a key-only gtk-4.0/settings.ini
        cfg = self.config / "gtk-4.0"
        self.assertTrue(settings_ini.generated("gtk4"))
        eng.apply_style("T")          # must not back that file up as the user's
        backup = cfg / ".consistency-backup"
        backed_up = sorted(p.name for p in backup.iterdir()) if backup.is_dir() else []
        self.assertEqual(backed_up, [], "the generated settings.ini was backed up "
                                        "as if it were the user's")
        # T's own settings.ini is installed, with our key added.
        self.assertIn("gtk-theme-name=T", (cfg / "settings.ini").read_text())
        self.assertTrue(settings_ini.prefer_dark("gtk4"))
        eng.apply_style("Adwaita")
        self.assertFalse(backup.exists() and any(backup.iterdir()))
        self.assertEqual(eng.problems(), [])

    def test_h1_legacy_stranded_backup_recovers_past_generated_file(self):
        """code-review-2 / probe10: a 0.2.0 end state where the user's own
        gtk-4.0/settings.ini sits in .consistency-backup (a theme that shipped
        one was applied over it) must come back, even though 0.2.1's Fix All
        first writes a key-only settings.ini where it belongs."""
        t = self.user_themes / "T"
        for folder in ("gtk-3.0", "gtk-4.0"):
            self.write(t / folder / "gtk.css", LIGHT)
        self.write(t / "gtk-4.0" / "settings.ini", "[Settings]\ngtk-theme-name=T\n")
        w = self.user_themes / "W-Dark"
        for folder in ("gtk-3.0", "gtk-4.0"):
            self.write(w / folder / "gtk.css", DARK)
        cfg = self.config / "gtk-4.0"
        mine = "[Settings]\ngtk-font-name=Mine 11\ngtk-cursor-blink=false\n"
        self.write(cfg / "settings.ini", mine)
        gtk4.apply("T", t)           # 0.2.0: T's settings.ini displaces the user's
        gtk4.apply("W-Dark", w)
        # 0.2.0 never moved it back on a theme switch: strand it again.
        if (cfg / "settings.ini").exists():
            (cfg / ".consistency-backup").mkdir(exist_ok=True)
            (cfg / "settings.ini").rename(cfg / ".consistency-backup" / "settings.ini")
        self.assertEqual((cfg / ".consistency-backup" / "settings.ini").read_text(), mine)

        eng = self.make_engine(style="W-Dark", scheme="prefer-dark")
        eng.fix_all()
        # Fix All puts a key-only file in the way of the stranded backup.
        self.assertTrue(settings_ini.prefer_dark("gtk4"))
        eng.apply_style("Adwaita")
        self.assertTrue((cfg / "settings.ini").exists(),
                        "the user's settings.ini is still stranded in the backup")
        text = (cfg / "settings.ini").read_text()
        self.assertIn("gtk-font-name=Mine 11", text)
        self.assertIn("gtk-cursor-blink=false", text)
        self.assertFalse((cfg / ".consistency-backup").exists(),
                         sorted(p.name for p in cfg.rglob("*")))
        self.assertFalse(settings_ini.prefer_dark("gtk4"))
        self.assertEqual(eng.problems(), [])

    def test_h2_later_user_edits_survive_theme_settings_ini(self):
        self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        ini = self.config / "gtk-4.0" / "settings.ini"
        self.write(ini, "[Settings]\ngtk-font-name=Orig 11\n")
        eng = self.make_engine()
        eng.set_dark(True)
        ini.write_text(ini.read_text() + "gtk-cursor-blink=false\n")
        eng.set_dark(False)
        eng.set_dark(True)            # the file is "ours" again, with the edit
        eng.apply_style("T")
        eng.apply_style("Adwaita")
        self.assertIn("gtk-cursor-blink=false", ini.read_text())
        self.assertIn("gtk-font-name=Orig 11", ini.read_text())

    def test_h2_undo_keeps_newer_user_edits(self):
        ini = self.write(self.config / "gtk-3.0" / "settings.ini",
                         "[Settings]\ngtk-font-name=A 1\n")
        eng = self.make_engine()
        before = eng.set_dark(True)
        ini.write_text(ini.read_text() + "gtk-cursor-blink=false\n")
        eng.restore(before)
        self.assertIn("gtk-cursor-blink=false", ini.read_text())
        self.assertFalse(settings_ini.prefer_dark("gtk3"))

    def _read_only_ini(self, text):
        p = self.write(self.config / "gtk-3.0" / "settings.ini", text)
        p.chmod(0o444)
        if os.access(p, os.W_OK):
            self.skipTest("running as root")
        return p

    def test_m1_blocked_gtk3_file_is_fine_when_gtk3_already_matches(self):
        d = self.make_orchis("Orchis-Dark", sidebar=False)
        self.write(d / "gtk-3.0" / "gtk.css", DARK)
        self.write(d / "gtk-4.0" / "gtk.css", DARK)
        self._read_only_ini("[Settings]\ngtk-application-prefer-dark-theme=0\n")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis-Dark")
        self.assertNotIn("scheme", {c.key for c in eng.problems()})
        eng.fix_all()
        self.assertNotIn("scheme", {c.key for c in eng.problems()})

    def test_m1_blocked_gtk3_file_is_a_problem_when_gtk3_is_wrong(self):
        self.make_orchis(sidebar=False)
        self._read_only_ini("[Settings]\ngtk-application-prefer-dark-theme=0\n")
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis")
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "problem")
        self.assertIn("read-only", check.detail)

    def test_m2_variant_mismatch_without_backup_is_info_not_loop(self):
        self.make_orchis(sidebar=False)
        eng = self.make_engine()
        eng.apply_style("Orchis")
        css = self.config / "gtk-4.0" / "gtk.css"
        css.write_text(css.read_text() + "/* my edit */\n")
        state = self.home / ".local" / "state" / "consistency" / "backups"
        state.mkdir(parents=True, exist_ok=True)
        state.chmod(0o555)
        self.addCleanup(lambda: state.exists() and state.chmod(0o755))
        if os.access(state, os.W_OK):
            self.skipTest("running as root")
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=1\n")
        self.backend.values[(INTERFACE, "color-scheme")] = "prefer-dark"
        eng.refresh()
        self.assertNotIn("scheme", {c.key for c in eng.problems()})
        self.assertEqual(self.status(eng)["scheme"].state, "info")
        eng.fix_all()
        self.assertIn("/* my edit */", css.read_text())
        self.assertNotIn("scheme", {c.key for c in eng.problems()})

    def test_l1_invalid_key_file_is_unknown_and_never_written(self):
        bad = "[Settings]\nbogus line\ngtk-application-prefer-dark-theme=1\n"
        self.assertFalse(settings_ini.effective(bad))
        p = self.write(self.config / "gtk-3.0" / "settings.ini", bad)
        errors = settings_ini.apply(True)
        self.assertIn("gtk3", errors)
        self.assertEqual(p.read_text(), bad)
        self.assertEqual(settings_ini.apply(False), {})
        self.assertEqual(p.read_text(), bad)

    def test_n1_whitespace_glib_accepts_is_valid(self):
        for text in ("[Settings]\t\ngtk-application-prefer-dark-theme=1\n",
                     "\t[Settings] \t\n  gtk-application-prefer-dark-theme = 1\n",
                     "[Settings]\r\ngtk-application-prefer-dark-theme=1\r\n"):
            self.assertTrue(settings_ini.valid(text), repr(text))
            self.assertTrue(settings_ini.effective(text), repr(text))
        p = self.write(self.config / "gtk-3.0" / "settings.ini",
                       "[Settings]\t\ngtk-font-name=A 1\n")
        self.assertEqual(settings_ini.apply(True), {})
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertIn("gtk-font-name=A 1", p.read_text())

    def test_n2_undo_across_discard_recreates_generated_file(self):
        self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        self.make_dual("U")
        ini = self.config / "gtk-4.0" / "settings.ini"
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("U")                 # key-only gtk-4.0 file
        generated = ini.read_text()
        before = eng.apply_style("T")
        eng.restore(before)
        self.assertEqual(ini.read_text(), generated)
        self.assertTrue(settings_ini.prefer_dark("gtk4"))

    def test_l2_undo_does_not_recreate_a_deleted_file(self):
        ini = self.write(self.config / "gtk-3.0" / "settings.ini",
                         "[Settings]\ngtk-font-name=A 1\n")
        eng = self.make_engine()
        before = eng.set_dark(True)
        ini.unlink()
        eng.restore(before)
        self.assertFalse(ini.exists())

    def test_l3_crlf_block_is_byte_idempotent(self):
        crlf = (LIGHT + SIDEBAR).replace("\n", "\r\n")
        once = compat.apply(crlf)[0]
        self.assertEqual(compat.apply(once)[0], once)
        self.assertNotIn("\n", once.replace("\r\n", ""))
        # the reviewer's case: no newline in the theme part, CRLF block
        lf = compat.apply(SIDEBAR.replace("\n", " ").strip())[0]
        crlf_block = lf.replace("\n", "\r\n")
        self.assertEqual(compat.apply(crlf_block)[0], crlf_block)


KEY = settings_ini.KEY
# Files that hold the key plus something else (code-review-3 / probe11): none
# of these may ever be removed by discard_generated().
NEAR_KEY_ONLY = (
    f"# note\n[Settings]\n{KEY}=1\n",
    f"[Settings]\n{KEY}=1\n[Other]\n",
    f"[Other]\n{KEY}=1\n",
    f"[Settings]\n{KEY}[de]=1\n",
    f"[Settings]\n{KEY}=1\n;x=1\n",
    f"[Settings]\n{KEY}=1\ngtk-font-name=A\n",
    f"[Settings]\n{KEY}=1\n\n# trailing\n",
    f"[Settings]\n[Settings]\n{KEY}=1\n",
    f"[Settings ]\n{KEY}=1\n",
    f"[Settings]\n{KEY}=1\nbogus\n",
    f"\ufeff[Settings]\n{KEY}=1\n",
)


class DiscardBeforeApplyTest(DarkModeBase):
    """N4 (code-review-3 R2): a key-only gtk-4.0/settings.ini is cleared
    before every GTK 4 theme apply, never anything with other content."""

    def make_dual(self, name, settings=None):
        d = self.make_orchis(name, sidebar=False)
        if settings is not None:
            self.write(d / "gtk-4.0" / "settings.ini", settings)
        return d

    def test_legacy_stranded_backup_comes_back_on_a_theme_switch(self):
        """probe10, theme-switch variant: 0.2.0 left the user's settings.ini
        in .consistency-backup and 0.2.1 wrote a key-only file in its place;
        switching to another theme (not the default style) brings it back."""
        t = self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        w = self.user_themes / "W-Dark"        # named dark: Fix All won't reinstall
        for folder in ("gtk-3.0", "gtk-4.0"):
            self.write(w / folder / "gtk.css", DARK)
        self.make_dual("V")
        cfg = self.config / "gtk-4.0"
        mine = "[Settings]\ngtk-font-name=Mine 11\ngtk-cursor-blink=false\n"
        self.write(cfg / "settings.ini", mine)
        gtk4.apply("T", t)
        gtk4.apply("W-Dark", w)
        if (cfg / "settings.ini").exists():   # 0.2.0 left it in the backup
            (cfg / ".consistency-backup").mkdir(exist_ok=True)
            (cfg / "settings.ini").rename(cfg / ".consistency-backup" / "settings.ini")
        eng = self.make_engine(style="W-Dark", scheme="prefer-dark")
        eng.fix_all()                          # writes a key-only file
        self.assertTrue(settings_ini.generated("gtk4"))
        self.assertTrue((cfg / ".consistency-backup" / "settings.ini").exists())
        eng.apply_style("V")
        text = (cfg / "settings.ini").read_text()
        self.assertIn("gtk-font-name=Mine 11", text,
                      "the user's settings.ini is still stranded in the backup")
        self.assertIn("gtk-cursor-blink=false", text)
        self.assertTrue(settings_ini.prefer_dark("gtk4"))
        self.assertFalse((cfg / ".consistency-backup").exists())
        self.assertEqual(eng.problems(), [])

    def test_failed_apply_after_discard_rolls_back_byte_for_byte(self):
        """probe12: the GTK 4 install fails right after the key-only file was
        cleared; undo of the failed change recreates it exactly and clears
        the pending marker."""
        self.make_dual("U")
        self.make_dual("T")
        ini = self.config / "gtk-4.0" / "settings.ini"
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("U")
        before = ini.read_bytes()
        self.assertTrue(settings_ini.generated("gtk4"))
        real = gtk4._install
        seen = []

        def fail_once(*args, **kwargs):
            seen.append(os.path.lexists(ini))
            if len(seen) == 1:
                raise gtk4.Gtk4Error("boom")
            return real(*args, **kwargs)

        from unittest import mock
        with mock.patch.object(gtk4, "_install", side_effect=fail_once):
            with self.assertRaises(engine.ApplyError):
                eng.apply_style("T")
        self.assertEqual(seen[0], False, "the key-only file wasn't cleared before "
                                         "the GTK 4 install")
        self.assertGreaterEqual(len(seen), 2, "the rollback didn't re-apply U")
        self.assertEqual(ini.read_bytes(), before)
        self.assertEqual(gtk4.applied(), "U")
        self.assertFalse(eng._gtk4_pending())
        self.assertEqual(self.backend.values[(INTERFACE, "gtk-theme")], "U")

    def test_near_key_only_files_are_never_removed(self):
        for text in NEAR_KEY_ONLY:
            with self.subTest(text=text):
                p = self.write(self.config / "gtk-4.0" / "settings.ini", text)
                self.assertFalse(settings_ini.generated("gtk4"))
                settings_ini.discard_generated("gtk4")
                self.assertEqual(p.read_text(encoding="utf-8"), text)
        # The one key-only spelling may be cleared: nothing else is in it.
        self.write(self.config / "gtk-4.0" / "settings.ini", f"[Settings]\n{KEY} = 1\n")
        self.assertTrue(settings_ini.generated("gtk4"))

    def test_near_key_only_files_survive_theme_switches(self):
        self.make_dual("T", "[Settings]\ngtk-theme-name=T\n")
        self.make_dual("U")
        self.make_dual("V")
        ini = self.config / "gtk-4.0" / "settings.ini"
        import shutil
        for text in NEAR_KEY_ONLY:
            with self.subTest(text=text):
                shutil.rmtree(self.config, ignore_errors=True)
                shutil.rmtree(self.home / ".local" / "state", ignore_errors=True)
                self.write(ini, text)
                eng = self.make_engine(scheme="prefer-dark")
                for step in ("U", "T", "V", "U", "Adwaita"):
                    eng.apply_style(step)
                final = ini.read_text(encoding="utf-8") if ini.exists() else ""
                for line in text.splitlines():
                    if line.strip() in ("", "[Settings]") or line.startswith(KEY + "="):
                        continue
                    self.assertIn(line, final)
                self.assertFalse((self.config / "gtk-4.0" / ".consistency-backup").exists())


def _tree(root):
    """``{relative path: (bytes or link target, mtime_ns)}`` for every file."""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(dirpath, name)
            info = os.lstat(p)
            if os.path.islink(p):
                content = "-> " + os.readlink(p)
            else:
                with open(p, "rb") as handle:
                    content = handle.read()
            out[os.path.relpath(p, root)] = (content, info.st_mtime_ns)
    return out


class ReleaseRegressionTest(DarkModeBase):
    """Regression tests for the two user-visible 0.2.1 bugs (the half-dark
    desktop and the broken Files sidebar) and their safety rules."""

    def install_020(self, name, path):
        """What 0.2.0 left in ~/.config/gtk-4.0: the light gtk.css copied
        verbatim and a state file without the 0.2.1 fields."""
        import json
        gtk4.apply(name, path)
        cfg = self.config / "gtk-4.0"
        state = json.loads((cfg / gtk4.STATE).read_text())
        for field in ("variant", "variant_limited", "compat", "compat_fixes",
                      "css_sha256"):
            state.pop(field, None)
        (cfg / gtk4.STATE).write_text(json.dumps(state))
        (cfg / "gtk.css").write_text((path / "gtk-4.0" / "gtk.css").read_text())
        gtk4.clear_cache()

    @property
    def backups(self):
        d = self.home / ".local" / "state" / "consistency" / "backups"
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def block_count(self):
        return self.gtk_css.count("consistency-compat:begin")

    # --- the half-dark desktop (Orchis + Dark Style + settings.ini=0) ------

    def test_user_split_is_a_scheme_problem_and_fix_all_makes_gtk3_and_gtk4_agree(self):
        d = self.make_orchis()
        self.install_020("Orchis", d)
        for folder in ("gtk-3.0", "gtk-4.0"):
            self.write(self.config / folder / "settings.ini",
                       "[Settings]\ngtk-application-prefer-dark-theme=0\n"
                       "gtk-font-name=Adwaita Sans 11\n")
        eng = self.make_engine(style="Orchis", scheme="prefer-dark")
        self.backend.writes.clear()
        before = _tree(self.home)
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "problem")
        self.assertIn("GTK 3, Electron and GTK 4 apps are light", check.detail)
        self.assertEqual(self.status(eng)["gtk4"].state, "problem")   # sidebar
        self.assertEqual(_tree(self.home), before, "status() wrote something")
        self.assertEqual(self.backend.writes, [])

        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertEqual(self.status(eng)["scheme"].state, "ok")
        self.assertEqual(self.status(eng)["scheme"].detail, "Dark")
        # GTK 4: the theme's dark file, plus exactly one compat block.
        self.assertEqual(self.gtk_css, compat.apply(DARK + SIDEBAR)[0])
        self.assertEqual(gtk4.applied_variant(), "dark")
        # GTK 3/Electron: the key flipped, every other byte kept.
        for which in ("gtk3", "gtk4"):
            self.assertEqual(self.ini(which),
                             "[Settings]\ngtk-application-prefer-dark-theme=1\n"
                             "gtk-font-name=Adwaita Sans 11\n", which)

        # No churn: a second Fix All and status change nothing.
        self.backend.writes.clear()
        settled = _tree(self.home)
        eng.fix_all()
        eng.refresh()
        self.status(eng)
        self.assertEqual(_tree(self.home), settled)
        self.assertEqual(self.backend.writes, [])

        # Light again: both toolkits follow.
        eng.set_dark(False)
        self.assertEqual(self.gtk_css, compat.apply(LIGHT + SIDEBAR)[0])
        self.assertIn("gtk-application-prefer-dark-theme=0\n", self.ini("gtk3"))
        self.assertEqual(eng.problems(), [])

    def test_light_desktop_with_settings_one_is_the_reverse_split(self):
        self.make_orchis()
        eng = self.make_engine()
        eng.apply_style("Orchis")
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=1\n")
        eng.refresh()
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "problem")
        self.assertIn("GTK 3 and Electron apps are dark", check.detail)
        eng.fix_all()
        self.assertFalse(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(eng.problems(), [])

    def test_named_dark_variant_is_clean_and_never_churns(self):
        d = self.make_orchis("Orchis-Dark")
        self.write(d / "gtk-3.0" / "gtk.css", DARK)
        self.write(d / "gtk-4.0" / "gtk.css", DARK + SIDEBAR)
        self.install_020("Orchis-Dark", d)
        for folder in ("gtk-3.0", "gtk-4.0"):
            self.write(self.config / folder / "settings.ini",
                       "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        eng = self.make_engine(style="Orchis-Dark", scheme="prefer-dark")
        checks = self.status(eng)
        self.assertEqual(checks["scheme"].state, "ok")   # GTK 3 is already dark
        self.assertEqual(checks["flatpak"].state, "ok")  # no named-variant hint
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertEqual(self.block_count(), 1)
        self.backend.writes.clear()
        settled = _tree(self.home)
        for _ in range(2):
            eng.fix_all()
            eng.set_dark(True)
            eng.refresh()
            self.status(eng)
        self.assertEqual(_tree(self.home), settled)
        self.assertEqual(self.backend.writes, [])
        self.assertEqual(self.status(eng)["scheme"].state, "ok")
        self.assertEqual(self.status(eng)["flatpak"].state, "ok")

    # --- the Files sidebar (compat layer) ------------------------------------

    def test_sidebar_rule_found_through_a_local_import(self):
        d = self.user_themes / "Imp"
        self.write(d / "gtk-3.0" / "gtk.css", LIGHT)
        self.write(d / "gtk-3.0" / "gtk-dark.css", DARK)
        self.write(d / "gtk-4.0" / "common.css", SIDEBAR)
        self.write(d / "gtk-4.0" / "gtk.css", '@import url("common.css");\n' + LIGHT)
        self.write(d / "gtk-4.0" / "gtk-dark.css", '@import url("common.css");\n' + DARK)
        self.assertEqual(compat.file_fixes(d / "gtk-4.0" / "gtk.css"), ["nautilus-sidebar"])
        eng = self.make_engine()
        eng.apply_style("Imp")
        self.assertEqual(gtk4.compat_status(), "applied")
        self.assertEqual(self.block_count(), 1)
        self.assertEqual(eng.problems(), [])
        eng.set_dark(True)
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertEqual(self.block_count(), 1)
        self.assertEqual(eng.problems(), [])

    def test_block_is_appended_once_and_survives_reapply_and_dark_toggles(self):
        self.make_orchis()
        eng = self.make_engine()
        eng.apply_style("Orchis")
        light = compat.apply(LIGHT + SIDEBAR)[0]
        dark = compat.apply(DARK + SIDEBAR)[0]
        self.assertEqual(self.gtk_css, light)
        self.assertEqual(compat.apply(light)[0], light)   # idempotent
        for _ in range(2):
            eng.set_dark(True)
            self.assertEqual(self.gtk_css, dark)
            eng.set_dark(False)
            self.assertEqual(self.gtk_css, light)
        eng.apply_style("Adwaita")
        eng.apply_style("Orchis")
        eng.fix_all()
        self.assertEqual(self.gtk_css, light)
        self.assertEqual(gtk4.compat_status(), "applied")
        self.assertEqual(eng.problems(), [])
        self.assertEqual(self.backups, [])   # our own file is never backed up

    def test_hand_applied_block_from_the_users_desktop_is_adopted_once(self):
        """The block hot-fixed onto the user's desktop (unversioned markers,
        with braces inside its comment), on top of a 0.2.0 install."""
        d = self.make_orchis("Orchis-Dark")
        self.write(d / "gtk-3.0" / "gtk.css", DARK)
        self.write(d / "gtk-4.0" / "gtk.css", DARK + SIDEBAR)
        self.install_020("Orchis-Dark", d)
        hand = (
            "/* consistency-compat:begin nautilus-sidebar\n"
            " * Orchis gives Nautilus sidebar rows `margin: -8px 0` and compensates with\n"
            " * `label.sidebar-label { min-height: 54px }`. Nautilus 51 no longer has\n"
            " * label.sidebar-label, so the rows overlap and the last ones get clipped.\n"
            " */\n"
            ".nautilus-window flap.unfolded > placessidebar > scrolledwindow > viewport"
            " > list.navigation-sidebar > row.activatable,\n"
            ".nautilus-window .sidebar-pane > toolbarview > placessidebar > "
            "scrolledwindow > viewport > list.navigation-sidebar > row.activatable {\n"
            "  margin: 0;\n  min-height: 36px;\n}\n"
            "/* consistency-compat:end nautilus-sidebar */\n")
        cfg = self.config / "gtk-4.0"
        (cfg / "gtk.css").write_text(DARK + SIDEBAR + "\n" + hand)
        manual = self.write(self.home / ".local/state/consistency/backups/"
                            "gtk.css.pre-sidebar-fix.20261227-132332", DARK + SIDEBAR)
        eng = self.make_engine(style="Orchis-Dark", scheme="prefer-dark")
        self.assertEqual(gtk4.compat_status(), "stale")
        self.assertEqual(self.status(eng)["gtk4"].state, "problem")
        eng.fix_all()
        self.assertEqual(eng.problems(), [])
        self.assertEqual(self.gtk_css, compat.apply(DARK + SIDEBAR)[0])
        self.assertEqual(self.block_count(), 1)
        self.assertNotIn("Orchis gives", self.gtk_css)
        ours = [n for n in self.backups if n != manual.name]
        self.assertEqual(len(ours), 1, self.backups)
        self.assertIn("Orchis gives", (manual.parent / ours[0]).read_text())
        self.assertEqual(manual.read_text(), DARK + SIDEBAR)   # never pruned
        eng.fix_all()
        eng.set_dark(False)
        eng.set_dark(True)
        self.assertEqual(self.block_count(), 1)
        self.assertEqual(len(self.backups), 2, self.backups)

    def test_revert_and_undo_remove_the_block_and_restore_the_users_css(self):
        self.make_orchis()
        cfg = self.config / "gtk-4.0"
        mine = "/* mine */\nwindow { color: red; }\n"
        self.write(cfg / "gtk.css", mine)
        eng = self.make_engine(scheme="prefer-dark")
        before = eng.apply_style("Orchis")
        self.assertEqual(self.block_count(), 1)
        eng.restore(before)                      # undo
        self.assertEqual((cfg / "gtk.css").read_text(), mine)
        eng.apply_style("Orchis")
        eng.apply_style("Adwaita")               # revert
        self.assertEqual((cfg / "gtk.css").read_text(), mine)
        leftovers = sorted(p.name for p in cfg.iterdir()
                           if p.name not in ("gtk.css", "settings.ini",
                                             settings_ini.STATE_NAME))
        self.assertEqual(leftovers, [])
        for p in cfg.rglob("*"):
            if p.is_file():
                self.assertNotIn("consistency-compat", p.read_text(errors="replace"), p)

    # --- Flatpak ---------------------------------------------------------------

    def test_flatpak_override_entries_are_unchanged_from_020(self):
        from consistency import flatpak
        self.assertEqual(flatpak.ENTRIES, ("xdg-data/themes:ro", "xdg-config/gtk-4.0:ro"))
        self.assertEqual(flatpak.SELF_ENTRIES,
                         ("xdg-data/themes:create", "xdg-config/gtk-4.0:create"))
        flatpak.set_shared(True)
        text = (self.data / "flatpak" / "overrides" / "global").read_text()
        self.assertNotIn("gtk-3.0", text)

    def test_flatpak_hint_is_info_only_and_never_a_problem(self):
        self.make_orchis()
        eng = self.make_engine(scheme="prefer-dark")
        eng.apply_style("Orchis")
        check = self.status(eng)["flatpak"]
        self.assertEqual(check.state, "info")
        self.assertIn("stay light", check.detail)
        self.assertNotIn("pick", check.detail)      # no Orchis-Dark installed
        eng.fix_all()
        self.assertNotIn("flatpak", {c.key for c in eng.problems()})
        self.assertEqual(self.status(eng)["flatpak"].state, "info")
        self.make_orchis("Orchis-dark")             # lower-case suffix
        eng.refresh()
        self.assertIn("“Orchis-dark”", self.status(eng)["flatpak"].detail)
        eng.set_dark(False)
        self.assertEqual(self.status(eng)["flatpak"].state, "ok")

    # --- settings.ini safety ---------------------------------------------------

    def test_dangling_symlink_is_never_followed(self):
        (self.config / "gtk-3.0").mkdir(parents=True)
        target = self.home / "dotfiles" / "settings.ini"
        os.symlink(target, self.config / "gtk-3.0" / "settings.ini")
        eng = self.make_engine(scheme="prefer-dark")
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "problem")
        self.assertIn("symbolic link", check.detail)
        eng.fix_all()
        eng.set_dark(False)
        eng.set_dark(True)
        self.assertFalse(os.path.lexists(target))
        self.assertTrue((self.config / "gtk-3.0" / "settings.ini").is_symlink())
        self.assertFalse((self.home / "dotfiles").exists())

    def test_read_only_gtk3_file_does_not_stop_gtk4(self):
        self.make_orchis()
        p = self.write(self.config / "gtk-3.0" / "settings.ini",
                       "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        p.chmod(0o444)
        if os.access(p, os.W_OK):
            self.skipTest("running as root")
        eng = self.make_engine(style="Orchis", scheme="prefer-dark")
        eng.fix_all()                                   # doesn't raise
        self.assertEqual(gtk4.applied_variant(), "dark")
        self.assertTrue(settings_ini.prefer_dark("gtk4"))
        self.assertEqual(p.read_text(), "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        self.assertIn("read-only", self.status(eng)["scheme"].detail)

    def test_read_only_gtk4_file_is_info_not_a_problem(self):
        p = self.write(self.config / "gtk-4.0" / "settings.ini",
                       "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        p.chmod(0o444)
        if os.access(p, os.W_OK):
            self.skipTest("running as root")
        eng = self.make_engine(scheme="prefer-dark")
        eng.fix_all()
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        check = self.status(eng)["scheme"]
        self.assertEqual(check.state, "info")
        self.assertIn("read-only", check.detail)
        self.assertEqual(eng.problems(), [])

    def test_other_bytes_kept_through_toggles_and_undo(self):
        original = (b"# my settings\r\n[Settings]\t\r\n"
                    b"gtk-application-prefer-dark-theme = 0\r\n"
                    b"gtk-font-name=Adwaita Sans 11\r\n\r\n"
                    b"[Other]\r\ngtk-application-prefer-dark-theme=0\r\n"
                    b"[Settings]\r\ngtk-application-prefer-dark-theme=false\r\n"
                    b"gtk-cursor-blink=false")
        p = self.config / "gtk-3.0" / "settings.ini"
        p.parent.mkdir(parents=True)
        p.write_bytes(original)
        eng = self.make_engine()
        undo = eng.set_dark(True)
        self.assertEqual(p.read_bytes(), original
                         .replace(b"gtk-application-prefer-dark-theme = 0\r\n",
                                  b"gtk-application-prefer-dark-theme=1\r\n")
                         .replace(b"theme=false\r\n", b"theme=1\r\n"))
        eng.set_dark(False)
        self.assertIn(b"[Other]\r\ngtk-application-prefer-dark-theme=0\r\n", p.read_bytes())
        self.assertFalse(settings_ini.prefer_dark("gtk3"))
        eng.set_dark(True)
        eng.restore(undo)                        # ours, untouched: exact bytes
        self.assertEqual(p.read_bytes(), original)

    def test_undo_of_a_theme_change_keeps_newer_user_edits(self):
        self.make_orchis()
        p = self.write(self.config / "gtk-3.0" / "settings.ini",
                       "[Settings]\ngtk-font-name=A 1\n")
        eng = self.make_engine(scheme="prefer-dark")
        undo = eng.apply_style("Orchis")
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        p.write_text(p.read_text() + "gtk-cursor-blink=false\n")   # user edit
        eng.restore(undo)
        text = p.read_text()
        self.assertIn("gtk-cursor-blink=false", text)
        self.assertIn("gtk-font-name=A 1", text)
        self.assertFalse(settings_ini.prefer_dark("gtk3"))


class SplitCliTest(DarkModeBase):
    """``consistency status`` / ``fix`` on the user's half-dark desktop."""

    def run_cli(self, argv, eng):
        import contextlib
        import io

        from consistency import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv, engine_factory=lambda: eng)
        return code, out.getvalue(), err.getvalue()

    def split_desktop(self):
        d = self.make_orchis()
        gtk4.apply("Orchis", d)
        self.write(self.config / "gtk-3.0" / "settings.ini",
                   "[Settings]\ngtk-application-prefer-dark-theme=0\n")
        return self.make_engine(style="Orchis", scheme="prefer-dark")

    def test_status_reports_the_split_read_only_and_fix_clears_it(self):
        import json
        eng = self.split_desktop()
        self.backend.writes.clear()
        before = _tree(self.home)
        code, out, _err = self.run_cli(["status"], eng)
        self.assertEqual(code, 1)
        self.assertIn("Light or dark: problem:", out)
        code, out, _err = self.run_cli(["status", "--json"], eng)
        self.assertEqual(code, 1)
        scheme = {c["key"]: c for c in json.loads(out)}["scheme"]
        self.assertEqual(scheme["state"], "problem")
        self.assertIn("GTK 3", scheme["detail"])
        self.assertEqual(_tree(self.home), before, "status wrote something")
        self.assertEqual(self.backend.writes, [])

        code, out, err = self.run_cli(["fix"], eng)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Every app now matches", out)
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(gtk4.applied_variant(), "dark")
        code, out, _err = self.run_cli(["status"], eng)
        self.assertEqual(code, 0)
        self.assertIn("Light or dark: ok: Dark", out)

    def test_fix_exits_one_when_settings_ini_is_read_only(self):
        eng = self.split_desktop()
        p = self.config / "gtk-3.0" / "settings.ini"
        p.chmod(0o444)
        if os.access(p, os.W_OK):
            self.skipTest("running as root")
        code, _out, err = self.run_cli(["fix"], eng)
        self.assertEqual(code, 1)
        self.assertIn("read-only", err)
        self.assertEqual(gtk4.applied_variant(), "dark")   # GTK 4 still fixed


class SettingsIniTest(FakeHomeTest):
    def test_glib_booleans(self):
        for value, expected in (("1", True), (" 1 ", True), ("true", True),
                                ("0", False), ("false", False), ("TRUE", False),
                                ("True", False), ("yes", False), ("1 # c", False),
                                ("", False)):
            text = f"[Settings]\ngtk-application-prefer-dark-theme={value}\n"
            self.assertEqual(settings_ini.effective(text), expected, value)

    def test_preserves_content_and_crlf(self):
        p = self.write(self.config / "gtk-3.0" / "settings.ini", "")
        p.write_bytes(b"# mine\r\n[Settings]\r\ngtk-font-name=A 1\r\n")
        self.assertEqual(settings_ini.apply(True), {})
        self.assertEqual(p.read_bytes(), b"# mine\r\n[Settings]\r\n"
                         b"gtk-application-prefer-dark-theme=1\r\ngtk-font-name=A 1\r\n")
        mtime = p.stat().st_mtime_ns
        settings_ini.apply(True)
        self.assertEqual(p.stat().st_mtime_ns, mtime)

    def test_snapshot_restore_round_trip(self):
        p = self.write(self.config / "gtk-3.0" / "settings.ini",
                       "[Settings]\ngtk-font-name=A 1\n")
        snap = settings_ini.snapshot()
        settings_ini.prepare()
        settings_ini.apply(True)
        settings_ini.restore(snap)
        self.assertEqual(p.read_text(), "[Settings]\ngtk-font-name=A 1\n")
        self.assertFalse((self.config / "gtk-4.0" / "settings.ini").exists())

    def test_read_only_file_is_an_error_not_an_exception(self):
        p = self.write(self.config / "gtk-3.0" / "settings.ini", "[Settings]\n")
        p.chmod(0o444)
        if os.access(p, os.W_OK):
            self.skipTest("running as root")
        errors = settings_ini.apply(True)
        self.assertIn("gtk3", errors)
        self.assertEqual(p.read_text(), "[Settings]\n")
        self.assertEqual([w for w, _m in settings_ini.writable_problems(True)], ["gtk3"])
        self.assertEqual(settings_ini.writable_problems(False), [])

    def test_ebusy_falls_back_to_in_place(self):
        import errno
        from unittest import mock
        p = self.write(self.config / "gtk-3.0" / "settings.ini", "[Settings]\n")
        real = os.replace

        def busy(src, dst, *a, **k):
            if str(dst) == str(p):
                raise OSError(errno.EBUSY, "busy")
            return real(src, dst, *a, **k)
        with mock.patch("consistency.settings_ini.os.replace", busy):
            self.assertEqual(settings_ini.apply(True), {})
        self.assertTrue(settings_ini.prefer_dark("gtk3"))
        self.assertEqual(list(p.parent.glob(".settings-*")), [])


class CompatTest(unittest.TestCase):
    def test_apply_is_idempotent_and_status(self):
        css = LIGHT + SIDEBAR
        self.assertEqual(compat.status(css), "missing")
        out, fixes = compat.apply(css)
        self.assertEqual(fixes, ["nautilus-sidebar"])
        self.assertEqual(compat.status(out), "applied")
        self.assertEqual(compat.apply(out)[0], out)
        self.assertIn("min-height: 36px", out)
        self.assertIn("min-height: 0", out)
        self.assertEqual(compat.status(out.replace("36px", "30px")), "modified")
        self.assertEqual(compat.status(LIGHT), "unneeded")
        self.assertEqual(compat.status(SIDEBAR + "a {"), "unparseable")
        self.assertEqual(compat.apply(SIDEBAR + "/* open")[0], SIDEBAR + "/* open")
        crlf = css.replace("\n", "\r\n")
        self.assertEqual(compat.status(compat.apply(crlf)[0]), "applied")

    def test_uncompiled_scss(self):
        self.assertTrue(compat.has_uncompiled_scss(":root { --blue-1: $blue_1; }"))
        self.assertFalse(compat.has_uncompiled_scss("a { color: #fff; } /* $x */"))


if __name__ == "__main__":
    unittest.main()
