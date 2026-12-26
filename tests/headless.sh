#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run a command (the GUI test, the screenshot renderer) on a private,
# headless display so no windows show up on your desktop:
#
#   tests/headless.sh python3 -I tests/gui_test.py
#
# Uses a headless mutter (Wayland) in its own D-Bus session if mutter is
# installed, otherwise Xvfb.  Your own session's display is never used, and
# GTK gets empty config and data folders, so your own GTK theme and
# ~/.config/gtk-4.0 styles can't change what the test sees.
set -eu
[ $# -gt 0 ] || { echo "usage: $0 command [args…]" >&2; exit 2; }

export CONSISTENCY_HEADLESS=1    # the GUI test refuses to run without it
scratch="$(mktemp -d "${TMPDIR:-/tmp}/consistency-headless.XXXXXX")"
cleanup() { rm -rf "$scratch"; }
trap cleanup EXIT INT TERM
export XDG_CONFIG_HOME="$scratch/config" XDG_DATA_HOME="$scratch/data" \
       XDG_CACHE_HOME="$scratch/cache" XDG_STATE_HOME="$scratch/state"
export GTK_A11Y=none             # no accessibility bus in a private session
export GDK_DEBUG=no-portals ADW_DISABLE_PORTAL=1   # nor desktop portals
export GIO_USE_VFS=local         # nor gvfs
export G_DEBUG=fatal-criticals   # a GTK critical is a bug: fail on it
export NO_AT_BRIDGE=1

if command -v mutter >/dev/null 2>&1; then
    dbus-run-session -- sh -c '
        name="consistency-headless-$$"
        runtime="${XDG_RUNTIME_DIR:-/tmp}"
        mutter --headless --wayland --no-x11 --virtual-monitor 1280x900 \
               --wayland-display "$name" >/dev/null 2>&1 &
        mutter_pid=$!
        trap "kill $mutter_pid 2>/dev/null; wait $mutter_pid 2>/dev/null" EXIT INT TERM
        i=0
        while [ ! -S "$runtime/$name" ]; do
            i=$((i + 1))
            [ $i -lt 100 ] || { echo "headless mutter did not start" >&2; exit 1; }
            sleep 0.1
        done
        unset DISPLAY
        WAYLAND_DISPLAY="$name" GDK_BACKEND=wayland "$@"
    ' sh "$@"
elif command -v xvfb-run >/dev/null 2>&1; then
    unset WAYLAND_DISPLAY
    # Xvfb has no GPU: draw with software (cairo) instead of probing for one
    GDK_BACKEND=x11 GDK_DISABLE=gl,vulkan \
        xvfb-run -a -s "-screen 0 1280x900x24" dbus-run-session -- "$@"
else
    echo "needs mutter or xvfb-run for a headless display" >&2
    exit 1
fi
