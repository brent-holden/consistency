# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from util import FakeHomeTest

from consistency import themes


class DiscoverTest(FakeHomeTest):
    def test_kinds(self):
        self.make_style("Full", gtk4=True, shell=True)
        self.make_style("Old", gtk4=False)
        found = themes.discover()
        full = found.style("Full")
        self.assertEqual(full.kinds, frozenset({"gtk3", "gtk4", "shell"}))
        self.assertFalse(found.style("Old").has_gtk4)
        self.assertEqual([t.name for t in found.shells], ["Full"])

    def test_user_folder_wins_over_legacy_and_system(self):
        self.make_style("Same", root=self.system / "themes")
        self.make_style("Same", root=self.home / ".themes")
        self.make_style("Same")
        self.assertEqual(themes.discover().style("Same").location, "user")

    def test_legacy_wins_over_system(self):
        self.make_style("Same", root=self.system / "themes")
        self.make_style("Same", root=self.home / ".themes")
        self.assertEqual(themes.discover().style("Same").location, "legacy")

    def test_only_user_folder_is_visible_to_flatpak(self):
        self.make_style("Sys", root=self.system / "themes")
        self.make_style("Leg", root=self.home / ".themes")
        self.make_style("Mine")
        found = themes.discover()
        self.assertFalse(found.style("Sys").visible_to_flatpak)
        self.assertFalse(found.style("Leg").visible_to_flatpak)
        self.assertTrue(found.style("Mine").visible_to_flatpak)

    def test_icons_and_cursors(self):
        self.make_icons("Tela")
        self.make_icons("Bibata", cursors=True)
        self.make_icons("hicolor")
        found = themes.discover()
        self.assertEqual([t.name for t in found.icons], ["Tela"])
        self.assertEqual([t.name for t in found.cursors], ["Bibata"])

    def test_sorted_case_insensitively_and_hidden_skipped(self):
        for n in ("b-theme", "A-theme", ".hidden"):
            self.make_style(n)
        self.assertEqual([t.name for t in themes.discover().styles], ["A-theme", "b-theme"])

    def test_folder_without_styles_is_not_a_theme(self):
        (self.user_themes / "Empty").mkdir(parents=True)
        self.write(self.user_themes / "OnlyIndex" / "index.theme", "[X]\n")
        self.assertEqual(themes.discover().styles, ())

    def test_missing_folders_are_fine(self):
        found = themes.discover()
        self.assertEqual((found.styles, found.icons, found.cursors), ((), (), ()))


if __name__ == "__main__":
    unittest.main()
