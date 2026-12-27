# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Brent Holden
"""gtk-application-prefer-dark-theme in ~/.config/gtk-{3,4}.0/settings.ini.

GTK 3 (and Electron, which draws its title bar with GTK 3) picks a theme's
dark variant from this key, not from the desktop's color-scheme, so a dark
desktop with ``=0`` (or no settings.ini) leaves those apps light.  This
module keeps the key in line with the Dark Style switch:

* Everything else in the file is kept byte for byte (other keys, comments,
  order, CRLF line endings).
* Before overwriting a file the user wrote or edited, its current bytes
  are recorded in ``.consistency-settings.json`` next to it, and every write
  records a hash of what was written, so a file the user edited afterwards
  is never treated as ours (undo then restores only the key).
* A file is only ever removed when it holds nothing but our key
  (:func:`discard_generated`), so no content is lost and a generated file
  never blocks GTK 4's backup of the user's own settings.ini.
* A file GLib's key file parser would reject is ignored by GTK, so it is
  read as "not dark" and never written over.
* Writes are atomic (temp file + rename) with an in-place fallback when the
  file is a mount point (EBUSY).
* A symlinked settings.ini (Home Manager, a dotfiles repo) is never
  followed for writing or replaced; a read-only one is left alone.  Either
  is reported only while its value is actually wrong.
* No file is created just to say ``0``: that is GTK's default.

Booleans are read exactly the way GLib's key files do: after trimming
whitespace, only ``true``/``1`` are true and only ``false``/``0`` are
false (case-sensitive).  Anything else is invalid, which GTK treats as the
default (false).
"""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from . import paths
from .i18n import _

KEY = "gtk-application-prefer-dark-theme"
STATE_NAME = ".consistency-settings.json"
FILES = ("gtk3", "gtk4")
GROUP = "Settings"
_MAX_BYTES = 1024 * 1024
_GROUP_LINE = re.compile(r"^\s*\[([^\]]*)\]\s*$")


class SettingsIniError(Exception):
    pass


def _dir(which: str) -> Path:
    if which == "gtk3":
        return paths.gtk3_config_dir()
    if which == "gtk4":
        return paths.gtk4_config_dir()
    raise ValueError(which)


def path(which: str) -> Path:
    return _dir(which) / "settings.ini"


def _state_path(which: str) -> Path:
    return _dir(which) / STATE_NAME


def _display(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


# --- parsing ---------------------------------------------------------------

def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def _key_lines(lines: list[str]) -> list[tuple[int, str]]:
    """``(index, raw value)`` of every KEY line inside a [Settings] group."""
    found = []
    group = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _GROUP_LINE.match(line)
        if match:
            group = match.group(1)
            continue
        if group != GROUP:
            continue
        name, sep, value = stripped.partition("=")
        if sep and name.rstrip() == KEY:
            found.append((index, value))
    return found


def valid(text: str) -> bool:
    """Whether GLib's key file parser accepts ``text``.  When it doesn't,
    GTK ignores the whole file, so it must be treated as unknown and never
    written over."""
    if any("\udc80" <= c <= "\udcff" for c in text):
        return False   # not UTF-8 (surrogate-escaped bytes)
    in_group = False
    for line in _lines(text):
        # GLib skips leading whitespace and drops the CR of a CRLF.
        stripped = line.lstrip(" \t\n\r\f\v").rstrip("\r\n")
        if not stripped.strip() or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            # g_key_file_line_is_group: spaces and tabs may follow "]".
            if not re.fullmatch(r"\[[^\[\]]+\][ \t]*", stripped):
                return False
            in_group = True
            continue
        name, sep, _value = stripped.partition("=")
        if not sep or not name.strip() or not in_group:
            return False   # not a key, or a key before any group
    return True


def _glib_bool(value: str | None) -> bool | None:
    """GLib's g_key_file boolean parsing: None when invalid."""
    if value is None:
        return None
    value = value.strip()
    if value in ("true", "1"):
        return True
    if value in ("false", "0"):
        return False
    return None


def raw_value(text: str) -> str | None:
    """The raw value GTK uses (the last one), or None when absent."""
    found = _key_lines(_lines(text))
    return found[-1][1].strip() if found else None


def effective(text: str | None) -> bool:
    """What GTK reads: a missing or invalid value, or a file GLib rejects,
    means false."""
    if text is None or not valid(text):
        return False
    return bool(_glib_bool(raw_value(text)))


def _generated_only(text: str) -> bool:
    """Nothing in it but our key (and an empty [Settings] group): content
    that exists nowhere else, so removing it loses nothing."""
    rest = set_key(text, None).strip()
    return rest in ("", f"[{GROUP}]")


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def set_key(text: str, value: str | None) -> str:
    """``text`` with KEY set to ``value`` (or removed when None)."""
    lines = _lines(text)
    found = _key_lines(lines)
    newline = _newline(text)
    if value is None:
        for index, _raw in reversed(found):
            del lines[index]
        return "".join(lines)
    if found:
        for index, _raw in found:
            line = lines[index]
            ending = line[len(line.rstrip("\r\n")):]
            indent = line[:len(line) - len(line.lstrip())]
            lines[index] = f"{indent}{KEY}={value}{ending}"
        return "".join(lines)
    header = None
    for index, line in enumerate(lines):
        match = _GROUP_LINE.match(line)
        if match and match.group(1) == GROUP:
            header = index
    entry = f"{KEY}={value}{newline}"
    if header is not None:
        if not lines[header].endswith(("\n", "\r")):
            lines[header] += newline
        lines.insert(header + 1, entry)
        return "".join(lines)
    out = "".join(lines)
    if out and not out.endswith(("\n", "\r")):
        out += newline
    if out.strip():
        out += newline
    return out + f"[{GROUP}]{newline}" + entry


# --- reading (no writes, ever) -----------------------------------------------

def _read_bytes(p: Path) -> bytes | None:
    """File bytes (following symlinks, as GTK does); None if absent or
    unreadable."""
    try:
        if p.stat().st_size > _MAX_BYTES:
            return None
        return p.read_bytes()
    except (OSError, ValueError):
        return None


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def prefer_dark(which: str) -> bool:
    """Whether GTK reads ``prefer-dark-theme=true`` from that file."""
    data = _read_bytes(path(which))
    return effective(None if data is None else _decode(data))


def needs_change(which: str, dark: bool) -> bool:
    return prefer_dark(which) != bool(dark)


def _read_state(which: str) -> dict:
    try:
        data = json.loads(_state_path(which).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != 1:
        return {}
    clean = {"version": 1, "existed": bool(data.get("existed")),
             "original": "", "written": "",
             "discarded": bool(data.get("discarded"))}
    for field in ("original", "written"):
        if isinstance(data.get(field), str):
            clean[field] = data[field]
    return clean


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _writable_dir(directory: Path) -> bool:
    probe = directory
    while not probe.exists():
        if probe.parent == probe:
            return False
        probe = probe.parent
    return probe.is_dir() and os.access(probe, os.W_OK | os.X_OK)


def _blocker(which: str) -> str | None:
    """Why that file can't be changed right now (None if it can)."""
    p = path(which)
    if p.is_symlink():
        return _("{path} is a symbolic link (managed by another tool?), so "
                 "Consistency leaves it alone").format(path=_display(p))
    if os.path.lexists(p):
        try:
            mode = p.stat().st_mode
        except OSError:
            mode = 0
        if not stat.S_ISREG(mode):
            return _("{path} isn't a normal file").format(path=_display(p))
        if not os.access(p, os.W_OK):
            return _("{path} is read-only").format(path=_display(p))
        data = _read_bytes(p)
        if data is not None and not valid(_decode(data)):
            return _("{path} isn't a valid settings file (GTK ignores it), so "
                     "Consistency leaves it alone").format(path=_display(p))
    if not _writable_dir(p.parent):
        return _("{path} can't be written").format(path=_display(p.parent))
    return None


def writable_problems(dark: bool) -> list[tuple[str, str]]:
    """``(which, reason)`` for files whose value is wrong *and* that can't
    be changed.  A blocked file that already holds the right value is fine."""
    problems = []
    for which in FILES:
        if needs_change(which, dark):
            reason = _blocker(which)
            if reason:
                problems.append((which, reason))
    return problems


def snapshot() -> dict:
    """Everything :func:`restore` needs (read-only)."""
    snap = {}
    for which in FILES:
        p = path(which)
        entry = {"exists": os.path.lexists(p), "symlink": p.is_symlink(),
                 "readable": True, "data": None, "state": None}
        if entry["exists"] and not entry["symlink"]:
            data = _read_bytes(p)
            if data is None:
                entry["readable"] = False
            else:
                entry["data"] = base64.b64encode(data).decode("ascii")
        state = _read_bytes(_state_path(which))
        if state is not None:
            entry["state"] = base64.b64encode(state).decode("ascii")
        snap[which] = entry
    return snap


# --- writing -----------------------------------------------------------------

def _write_atomic(p: Path, data: bytes) -> None:
    """Replace ``p`` with ``data`` (never following a symlink)."""
    if p.is_symlink():
        raise SettingsIniError(_("{path} is a symbolic link").format(path=_display(p)))
    try:
        mode = stat.S_IMODE(p.stat().st_mode)
    except OSError:
        mode = 0o644
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".ini", dir=p.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, p)
        tmp = None
    except OSError as exc:
        if exc.errno != errno.EBUSY:
            raise
        _write_in_place(p, data)   # a mount point can't be renamed over
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _write_in_place(p: Path, data: bytes) -> None:
    fd = os.open(p, os.O_WRONLY | os.O_NOFOLLOW)
    try:
        os.ftruncate(fd, 0)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _remove(p: Path, ours: bool) -> None:
    """Unlink ``p``; on EBUSY truncate it, but only when it is ours."""
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        if exc.errno != errno.EBUSY or not ours:
            raise
        _write_in_place(p, b"")


def _save_state(which: str, state: dict) -> None:
    p = _state_path(which)
    data = json.dumps({"version": 1, "existed": state.get("existed", False),
                       "original": state.get("original", ""),
                       "written": state.get("written", ""),
                       "discarded": state.get("discarded", False)}).encode()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".consistency-settings-", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, p)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _record_original(which: str) -> dict:
    """Record the file's original bytes once; returns the state.  Raises
    OSError/SettingsIniError when that isn't possible."""
    state = _read_state(which)
    if state:
        return state
    p = path(which)
    if p.is_symlink():
        raise SettingsIniError(_blocker(which) or "")
    existed = os.path.lexists(p)
    original = b""
    if existed:
        data = _read_bytes(p)
        if data is None:
            raise SettingsIniError(_("Couldn't read {path}").format(path=_display(p)))
        original = data
    state = {"version": 1, "existed": existed,
             "original": base64.b64encode(original).decode("ascii") if existed else "",
             "written": "", "discarded": False}
    _save_state(which, state)
    return state


def prepare() -> dict[str, str]:
    """Record the originals of existing files before anything changes them.

    Never creates a file that doesn't exist.  Returns ``{which: error}``.
    """
    errors = {}
    for which in FILES:
        p = path(which)
        if not os.path.lexists(p) or p.is_symlink() or _read_state(which):
            continue
        try:
            _record_original(which)
        except (OSError, SettingsIniError) as exc:
            errors[which] = _("Couldn't back up {path}: {error}").format(
                path=_display(p), error=exc)
    return errors


def _desired(text: str | None, dark: bool) -> str | None:
    """New text for the file, or None when nothing needs writing."""
    value = None if text is None else raw_value(text)
    if dark:
        if _glib_bool(value) is True:
            return None
        return set_key(text or "", "1")
    if value is None or _glib_bool(value) is False:
        return None   # absent or already false: GTK's default is false
    return set_key(text, "0")   # true or invalid


def apply(dark: bool) -> dict[str, str]:
    """Make both files say ``dark``.  Never raises for filesystem problems;
    returns ``{which: error}``, and keeps going with the other file."""
    errors = {}
    for which in FILES:
        try:
            _apply_one(which, bool(dark))
        except (OSError, SettingsIniError) as exc:
            reason = _blocker(which)
            errors[which] = reason or _("Couldn't change {path}: {error}").format(
                path=_display(path(which)), error=exc)
    return errors


def _apply_one(which: str, dark: bool) -> None:
    p = path(which)
    present = os.path.lexists(p)
    if present and p.is_symlink():
        if needs_change(which, dark):
            raise SettingsIniError(_blocker(which) or "")
        return
    data = _read_bytes(p) if present else None
    if present and data is None:
        if needs_change(which, dark):
            raise SettingsIniError(_("Couldn't read {path}").format(path=_display(p)))
        return
    text = None if data is None else _decode(data)
    if text is not None and not valid(text):
        # GTK ignores a file GLib can't parse; never write over it.
        if needs_change(which, dark):
            raise SettingsIniError(_blocker(which) or "")
        return
    new = _desired(text, dark)
    if new is None:
        return
    new_bytes = _encode(new)
    if new_bytes == data:
        return
    reason = _blocker(which)
    if reason:
        raise SettingsIniError(reason)
    state = _record_original(which)   # never write without a backup
    if data is not None and not is_ours(which):
        # The user changed it since our last write (or we never wrote it):
        # keep their latest content as the backup before overwriting.
        state.update(existed=True,
                     original=base64.b64encode(data).decode("ascii"))
        _save_state(which, state)
    _write_atomic(p, new_bytes)
    state["written"] = _sha(new_bytes)
    state["discarded"] = False
    try:
        _save_state(which, state)
    except OSError:
        pass   # the write worked; the file just isn't marked ours


def is_ours(which: str) -> bool:
    """Whether the file is exactly what we last wrote."""
    state = _read_state(which)
    p = path(which)
    if not state.get("written") or p.is_symlink():
        return False
    data = _read_bytes(p)
    return data is not None and _sha(data) == state["written"]


def generated(which: str) -> bool:
    """Whether the file holds nothing but our key (best effort)."""
    p = path(which)
    if p.is_symlink():
        return False
    data = _read_bytes(p)
    if data is None:
        return False
    text = _decode(data)
    return valid(text) and _generated_only(text)


def discard_generated(which: str) -> None:
    """Remove a file that holds nothing but our key (never raises).

    Used before GTK 4 theme files are installed or removed, so a file
    Consistency generated is neither backed up as the user's nor left in
    the way of restoring the user's own file.  A file with any other
    content is never removed; :func:`apply` writes the key again after.
    """
    try:
        if not generated(which):
            return
        state = _read_state(which)
        _remove(path(which), ours=True)
        if state:
            state["discarded"] = True
            _save_state(which, state)
    except (OSError, SettingsIniError):
        pass


def restore(snap: dict) -> None:
    """Put back a :func:`snapshot`: exactly when the current file is ours,
    otherwise only the key (the user's other edits stay)."""
    if not isinstance(snap, dict):
        return
    for which in FILES:
        entry = snap.get(which)
        if not isinstance(entry, dict):
            continue
        try:
            _restore_one(which, entry)
        except (OSError, SettingsIniError, ValueError, TypeError):
            pass


def _snapshot_written(entry: dict) -> str:
    """The ``written`` hash in the snapshot's state file ("" if none)."""
    try:
        data = json.loads(base64.b64decode(entry.get("state") or ""))
    except (ValueError, TypeError):
        return ""
    written = data.get("written") if isinstance(data, dict) else ""
    return written if isinstance(written, str) else ""


def _restore_one(which: str, entry: dict) -> None:
    p = path(which)
    if entry.get("symlink") or p.is_symlink() or not entry.get("readable", True):
        return
    old = (base64.b64decode(entry["data"]) if entry.get("data") is not None
           else None)
    existed = bool(entry.get("exists")) and old is not None
    want = old if existed else None          # None: there was no file
    current = _read_bytes(p) if os.path.lexists(p) else None
    if os.path.lexists(p) and current is None:
        return   # unreadable now: leave it
    if current != want:
        if current is None:
            # Gone since: recreate it only if it was a file we generated
            # (only our key) that we discarded or that was ours at snapshot
            # time; a file of the user's that they deleted stays deleted.
            if _generated_only(_decode(want)) and (
                    _read_state(which).get("discarded")
                    or _snapshot_written(entry) == _sha(want)):
                _write_atomic(p, want)
        elif is_ours(which):
            if want is None:
                _remove(p, ours=True)
            else:
                _write_atomic(p, want)
        else:
            # The user changed the file since: put back only our key.
            text = _decode(current)
            new = set_key(text, raw_value(_decode(want)) if want is not None else None)
            if new != text:
                _write_atomic(p, _encode(new))
    state_data = entry.get("state")
    sp = _state_path(which)
    if state_data is None:
        if os.path.lexists(sp) and not sp.is_symlink():
            sp.unlink()
    else:
        wanted = base64.b64decode(state_data)
        if _read_bytes(sp) != wanted:
            _write_atomic(sp, wanted)
