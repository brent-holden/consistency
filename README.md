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
| GTK 3 | Sets `org.gnome.desktop.interface gtk-theme`, and keeps `gtk-application-prefer-dark-theme` in `~/.config/gtk-3.0/settings.ini` in step with Dark Style, because that key (not `color-scheme`) picks a theme's dark variant for GTK 3 |
| Electron (Slack, VS Code, Capacities…) | Nothing extra: they draw their title bar with GTK 3, so they follow it |
| GTK 4 / libadwaita | Copies the theme's GTK 4 styles to `~/.config/gtk-4.0`, the only place they read. Themes that pack them in a `gtk.gresource` (WhiteSur, for one) are unpacked first, because GTK 4 can't load that from there and silently falls back. Anything of yours already there is backed up. With Dark Style on, the theme's `gtk-dark.css` is installed as `gtk.css`, because GTK 4 only ever loads that one file from there. Known-broken app styles in third-party themes get a small, marked compatibility fix appended (see below) |
| Flatpak | Adds `xdg-data/themes:ro` and `xdg-config/gtk-4.0:ro` to Flatpak's global user override. Themes in `/usr/share/themes` or `~/.themes`, which Flatpak apps can't see, are copied to `~/.local/share/themes`. `~/.config/gtk-3.0` is not shared, so Flatpak GTK 3 and Electron apps can't follow Dark Style for themes that ship separate light and dark files (Orchis with Dark Style, say); they stay light. Named variants (Orchis-Dark, Orchis-Light) match everywhere, Flatpak included, and the status suggests one when it is installed |
| GNOME Shell | Sets the User Themes extension's theme when the style has a Shell part. Shell is an independent choice: changing style never resets it, and Fix All leaves it alone |
| Icons, cursor | Sets `icon-theme` and `cursor-theme`; legacy themes in `~/.icons` are copied where Flatpak apps can see them |
| Light or dark | Reads `theme_bg_color`/`theme_base_color` from the theme's CSS (including `gtk-dark.css` replacement and `prefers-color-scheme` media), falls back to `…-Dark`/`…-Light` names, and sets `color-scheme`. Dark Style also updates `settings.ini` and the installed GTK 4 variant, and the status compares what GTK 3 and GTK 4 apps actually show with the desktop. Changing Dark Style outside Consistency (GNOME Quick Settings, an auto-switch extension) changes only `color-scheme` and can leave apps half light, half dark: an open window flags it right away, and **Fix All** or `consistency fix` repairs it |
| Qt | Read-only guidance: reports `QT_QPA_PLATFORMTHEME`, qt5ct/qt6ct, or says what to install. In the Flatpak it only reports what the host makes visible |
| Snap | Read-only guidance: Snap apps use theme snaps, which Consistency does not manage. In the Flatpak it says when it cannot inspect the host |

Every change can be undone from the notification or with **Undo Last Change**
(Ctrl+Z). If something stops matching (say you changed the theme in Tweaks),
the Applies To list shows a warning and **Fix All** puts it right. Restart open
apps to see a new theme: GTK reads `~/.config/gtk-4.0/gtk.css` and
`settings.ini` only when an app starts.

## settings.ini

Consistency changes only `gtk-application-prefer-dark-theme` in
`~/.config/gtk-3.0/settings.ini` and `~/.config/gtk-4.0/settings.ini`, and
keeps everything else in them byte for byte. Before it changes a file you
edited, the file's current content is recorded in `.consistency-settings.json`
next to it (the record can also be a theme's own settings.ini that Consistency
changed), and undo puts back only the key, so your later edits stay. A
settings.ini of yours is never deleted unless it holds nothing but that one
key (a missing file reads the same as "light"), and undo doesn't recreate one
you deleted. Edits you make inside a `settings.ini` that a theme installed are
replaced when you switch themes, as before. No file is created just to say "light" (GTK's default).
When a theme ships its own `gtk-4.0/settings.ini`, yours is kept in the GTK 4
backup and comes back as soon as a theme without one (or the default) is
applied. A settings.ini that is a symbolic link (Home Manager, a dotfiles
repo), read-only, or that GTK can't parse is never changed; it is reported
only while GTK 3 apps actually show the wrong variant because of it.
libadwaita ignores the GTK 4 file, so a blocked change there is only a note.

## GTK 4 compatibility fixes

Some third-party themes style specific apps for older versions of them.
Orchis, for example, gives the Files sidebar rows a negative margin and makes
up for it with a label Files 51 no longer has, so the rows overlap and get
clipped. When a theme's GTK 4 styles (including files they import) contain a
known-broken pattern, Consistency appends a small fix to the `gtk.css` it
installs, between `/* consistency-compat:begin v1 … */` and
`/* consistency-compat:end v1 … */` comments. The fix is replaced, never
duplicated, on every apply, and removed with the theme. Older, hand-applied
blocks with the same markers are taken over. If you edit the block,
Consistency keeps your edit. If it has to replace a `gtk.css` you changed,
it saves a copy in `~/.local/state/consistency/backups/` first (the newest five
are kept). Themes with uncompiled SCSS in their styles (a broken theme build)
are noted in the status. Restart Files (or any affected app) afterwards.

## Live updates

Consistency watches the theme folders, the GTK 3 and GTK 4 config, dconf and Flatpak's
overrides, so changes made in Tweaks or another tool show up without clicking
Refresh. Changes are debounced, and a 60-second re-check catches anything the
filesystem monitors missed (including creation of `~/.themes` or `~/.icons`).
The usual reload when the window regains focus is still there as a fallback.

## Flatpak sharing and copy maintenance

Applying a theme or **Fix All** turns Flatpak sharing on when Flatpak is in use,
so the **Flatpak Apps** switch is a manual override, not a persistent opt-out.
Turning it off leaves the copies in place; they are inert while sharing is off.

Copies made for Flatpak are recorded in `~/.local/state/consistency/copies.json`.
They are never replaced or deleted by apply, Fix All, or undo. Two explicit,
non-undoable maintenance actions manage them:

- **Clean Up** removes unused copies whose content still matches what
  Consistency recorded.
- **Repair** refreshes stale copies from their original source and leaves
  modified or blocked copies alone.

Undo restores settings, `settings.ini`, GTK 4 styles, and Flatpak sharing, but leaves copies
alone. Status checks use a metadata fingerprint for speed; maintenance always
verifies content hashes before deleting or replacing anything. Icon status
covers `index.theme` and `cursors`, so image-only icon edits are not detected
as stale; maintenance still preserves those edits.

## Command line

The same engine is available without the GUI:

```sh
consistency status [--json]   # read-only; exit 0 when clean, 1 with problems
consistency apply <theme>     # apply a GTK theme
consistency fix               # fix what can be fixed; exit 1 if problems remain
consistency dark on|off       # set the light/dark preference
consistency --help
consistency --version
```

Inside the Flatpak, run `flatpak run io.github.brent_holden.Consistency status`
(and so on). All writes go through the same engine as the window; `status`
never writes.

For a user-managed "fix on login" setup, add your desktop's autostart entry
for:

```sh
flatpak run io.github.brent_holden.Consistency fix
```

No autostart UI is installed by Consistency itself.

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
`~/.local/share/icons`, `~/.config/gtk-4.0`, `~/.config/gtk-3.0` (for the one
`settings.ini` key; it isn't shared with other Flatpak apps) and Flatpak's
override folder,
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
cd tests && python3 -W error \
  -W "ignore::DeprecationWarning:gi.overrides" \
  -W "ignore::DeprecationWarning:gi.events" \
  -m coverage run --branch --source=../src \
  -m unittest discover -s . -p 'test_*.py' -v && \
  python3 -m coverage report -m                 # engine tests with coverage
tests/headless.sh python3 -I tests/gui_test.py  # the window only
```

`tests/ci.sh` runs exactly what GitHub's CI runs, in the same container
images (with podman or docker): pyflakes, desktop entry and AppStream
validation, the engine tests under coverage, the GUI tests, and a Flatpak
build against GNOME 51. Run it before pushing. In CI, Python warnings and GTK
criticals fail the run.

Every test runs in a throwaway home folder with in-memory settings, a fake
Shell and a fake Flatpak, so none of them change your desktop. The dconf
integration test uses a private D-Bus session and dconf profile; it is skipped
when `dbus-run-session`, `gsettings`, `dconf-service`, the GNOME interface
schema, or the dconf GIO module is unavailable. The GUI test runs on a private
headless display (mutter, or Xvfb) with empty GTK config folders, so your own
theme can't affect it, and refuses to run any other way.
`tests/headless.sh python3 -I tests/render_screenshot.py dark` redraws
`docs/screenshot.png`.

## Internationalization

User-visible strings are marked with gettext in `src/consistency/i18n.py` and
`po/POTFILES.in`. No catalogs are shipped yet. To start a translation:

```sh
xgettext --files-from=po/POTFILES.in --output=po/consistency.pot
```

Then create `po/<lang>.po` from the template and add the language to
`po/LINGUAS`. The Flatpak does not install locale catalogs yet.

## Flathub

Consistency is **not published on Flathub**. The local manifest
(`flatpak/io.github.brent_holden.Consistency.yml`) uses `type: dir` sources
(`../src`, `../data`, and `consistency.sh`) and cannot be submitted as-is.

For a Flathub submission, the manifest must live at the repository root and
the local sources must be replaced with the git checkout:

```yaml
# In the Flathub manifest, replace the three local dir/file sources with:
sources:
  - type: git
    url: https://github.com/brent-holden/consistency.git
    tag: v0.2.1        # once released; or commit: <full sha>
```

Because the Flathub manifest lives at the repository root, its build commands
must reference `src/`, `data/`, and `flatpak/consistency.sh` from the
checkout. The dconf archive module stays. Submission would mean forking
`flathub/flathub`, adding the rewritten manifest, verifying ownership of
`io.github.brent_holden.Consistency`, opening a PR, and justifying the
documented permissions. None of that has been done.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).