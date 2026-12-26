# Consistency

[![CI](https://github.com/brent-holden/consistency/actions/workflows/ci.yml/badge.svg)](https://github.com/brent-holden/consistency/actions/workflows/ci.yml)

Pick one theme. Every app uses it.

![Consistency](docs/screenshot.png)

GNOME Tweaks sets the GTK theme, and then half your apps ignore it. GTK 4 and
libadwaita apps never read it, Flatpak apps can't see it, and Slack shows
macOS traffic lights while Files shows round grey buttons. Consistency sets
the theme in every place apps look for it and shows you what matches.

| Apps | What Consistency does |
| --- | --- |
| GTK 3 | Sets `org.gnome.desktop.interface gtk-theme` |
| Electron (Slack, VS Code, Capacities…) | Nothing extra: they draw their title bar with GTK 3, so they follow it |
| GTK 4 / libadwaita | Copies the theme's GTK 4 styles to `~/.config/gtk-4.0`, the only place they read. Themes that pack them in a `gtk.gresource` (WhiteSur, for one) are unpacked first, because GTK 4 can't load that from there and silently falls back. Anything of yours already there is backed up |
| Flatpak | Adds `xdg-data/themes:ro` and `xdg-config/gtk-4.0:ro` to Flatpak's global user override. Themes in `/usr/share/themes` or `~/.themes`, which Flatpak apps can't see, are copied to `~/.local/share/themes` |
| GNOME Shell | Sets the User Themes extension's theme, if the style has a Shell part (offers to turn the extension on) |
| Icons, cursor | Sets `icon-theme` and `cursor-theme` |
| Light or dark | Sets `color-scheme` to match a `…-Dark` or `…-Light` theme |
| Qt | Not covered |

Every change can be undone from the notification. If something stops
matching (say you changed the theme in Tweaks), the Applies To list shows a
warning and **Fix All** puts it right. Restart open apps to see a new theme.

## Install

Needs Flatpak, the GNOME 51 runtime and flatpak-builder:

```sh
flatpak install --user flathub org.flatpak.Builder org.gnome.Sdk//51
flatpak/build.sh                 # build and install
flatpak run io.github.brent_holden.Consistency
```

`flatpak/build.sh --bundle` also writes `consistency.flatpak`, a single file
you can install elsewhere.

Or run it from the source tree (needs PyGObject, GTK 4 and libadwaita 1.6 or later):

```sh
PYTHONPATH=src python3 -m consistency
```

### Flatpak permissions

The Flatpak needs write access to `~/.local/share/themes`,
`~/.local/share/icons`, `~/.config/gtk-4.0` and Flatpak's override folder,
read access to `~/.themes`, `~/.icons` and the host's `/usr/share`, the host's
dconf (for the theme settings) and GNOME Shell's extension service. Each one
is explained in `flatpak/io.github.brent_holden.Consistency.yml`.

Write access to Flatpak's overrides is broad: anything that can write there
can grant Flatpak apps any permission. Consistency only ever adds or removes
its two read-only entries in the global override and its own entry.

The global override also applies to Consistency itself and would make its
theme folders read-only, so it keeps its own per-app override with write
access. If the global entries were added some other way (by hand with
`flatpak override`, or by another app), Consistency adds its own entry at
startup and asks you to restart it once.

## Tests

```sh
tests/ci.sh                                    # everything CI runs, in its containers
cd tests && python3 -m unittest discover -s . -p 'test_*.py'   # engine only
tests/headless.sh python3 -I tests/gui_test.py                  # the window only
```

`tests/ci.sh` runs exactly what GitHub's CI runs, in the same container
images (with podman or docker): pyflakes, desktop entry and AppStream
validation, the engine and GUI tests, and a Flatpak build against GNOME 51.
Run it before pushing. In CI, Python warnings and GTK criticals fail the run.

Every test runs in a throwaway home folder with in-memory settings, a fake
Shell and a fake Flatpak, so none of them change your desktop. The GUI test
runs on a private headless display (mutter, or Xvfb) with empty GTK config
folders, so your own theme can't affect it, and refuses to run any other
way. `tests/headless.sh python3 -I tests/render_screenshot.py dark` redraws
`docs/screenshot.png`.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
