# Consistency

[![CI](https://github.com/brent-holden/consistency/actions/workflows/ci.yml/badge.svg)](https://github.com/brent-holden/consistency/actions/workflows/ci.yml)

**Pick one theme. Every app uses it.**

GNOME Tweaks sets your GTK theme, and then half your apps ignore it. GTK 4 and
libadwaita apps never read it, Flatpak apps can't see it, and Slack shows
macOS traffic lights while Files shows round grey buttons. Consistency puts the theme everywhere
apps look for it, shows what doesn't match, and fixes it in one click.

| Before: two kinds of app don't match | After **Fix All**: everything matches |
| :---: | :---: |
| ![Consistency showing GTK 4 and Flatpak apps not matching, with a Fix All button](docs/before.png) | ![Consistency showing every kind of app matching the theme](docs/screenshot.png) |

**[Website and one-click install →](https://brent-holden.github.io/consistency/)**

## Install

```sh
flatpak install --user https://brent-holden.github.io/consistency/consistency.flatpakref
```

This installs from Consistency's own signed Flatpak repository, so updates
arrive with `flatpak update` and in GNOME Software. Each
[release](https://github.com/brent-holden/consistency/releases/latest) also
has a single `.flatpak` file.

## What it covers

| Apps | How Consistency gets the theme to them |
| --- | --- |
| GTK 3 | GNOME's `gtk-theme` setting, plus the dark-variant key in `~/.config/gtk-3.0/settings.ini` |
| Electron (Slack, VS Code…) | They draw their title bar with GTK 3, so they follow it |
| GTK 4 / libadwaita | Installs the theme's GTK 4 styles in `~/.config/gtk-4.0`, the only place they read them from (with a backup of yours) |
| Flatpak | Lets Flatpak apps read your themes, and copies themes they can't see to where they can |
| GNOME Shell | Sets the User Themes extension's theme (optional, and kept separate) |
| Icons, cursor | Sets both, and makes old `~/.icons` themes visible to Flatpak apps |
| Light / dark | Works out whether a theme is light or dark from its CSS, and keeps GTK 3, GTK 4 and the desktop agreeing |
| Qt, Snap | Tells you what to install or set; it doesn't change anything |

- **Undo anything.** Every change can be undone from the notification or
  with <kbd>Ctrl</kbd>+<kbd>Z</kbd>.
- **Live status.** Change the theme in Tweaks or flip Dark Style in Quick
  Settings, and the window flags what stopped matching right away.
- **Fixes for broken themes.** Some themes style older versions of apps
  (Orchis squashes the Files sidebar, for one). Consistency adds a small,
  marked fix.
- **Careful with your files.** In `settings.ini` it changes one key and
  keeps everything else byte for byte. Symlinked or read-only files are
  reported, never overwritten.

Restart open apps to see a new theme: GTK reads these files only when an app starts.

## Command line

```sh
consistency status [--json]   # read-only; exit 0 when everything matches
consistency apply <theme>     # apply a GTK theme everywhere
consistency fix               # fix what doesn't match
consistency dark on|off       # switch light/dark everywhere
```

With the Flatpak, use `flatpak run io.github.brent_holden.Consistency status`
and so on. To repair the theme at every login, add an autostart entry for
`flatpak run io.github.brent_holden.Consistency fix`.

## Build from source

```sh
flatpak install --user flathub org.flatpak.Builder org.gnome.Sdk//51   # once
flatpak/build.sh                 # build and install the Flatpak
PYTHONPATH=src python3 -m consistency   # or run straight from the tree
flatpak/publish-repo.sh          # maintainers: publish the Flatpak repository and site/
```

Running from the tree needs PyGObject, GTK 4 and libadwaita 1.6 or later.
`tests/ci.sh` runs everything CI does.

## More

[How Consistency works](docs/how-it-works.md) covers the details: exactly
what each app reads, how `settings.ini` and your GTK 4 styles are backed up,
the theme fixes, Flatpak sharing and copies, every Flatpak permission and
why it's needed, tests, translations and Flathub.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
