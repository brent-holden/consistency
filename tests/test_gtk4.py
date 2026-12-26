# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from util import FakeHomeTest

from consistency import gtk4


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
