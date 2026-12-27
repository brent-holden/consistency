# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from unittest import mock

from util import FakeHomeTest

from consistency import qt, snap


class QtTest(FakeHomeTest):
    def test_native_platform_theme(self):
        with mock.patch.dict("os.environ", {"QT_QPA_PLATFORMTHEME": "gtk3"}), \
                mock.patch.object(qt.paths, "in_flatpak", return_value=False):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("QT_QPA_PLATFORMTHEME=gtk3", detail)

    def test_native_tool_present(self):
        with mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch.object(qt.paths, "in_flatpak", return_value=False), \
                mock.patch.object(qt.shutil, "which",
                                  side_effect=lambda n: "/usr/bin/qt5ct"
                                  if n == "qt5ct" else None):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("qt5ct", detail)

    def test_native_leftover_config_is_not_installed(self):
        (self.config / "qt5ct").mkdir(parents=True)
        with mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(self.config)},
                             clear=True), \
                mock.patch.object(qt.paths, "in_flatpak", return_value=False), \
                mock.patch.object(qt.shutil, "which", return_value=None):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("settings found", detail)
        self.assertNotIn("is installed", detail)

    def test_native_nothing(self):
        with mock.patch.dict("os.environ", {}, clear=True), \
                mock.patch.object(qt.paths, "in_flatpak", return_value=False), \
                mock.patch.object(qt.shutil, "which", return_value=None):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("Not covered", detail)

    def test_flatpak_host_tool(self):
        with mock.patch.object(qt.paths, "in_flatpak", return_value=True), \
                mock.patch.object(qt, "_host_tool_present", return_value=True):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("installed on the host", detail)

    def test_flatpak_cannot_inspect(self):
        with mock.patch.object(qt.paths, "in_flatpak", return_value=True), \
                mock.patch.object(qt, "_host_tool_present", return_value=False):
            state, detail = qt.status()
        self.assertEqual(state, "info")
        self.assertIn("can't inspect", detail)
        self.assertNotIn("Not covered", detail)


class SnapTest(FakeHomeTest):
    def test_native_absent(self):
        with mock.patch.object(snap.paths, "in_flatpak", return_value=False), \
                mock.patch.object(snap.shutil, "which", return_value=None), \
                mock.patch.object(snap.Path, "is_dir", return_value=False):
            state, detail = snap.status()
        self.assertEqual(state, "info")
        self.assertIn("isn't in use", detail)

    def test_native_present(self):
        with mock.patch.object(snap.paths, "in_flatpak", return_value=False), \
                mock.patch.object(snap.shutil, "which",
                                  return_value="/usr/bin/snap"):
            state, detail = snap.status()
        self.assertEqual(state, "info")
        self.assertIn("theme snaps", detail)

    def test_flatpak_host_snap(self):
        with mock.patch.object(snap.paths, "in_flatpak", return_value=True), \
                mock.patch.object(snap.Path, "exists", return_value=True):
            state, detail = snap.status()
        self.assertEqual(state, "info")
        self.assertIn("present on the host", detail)

    def test_flatpak_cannot_inspect(self):
        with mock.patch.object(snap.paths, "in_flatpak", return_value=True), \
                mock.patch.object(snap.Path, "exists", return_value=False):
            state, detail = snap.status()
        self.assertEqual(state, "info")
        self.assertIn("can't inspect", detail)
        self.assertNotIn("isn't in use", detail)


class ReadOnlyTest(FakeHomeTest):
    def test_status_writes_nothing(self):
        before = set(self.home.rglob("*"))
        with mock.patch.object(qt.paths, "in_flatpak", return_value=False), \
                mock.patch.object(snap.paths, "in_flatpak", return_value=False):
            self.assertEqual(qt.status()[0], "info")
            self.assertEqual(snap.status()[0], "info")
        self.assertEqual(set(self.home.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()