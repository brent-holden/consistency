# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""Debounced file monitoring for live theme updates.

The watcher only reports that something changed; the window decides whether
to reload.  Missing paths are skipped (the engine adds existing parents for
creation events) and everything is cancelled on close.
"""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

DEBOUNCE_MS = 400


class Watcher:
    def __init__(self, callback) -> None:
        self._callback = callback
        # key -> (monitor, (device, inode)); the identity lets set_paths
        # re-arm a monitor whose directory was replaced by a rename.
        self._monitors: dict[str, tuple[Gio.FileMonitor, tuple[int, int]]] = {}
        self._timer = 0
        self._closed = False

    @staticmethod
    def _identity(path: Path):
        try:
            info = path.stat()
        except OSError:
            return None
        return info.st_dev, info.st_ino

    def set_paths(self, paths) -> None:
        """Monitor exactly ``paths`` (existing files/directories only).

        A monitor whose path was replaced (new inode) is recreated; a Gio
        directory monitor does not follow a rename-replacement.
        """
        if self._closed:
            return
        wanted = {}
        for path in paths:
            path = Path(path)
            if not path.exists():
                continue
            identity = self._identity(path)
            if identity is not None:
                wanted[str(path)] = (path, identity)
        for key in list(self._monitors):
            if key not in wanted:
                monitor, _identity = self._monitors.pop(key)
                monitor.cancel()
        for key, (path, identity) in wanted.items():
            existing = self._monitors.get(key)
            if existing is not None:
                if existing[1] == identity:
                    continue
                existing[0].cancel()
                del self._monitors[key]
            try:
                file = Gio.File.new_for_path(key)
                if file.query_file_type(Gio.FileQueryInfoFlags.NONE, None) \
                        == Gio.FileType.DIRECTORY:
                    monitor = file.monitor_directory(Gio.FileMonitorFlags.NONE, None)
                else:
                    monitor = file.monitor_file(Gio.FileMonitorFlags.NONE, None)
            except GLib.Error:
                continue
            monitor.connect("changed", self._changed)
            self._monitors[key] = (monitor, identity)

    def _changed(self, monitor, file, _other, event) -> None:
        if self._closed:
            return
        if event in (Gio.FileMonitorEvent.DELETED, Gio.FileMonitorEvent.RENAMED):
            # A watched directory/file went away; drop the dead monitor so
            # the next set_paths() creates a fresh one.
            path = file.get_path()
            if path is not None:
                for key, (watched, _identity) in list(self._monitors.items()):
                    if watched is monitor and key == path:
                        watched.cancel()
                        del self._monitors[key]
                        break
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(DEBOUNCE_MS, self._fire)

    def _fire(self) -> bool:
        self._timer = 0
        if not self._closed:
            self._callback()
        return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        for monitor, _identity in self._monitors.values():
            monitor.cancel()
        self._monitors.clear()