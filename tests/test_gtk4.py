# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import unittest

from util import FakeHomeTest

from consistency import gtk4, themes


class Gtk4Test(FakeHomeTest):
    @property
    def cfg(self):
        return self.config / "gtk-4.0"

    def test_apply_copies_styles_and_records_them(self):
        d = self.make_style("Fluent-Dark")
        gtk4.apply("Fluent-Dark", d)
        self.assertIn("Fluent-Dark gtk4", (self.cfg / "gtk.css").read_text())
        self.assertTrue((self.cfg / "assets" / "check.svg").is_file())
        self.assertEqual(gtk4.applied(), "Fluent-Dark")
        self.assertFalse(gtk4.broken())
        self.assertFalse(gtk4.foreign())

    def test_users_own_files_are_backed_up_and_restored(self):
        self.write(self.cfg / "gtk.css", "/* mine */")
        self.write(self.cfg / "settings.ini", "[Settings]\n")
        gtk4.apply("A", self.make_style("A"))
        self.assertEqual((self.cfg / ".consistency-backup" / "gtk.css").read_text(),
                         "/* mine */")
        self.assertTrue((self.cfg / "settings.ini").is_file())
        gtk4.apply("B", self.make_style("B"))   # switching keeps the original backup
        self.assertEqual((self.cfg / ".consistency-backup" / "gtk.css").read_text(),
                         "/* mine */")
        gtk4.revert()
        self.assertEqual((self.cfg / "gtk.css").read_text(), "/* mine */")
        self.assertFalse((self.cfg / "assets").exists())
        self.assertFalse((self.cfg / ".consistency-backup").exists())
        self.assertTrue((self.cfg / "settings.ini").is_file())
        self.assertEqual(gtk4.applied(), "")

    def test_apply_records_source_path_and_fingerprint(self):
        d = self.make_style("Mine")
        gtk4.apply("Mine", d)
        state = gtk4._read_state()
        self.assertEqual(state["source_path"], str(d))
        self.assertEqual(state["source_fp"],
                         themes.fingerprint(d / "gtk-4.0"))
        self.assertFalse(gtk4.stale())

    def test_stale_compares_original_source_not_the_copy(self):
        source = self.make_style("Sys", root=self.system / "themes")
        copy = self.user_themes / "Sys"
        shutil.copytree(source, copy, symlinks=True)
        source_fp = themes.fingerprint(source / "gtk-4.0")
        gtk4.apply("Sys", copy, source_path=source, source_fp=source_fp)
        self.assertFalse(gtk4.stale())
        (source / "gtk-4.0" / "gtk.css").write_text("/* changed source */")
        self.assertTrue(gtk4.stale())
        # Re-applying the old copy with its old source fingerprint does not
        # make the source look fresh.
        gtk4.apply("Sys", copy, source_path=source, source_fp=source_fp)
        self.assertTrue(gtk4.stale())

    def test_symlinked_theme_root_outside_roots_keeps_source(self):
        outside = self.home / "outside"
        self.write(outside / "gtk-4.0" / "gtk.css", "/* outside */")
        link = self.home / ".themes" / "Outside"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside, target_is_directory=True)
        gtk4.apply("Outside", link)
        state = gtk4._read_state()
        self.assertEqual(state["source_path"], str(link))
        self.assertFalse(gtk4.stale())
        (outside / "gtk-4.0" / "gtk.css").write_text("/* changed */")
        self.assertTrue(gtk4.stale())

    def test_missing_created_file_is_incomplete(self):
        d = self.make_style("Mine")
        gtk4.apply("Mine", d)
        self.assertFalse(gtk4.incomplete())
        (self.cfg / "gtk.css").unlink()
        self.assertTrue(gtk4.incomplete())

    def test_old_state_without_source_is_not_stale(self):
        self.write(self.cfg / gtk4.STATE,
                   '{"theme": "Old", "created": []}')
        self.assertEqual(gtk4._read_state()["source_path"], "")
        self.assertFalse(gtk4.stale())

    def test_theme_without_gtk4_refused(self):
        d = self.make_style("Old", gtk4=False)
        with self.assertRaises(gtk4.Gtk4Error):
            gtk4.apply("Old", d)

    def test_revert_with_nothing_applied_is_harmless(self):
        gtk4.revert()
        self.assertFalse(self.cfg.exists() and any(self.cfg.iterdir()))

    def test_foreign_styles_detected(self):
        self.write(self.cfg / "gtk.css", "/* copied by hand */")
        self.assertTrue(gtk4.foreign())

    def test_links_outside_the_theme_are_not_followed(self):
        d = self.make_style("Linky")
        secret = self.write(self.home / "secret.txt", "secret")
        (d / "gtk-4.0" / "leak.txt").symlink_to(secret)
        gtk4.apply("Linky", d)
        self.assertFalse((self.cfg / "leak.txt").exists())


class GresourceRegressionTest(FakeHomeTest):
    """Regression: themes like WhiteSur ship gtk-4.0/gtk.css as an @import
    from a gtk.gresource.  GTK 4 never loads that bundle from
    ~/.config/gtk-4.0, so a plain copy silently did nothing and libadwaita
    apps kept their default look while GTK 3 apps got the theme."""

    @property
    def cfg(self):
        return self.config / "gtk-4.0"

    def test_bundle_is_unpacked_into_plain_files(self):
        d = self.make_gresource_style("WhiteSur-Dark")
        gtk4.apply("WhiteSur-Dark", d)
        css = (self.cfg / "gtk.css").read_text()
        self.assertIn("WhiteSur-Dark packed gtk4", css)
        self.assertNotIn("resource://", css)
        self.assertIn('url("assets/b.svg")', (self.cfg / "base.css").read_text())
        self.assertEqual((self.cfg / "assets" / "a.png").read_text(), "png")
        self.assertFalse((self.cfg / "gtk.gresource").exists())
        self.assertFalse(gtk4.broken())

    def test_theme_itself_is_left_untouched(self):
        d = self.make_gresource_style("WhiteSur-Dark")
        gtk4.apply("WhiteSur-Dark", d)
        self.assertTrue((d / "gtk-4.0" / "gtk.gresource").is_file())
        self.assertIn("resource://", (d / "gtk-4.0" / "gtk.css").read_text())

    def test_stub_copy_is_detected_as_broken(self):
        self.write(self.cfg / "gtk.css", '@import url("resource:///org/gnome/theme/gtk.css");')
        self.assertTrue(gtk4.broken())

    def test_gtk_own_resources_are_not_flagged(self):
        self.write(self.cfg / "gtk.css", '@import url("resource:///org/gtk/libgtk/x.css");')
        self.assertFalse(gtk4.broken())

    def test_revert_removes_unpacked_files(self):
        gtk4.apply("WhiteSur-Dark", self.make_gresource_style("WhiteSur-Dark"))
        gtk4.revert()
        self.assertFalse((self.cfg / "base.css").exists())
        self.assertFalse((self.cfg / "assets").exists())

    def test_bundle_missing_is_an_error_not_a_silent_copy(self):
        d = self.make_style("Half")
        self.write(d / "gtk-4.0" / "gtk.css", '@import url("resource:///org/x/theme/gtk.css");')
        with self.assertRaises(gtk4.Gtk4Error):
            gtk4.apply("Half", d)
        self.assertFalse((self.cfg / "gtk.css").exists())


if __name__ == "__main__":
    unittest.main()
