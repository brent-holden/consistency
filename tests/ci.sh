#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run the same steps as .github/workflows/ci.yml, in the same Ubuntu 26.04
# image, with podman or docker.  Run this before every push:
#
#   tests/ci.sh
#
# Keep it in step with ci.yml when either changes.
set -eu
repo="$(cd "$(dirname "$0")/.." && pwd)"
engine="$(command -v podman || command -v docker)" || { echo "needs podman or docker" >&2; exit 1; }

exec "$engine" run --rm -v "$repo":/src:ro,Z docker.io/library/ubuntu:26.04 sh -euc '
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-gi python3-pyflakes \
  gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-graphene-1.0 gir1.2-gdkpixbuf-2.0 \
  libglib2.0-bin libglib2.0-dev-bin dbus dbus-x11 \
  xvfb xauth desktop-file-utils appstream ca-certificates git >/dev/null
cp -r /src /w && cd /w
echo "== Lint"
python3 -m pyflakes src tests
echo "== Desktop entry and AppStream metadata"
sed "s|@EXEC@|consistency|" data/io.github.brent_holden.Consistency.desktop > /tmp/io.github.brent_holden.Consistency.desktop
desktop-file-validate /tmp/io.github.brent_holden.Consistency.desktop
appstreamcli validate --no-net data/io.github.brent_holden.Consistency.metainfo.xml
echo "== Engine tests"
(cd tests && python3 -W ignore::DeprecationWarning -m unittest discover -s . -p "test_*.py")
echo "== GUI test"
tests/headless.sh python3 -I -W ignore::DeprecationWarning tests/test_gui.py
echo "== CI passed"
'
