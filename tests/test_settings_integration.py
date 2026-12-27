# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration test for the real GSettingsBackend against a private dconf.

A plain ``DCONF_PROFILE`` test is unsafe on systemd desktops: D-Bus activation
can start the real user's dconf service and write the real database.  This test
therefore starts a private ``dbus-run-session`` and puts a private
``ca.desrt.dconf.service`` (with no ``SystemdService``) first in
``XDG_DATA_DIRS``.  HOME, the XDG directories, the dconf profile and the bus are
all throwaway, and the test asserts that the real ``~/.config/dconf`` is
untouched.
"""

from __future__ import annotations

import glob
import json
import os
import pwd
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"
SCHEMA = "org.gnome.desktop.interface"
KEY = "gtk-theme"

_HELPER = r"""
import json
import os
from pathlib import Path

from consistency.settings import GSettingsBackend, Settings

schema = "org.gnome.desktop.interface"
key = "gtk-theme"
backend = GSettingsBackend()
initial = backend.get(schema, key)
backend.set(schema, key, "ConsistencyIntegrationTheme")
after_set = backend.get(schema, key)
backend.reset(schema, key)
after_reset = backend.get(schema, key)

settings = Settings(backend)
settings.set("style", "ConsistencySettingsTheme")
via_settings = settings.get("style")
settings.set("style", "")
after_settings_reset = settings.get("style")

print(json.dumps({
    "initial": initial,
    "after_set": after_set,
    "after_reset": after_reset,
    "via_settings": via_settings,
    "after_settings_reset": after_settings_reset,
    "home": str(Path.home()),
    "xdg_config_home": os.environ.get("XDG_CONFIG_HOME", ""),
    "dconf_profile": os.environ.get("DCONF_PROFILE", ""),
    "bus": os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""),
}))
"""


def _find_dconf_service() -> str | None:
    for candidate in ("/usr/libexec/dconf-service",
                      "/usr/lib/dconf/dconf-service"):
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    dirs = [d for d in os.environ.get("XDG_DATA_DIRS", "").split(os.pathsep) if d]
    dirs += ["/usr/local/share", "/usr/share"]
    for directory in dirs:
        service = Path(directory) / "dbus-1" / "services" / "ca.desrt.dconf.service"
        try:
            lines = service.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if line.startswith("Exec="):
                parts = line[len("Exec="):].strip().split()
                if parts and Path(parts[0]).is_file() \
                        and os.access(parts[0], os.X_OK):
                    return parts[0]
    return None


def _have_dconf_gio_module() -> bool:
    patterns = (
        "/usr/lib64/gio/modules/libdconfsettings.so",
        "/usr/lib/gio/modules/libdconfsettings.so",
        "/usr/lib/*/gio/modules/libdconfsettings.so",
        "/usr/local/lib/gio/modules/libdconfsettings.so",
        "/usr/local/lib/*/gio/modules/libdconfsettings.so",
    )
    return any(glob.glob(pattern) for pattern in patterns)


def _real_dconf_snapshot():
    """(directory, {name: (mtime_ns, size)}) for the real user's dconf."""
    try:
        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except KeyError:
        home = Path(os.path.expanduser("~"))
    directory = home / ".config" / "dconf"
    if not directory.is_dir():
        return str(directory), None
    entries = {}
    for entry in directory.iterdir():
        try:
            stat = entry.stat()
        except OSError:
            continue
        entries[entry.name] = (stat.st_mtime_ns, stat.st_size)
    return str(directory), entries


class GSettingsBackendIntegrationTest(unittest.TestCase):
    def test_get_set_reset_round_trip_on_a_private_dconf(self) -> None:
        if shutil.which("dbus-run-session") is None:
            self.skipTest("dbus-run-session is not installed")
        if shutil.which("gsettings") is None:
            self.skipTest("gsettings is not installed")
        service = _find_dconf_service()
        if service is None:
            self.skipTest("dconf-service was not found")
        if not _have_dconf_gio_module():
            self.skipTest("the dconf GIO settings backend is not installed")

        tmp = Path(tempfile.mkdtemp(prefix="consistency-dconf-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        services = tmp / "dbus" / "dbus-1" / "services"
        services.mkdir(parents=True)
        config = tmp / "config"
        (config / "dconf").mkdir(parents=True)
        for name in ("data", "state", "cache", "runtime"):
            (tmp / name).mkdir()
        (tmp / "runtime").chmod(0o700)

        # Private activation file: no SystemdService, so the real user's
        # dconf.service cannot be used even on a systemd desktop.
        service_file = services / "ca.desrt.dconf.service"
        service_file.write_text(
            f"[D-BUS Service]\nName=ca.desrt.dconf\nExec={service}\n",
            encoding="utf-8")
        self.assertNotIn("SystemdService", service_file.read_text(encoding="utf-8"))
        profile = config / "dconf" / "profile"
        profile.write_text("user-db:user\n", encoding="utf-8")

        parent_bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        env = dict(os.environ)
        for name in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SESSION_BUS_PID",
                     "GSETTINGS_SCHEMA_DIR", "PYTHONHOME", "PYTHONSTARTUP"):
            env.pop(name, None)
        existing_dirs = env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
        env.update(
            HOME=str(tmp),
            XDG_CONFIG_HOME=str(config),
            XDG_DATA_HOME=str(tmp / "data"),
            XDG_STATE_HOME=str(tmp / "state"),
            XDG_CACHE_HOME=str(tmp / "cache"),
            XDG_RUNTIME_DIR=str(tmp / "runtime"),
            XDG_DATA_DIRS=os.pathsep.join([str(tmp / "dbus"), existing_dirs]),
            DCONF_PROFILE=str(profile),
            GSETTINGS_BACKEND="dconf",
            GIO_USE_VFS="local",
            PYTHONPATH=str(SRC),
        )

        listed = subprocess.run(["gsettings", "list-schemas"], env=env,
                                capture_output=True, text=True)
        if listed.returncode != 0 or SCHEMA not in listed.stdout.splitlines():
            self.skipTest(f"{SCHEMA} schema is not installed")

        real_before = _real_dconf_snapshot()
        proc = subprocess.Popen(
            ["dbus-run-session", "--", sys.executable, "-c", _HELPER],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            start_new_session=True)
        try:
            out, err = proc.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, err = proc.communicate()
            self.fail("private dconf session timed out\n"
                      f"stdout:\n{out}\nstderr:\n{err}")
        self.assertEqual(
            proc.returncode, 0,
            "private dconf helper failed\n"
            f"stdout:\n{out}\nstderr:\n{err}")
        self.assertEqual(_real_dconf_snapshot(), real_before,
                         "the test touched the real ~/.config/dconf")

        data = json.loads(out)
        self.assertTrue(data["initial"])
        self.assertEqual(data["after_set"], "ConsistencyIntegrationTheme")
        self.assertEqual(data["after_reset"], data["initial"])
        self.assertEqual(data["via_settings"], "ConsistencySettingsTheme")
        self.assertEqual(data["after_settings_reset"], data["initial"])

        # The dconf database was created in the throwaway profile, not at home.
        self.assertTrue((config / "dconf" / "user").is_file())
        self.assertEqual(Path(data["home"]), tmp)
        self.assertEqual(Path(data["xdg_config_home"]), config)
        self.assertEqual(Path(data["dconf_profile"]), profile)
        self.assertTrue(data["bus"])
        self.assertNotEqual(data["bus"], parent_bus)


if __name__ == "__main__":
    unittest.main()