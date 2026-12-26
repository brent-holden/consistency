# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from util import FakeHomeTest

from consistency import flatpak


class FlatpakOverrideTest(FakeHomeTest):
    @property
    def global_file(self):
        return self.data / "flatpak" / "overrides" / "global"

    @property
    def self_file(self):
        return self.data / "flatpak" / "overrides" / "io.github.brent_holden.Consistency"

    def test_turning_on_adds_read_only_entries(self):
        self.assertFalse(flatpak.shared())
        flatpak.set_shared(True)
        self.assertTrue(flatpak.shared())
        text = self.global_file.read_text()
        self.assertIn("xdg-data/themes:ro", text)
        self.assertIn("xdg-config/gtk-4.0:ro", text)

    def test_other_settings_are_kept(self):
        self.write(self.global_file, "[Context]\nfilesystems=~/Music:ro;\nsockets=x11;\n"
                                     "[Environment]\nFOO=bar\n")
        flatpak.set_shared(True)
        flatpak.set_shared(False)
        text = self.global_file.read_text()
        self.assertIn("~/Music:ro", text)
        self.assertIn("sockets=x11", text)
        self.assertIn("FOO=bar", text)
        self.assertNotIn("xdg-data/themes", text)

    def test_blocking_entry_is_replaced(self):
        self.write(self.global_file, "[Context]\nfilesystems=!xdg-data/themes;\n")
        flatpak.set_shared(True)
        text = self.global_file.read_text()
        self.assertNotIn("!xdg-data/themes", text)
        self.assertTrue(flatpak.shared())

    def test_own_override_keeps_write_access(self):
        """Regression (Looky 1.6 to 1.7): the global read-only entries apply to
        the app too and made its own theme folders read-only."""
        flatpak.set_shared(True)
        self.assertIn("xdg-data/themes:create", self.self_file.read_text())
        flatpak.set_shared(False)
        self.assertFalse(self.self_file.exists())

    def test_repair_when_shared_by_hand(self):
        """Regression: the global override was set with `flatpak override`
        (or by another app), so Consistency never wrote its own override
        and was locked out of ~/.local/share/themes inside the sandbox."""
        self.write(self.global_file,
                   "[Context]\nfilesystems=xdg-config/gtk-4.0:ro;xdg-data/themes:ro;\n")
        self.assertTrue(flatpak.shared())
        self.assertFalse(flatpak.self_ok())
        self.assertFalse(flatpak.repair_self())   # (not sandboxed: no restart)
        self.assertTrue(flatpak.self_ok())
        self.assertIn("xdg-config/gtk-4.0:create", self.self_file.read_text())

    def test_repair_leaves_unshared_alone(self):
        self.assertTrue(flatpak.self_ok())
        flatpak.repair_self()
        self.assertFalse(self.self_file.exists())

    def test_test_mode_refuses(self):
        import os
        os.environ["CONSISTENCY_NO_HOST_WRITES"] = "1"
        with self.assertRaises(flatpak.FlatpakError):
            flatpak.set_shared(True)
        self.assertFalse(self.global_file.exists())


if __name__ == "__main__":
    unittest.main()
