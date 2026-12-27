# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from util import FakeHomeTest

from consistency import themes


class CssCascadeTest(FakeHomeTest):
    def style(self, css, dark_css=None, gtk4_css=None):
        d = self.user_themes / "Theme"
        self.write(d / "gtk-3.0" / "gtk.css", css)
        if dark_css is not None:
            self.write(d / "gtk-3.0" / "gtk-dark.css", dark_css)
        if gtk4_css is not None:
            self.write(d / "gtk-4.0" / "gtk.css", gtk4_css)
        return d

    def test_last_definition_wins(self):
        d = self.style("@define-color theme_bg_color #ffffff;"
                       "@define-color theme_bg_color #000000;")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#000000")

    def test_import_overrides_then_later_definition_wins(self):
        d = self.style("@define-color theme_bg_color #111111;"
                       '@import url("more.css");')
        self.write(d / "gtk-3.0" / "more.css",
                   "@define-color theme_bg_color #222222;")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#222222")
        self.write(d / "gtk-3.0" / "gtk.css",
                   '@import url("more.css");'
                   "@define-color theme_bg_color #333333;")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#333333")

    def test_final_non_literal_is_unknown(self):
        d = self.style("@define-color theme_bg_color #111111;"
                       "@define-color theme_bg_color shade(#111111, 0.5);")
        self.assertIsNone(themes.scheme_from_colors(themes.css_colors(d)))

    def test_gtk_dark_is_replacement_not_overlay(self):
        d = self.style("@define-color theme_bg_color #fafafa;"
                       "@define-color theme_base_color #ffffff;",
                       dark_css="@define-color theme_bg_color #202020;")
        dark = themes.css_colors(d, dark=True)
        self.assertEqual(dark["theme_bg_color"], "#202020")
        self.assertNotIn("theme_base_color", dark)

    def test_media_blocks_and_imports_route_to_variants(self):
        d = self.style(
            "@define-color theme_bg_color #fafafa;"
            "@media (prefers-color-scheme: dark) {"
            "  @define-color theme_bg_color #202020;"
            "}"
            '@import url("dark.css") (prefers-color-scheme: dark);')
        self.write(d / "gtk-3.0" / "dark.css",
                   "@define-color theme_base_color #101010;")
        light = themes.css_colors(d)
        dark = themes.css_colors(d, dark=True)
        self.assertEqual(light["theme_bg_color"], "#fafafa")
        self.assertNotIn("theme_base_color", light)
        self.assertEqual(dark["theme_bg_color"], "#202020")
        self.assertEqual(dark["theme_base_color"], "#101010")

    def test_not_media_query_routes_to_the_other_variant(self):
        d = self.style(
            "@define-color theme_bg_color #202020;"
            "@media not (prefers-color-scheme: dark) {"
            "  @define-color theme_bg_color #fafafa;"
            "}")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#fafafa")
        self.assertEqual(themes.css_colors(d, dark=True)["theme_bg_color"],
                         "#202020")

    def test_negated_unknown_media_applies_to_both_variants(self):
        for query in ("not print", "not (min-width: 1px)",
                      "not (prefers-color-scheme: no-preference)"):
            d = self.style(
                f"@media {query} {{"
                "  @define-color theme_bg_color #123456;"
                "}")
            self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#123456")
            self.assertEqual(themes.css_colors(d, dark=True)["theme_bg_color"],
                             "#123456")

    def test_media_query_list_applies_to_both_variants(self):
        d = self.style(
            "@media (prefers-color-scheme: dark), (prefers-color-scheme: light) {"
            "  @define-color theme_bg_color #123456;"
            "}")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#123456")
        self.assertEqual(themes.css_colors(d, dark=True)["theme_bg_color"],
                         "#123456")

    def test_import_with_embedded_nul_is_skipped(self):
        d = self.style('@import url("foo\x00bar.css");\n'
                       "@define-color theme_bg_color #123456;")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#123456")

    def test_import_url_with_quoted_closing_paren(self):
        d = self.style('@import url("my)file.css");')
        self.write(d / "gtk-3.0" / "my)file.css",
                   "@define-color theme_bg_color #123456;")
        self.assertEqual(themes.css_colors(d)["theme_bg_color"], "#123456")

    def test_deeply_nested_media_is_bounded(self):
        css = ("@media (prefers-color-scheme: dark) {" * 200
               + "@define-color theme_bg_color #123456;" + "}" * 200)
        d = self.style(css)
        self.assertEqual(themes.css_colors(d), {})
        self.assertEqual(themes.css_colors(d, dark=True), {})

    def test_nested_media_intersects(self):
        d = self.style(
            "@media (prefers-color-scheme: dark) {"
            "  @media (prefers-color-scheme: light) {"
            "    @define-color theme_bg_color #ffffff;"
            "  }"
            "}")
        self.assertNotIn("theme_bg_color", themes.css_colors(d))
        self.assertNotIn("theme_bg_color", themes.css_colors(d, dark=True))

    def test_imports_outside_theme_are_skipped(self):
        outside = self.home / "outside.css"
        outside.write_text("@define-color theme_bg_color #123456;")
        d = self.style(f'@import url("file://{outside}");'
                       '@import url("../../outside.css");')
        self.assertEqual(themes.css_colors(d), {})

    def test_gtk4_fallback_only_without_a_gtk3_file(self):
        # Review m1: a GTK 3 file with no literal background stays unknown
        # for that variant rather than borrowing GTK 4's colors.
        d = self.style("@define-color theme_fg_color #111111;",
                       gtk4_css="@define-color theme_bg_color #abcdef;")
        self.assertEqual(themes.css_colors(d), {"theme_fg_color": "#111111"})
        d = self.user_themes / "Gtk4Only"
        self.write(d / "gtk-4.0" / "gtk.css",
                   "@define-color theme_bg_color #abcdef;")
        self.assertEqual(themes.css_colors(d), {"theme_bg_color": "#abcdef"})

    def test_palette_order_and_default(self):
        d = self.style("@define-color theme_text_color #000000;"
                       "@define-color theme_bg_color #fafafa;"
                       "@define-color accent_color shade(#fff, .5);")
        self.assertEqual(themes.palette(d),
                         [("theme_bg_color", "#fafafa"),
                          ("theme_text_color", "#000000")])
        self.assertEqual([role for role, _ in themes.default_palette()],
                         ["theme_bg_color", "theme_fg_color", "theme_base_color",
                          "theme_text_color", "theme_selected_bg_color", "accent_color"])

    def test_fingerprint_follows_symlinked_root(self):
        real = self.user_themes / "Real"
        self.write(real / "gtk-3.0" / "gtk.css", "/* real */")
        link = self.user_themes / "Link"
        link.symlink_to(real, target_is_directory=True)
        self.assertEqual(themes.fingerprint(link), themes.fingerprint(real))

    def test_fingerprint_and_tree_hash(self):
        d = self.style("@define-color theme_bg_color #fafafa;")
        self.assertTrue(themes.fingerprint(d))
        self.assertEqual(themes.fingerprint(d), themes.fingerprint(d))
        self.assertEqual(themes.tree_hash(d), themes.tree_hash(d))
        self.assertEqual(themes.fingerprint(d / "missing"), "")
        self.assertIsNone(themes.tree_hash(d / "missing"))
        before = themes.tree_hash(d)
        self.write(d / "gtk-3.0" / "new.css", "/* new */")
        self.assertNotEqual(themes.tree_hash(d), before)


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
