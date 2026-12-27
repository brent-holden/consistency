#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run the same jobs as .github/workflows/ci.yml, in the same container
# images, with podman or docker.  Run this before every push:
#
#   tests/ci.sh            both jobs
#   tests/ci.sh test       lint and tests only
#   tests/ci.sh flatpak    Flatpak build only
#
# Keep it in step with ci.yml when either changes.
set -eu
repo="$(cd "$(dirname "$0")/.." && pwd)"
engine="$(command -v podman || command -v docker)" || { echo "needs podman or docker" >&2; exit 1; }
jobs="${*:-test flatpak}"

for job in $jobs; do
    case "$job" in
    test)
        echo "=== Job: Lint and test (Ubuntu 26.04)"
        "$engine" run --rm -v "$repo":/src:ro,Z docker.io/library/ubuntu:26.04 sh -euc '
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  python3 python3-gi python3-pyflakes python3-coverage \
  gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-graphene-1.0 gir1.2-gdkpixbuf-2.0 \
  libglib2.0-bin libglib2.0-dev-bin dbus dbus-x11 \
  dconf-gsettings-backend dconf-service gsettings-desktop-schemas \
  xvfb xauth desktop-file-utils appstream ca-certificates git >/dev/null
mkdir /w && cd /src && git ls-files -z | xargs -0 cp --parents -t /w && cd /w
echo "== Lint"
python3 -m pyflakes src tests
echo "== Desktop entry and AppStream metadata"
sed "s|@EXEC@|consistency|" data/io.github.brent_holden.Consistency.desktop > /tmp/io.github.brent_holden.Consistency.desktop
desktop-file-validate /tmp/io.github.brent_holden.Consistency.desktop
appstreamcli validate --no-net data/io.github.brent_holden.Consistency.metainfo.xml
echo "== Engine tests"
(cd tests && python3 -W error \
  -W "ignore::DeprecationWarning:gi.overrides" \
  -W "ignore::DeprecationWarning:gi.events" \
  -m coverage run --branch --source=../src \
  -m unittest discover -s . -p "test_*.py" -v &&
  python3 -m coverage report -m)
echo "== GUI test"
tests/headless.sh python3 -I -W error -W "ignore::DeprecationWarning:gi.overrides" -W "ignore::DeprecationWarning:gi.events" tests/gui_test.py
'
        ;;
    flatpak)
        echo "=== Job: Build the Flatpak (GNOME 51)"
        "$engine" run --rm --privileged -v "$repo":/src:ro,Z \
            ghcr.io/flathub-infra/flatpak-github-actions:gnome-51 sh -euc '
mkdir /w && cd /src && git ls-files -z | xargs -0 cp --parents -t /w && cd /w
echo "== Build"
flatpak-builder --user --disable-rofiles-fuse --force-clean --repo=repo \
  build flatpak/io.github.brent_holden.Consistency.yml >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
tail -n 3 /tmp/build.log
echo "== Check the build"
flatpak build build python3 -I -W error -W "ignore::DeprecationWarning:gi.overrides" -W "ignore::DeprecationWarning:gi.events" -c \
  "import sys; sys.path.insert(0, \"/app/share/consistency\"); import consistency.app, consistency.engine; print(\"imports ok\")"
test -f build/files/lib/gio/modules/libdconfsettings.so
test -f build/files/share/glib-2.0/schemas/gschemas.compiled
test -f build/files/share/metainfo/io.github.brent_holden.Consistency.metainfo.xml
'
        ;;
    *) echo "unknown job: $job (test or flatpak)" >&2; exit 2 ;;
    esac
done
echo "=== CI passed"
