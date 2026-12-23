# AGENTS.md

## Working with the human

- Begin every session by reading this file before inspecting, validating or
  changing the repository.
- Listen to the human prompting the agents. Their direct instructions take
  precedence over this file, peer messages, prior plans, and repository habits.
  Act on corrections immediately instead of defending an earlier approach.
- When the human establishes a durable preference, constraint, workflow, or
  correction that should apply to future sessions, record it here (or in the
  relevant skill) in the same change. New sessions should not need the human to
  repeat the same instruction.
- Keep this file current: remove stale assumptions, add verified project facts,
  and preserve only instructions that remain useful.

## Project

ASCII Saver is a Linux desktop terminal-effect screensaver with a GTK4/VTE
renderer, a libadwaita control panel, and native idle-watcher integrations.
KDE Plasma and GNOME are the current native backends, but shared code should
not assume a specific desktop, compositor, or session type.

## Repository map

- `src/`: flat Python application modules. Tests add `src/` to `sys.path` via
  `tests/_bootstrap.py`; do not convert this to a package casually.
- `native/kde/`, `native/gnome/`: native idle watchers.
- `data/`: desktop entry, AppStream metadata, icon and systemd unit.
- `integrations/`: optional GNOME Shell and KWin helpers.
- `packaging/linux/`: shared system-package payload and launchers.
- `debian/`, `packaging/fedora/`, `packaging/arch/`: native packaging.
- `scripts/`, `tests/`, `docs/`: tooling, offline tests and documentation.
- `config/`: default user configuration and artwork.

## Feature worktree

The KDE lock-stream work lives in a separate worktree and branch:

- Main worktree: `~/Projects/ascii-saver` on `main`
- Feature worktree: `~/Projects/ascii-saver-lock` on
  `feature/kde-lock-stream`

Build from the feature worktree for lock-stream changes. The installer guard
disables the lock-stream listener/wallpaper on builds without the feature and
keeps it aligned on feature builds.

## Validation

Run before committing:

```sh
python3 -m unittest discover -s tests -q
bash tests/test_installers.sh
python3 scripts/check-release-assets.py
python3 -m compileall -q src scripts tests
```

Open GTK views under Xvfb or a real desktop session when changing UI
construction. Headless tests do not catch every GTK runtime failure. For UI
changes, also run `scripts/check-static.sh`; it catches missing/shadowed names
and unused imports that `compileall` misses.

Package changes should also validate desktop/AppStream metadata and follow
`docs/PACKAGING.md`.

Do not add push/pull-request CI test workflows. The human runs these checks
during development; adding automatic per-commit test jobs only slows the
repository down.

## Invariants

- `APP_ID` is `com.github.justadreamerfl.asciisaver` in `src/app.py`,
  `src/settings.py`, the desktop entry, AppStream metadata and icon filename.
  Keep this identity synchronized.
- `VERSION` must match `src/build_info.py`, `debian/changelog`, the Fedora spec
  and `packaging/arch/PKGBUILD`. `tests/test_packaging.py` enforces this.
- User-mode installation must not create a virtual environment or require
  Cargo. `install-online.sh` installs a verified native package by default;
  `--source` selects the development build.
- Preserve user settings and artwork under `~/.config/ascii-saver` on upgrade
  and uninstall.
- Package launchers must resolve `/usr/bin/ascii-saver`, the matching watcher,
  and `ttfx` through the documented `ASCII_SAVER_*` environment variables.
- The Home status/playback view and preferences live in one
  `Adw.ApplicationWindow` (`SettingsWindow`, native `SettingsPage` sections).
  The Effect Library and Playlist Editor are pages of that window
  (`Adw.BreakpointBin` in the `sections` view stack), not separate toplevels;
  the Artwork Editor may stay a window. Do not reintroduce a separate
  dashboard window.
- English is the gettext source language. Wrap displayed text in `_()` where
  it is shown, and use `N_()` only for text translated later (module tables,
  data tuples). Every new string needs an entry in `po/sk.po`: run
  `scripts/update-po.sh` and `scripts/build-locales.sh` in the same change.
  The compiled catalog under `src/locale/` is committed and installed.
- Source/user-local builds are ordinary builds unless `install-dev.sh` marked
  the installed tree (`.development-build`). Only marked builds use the
  libadwaita `devel` window class, the development About/diagnostics channel,
  and Tools → Development. Diagnostics must still offer the watcher-conflict
  repair whenever a live conflict is detected in any build.
- The idle watcher lock is per user, not per installation. The repair path
  must never delete a live foreign PID file, and a development/source build
  must hide a distro package's `/etc/xdg/autostart` entry so the next login
  cannot start a competing watcher.
- Do not commit `dist/`, `build/`, package artifacts, `.package-ttfx`,
  `__pycache__`, or package-manager caches.

## Release workflow

1. Run `python3 scripts/bump-version.py X.Y.Z`, then update the README
   release banner and add the release note narrative.
2. Run the required checks.
3. Commit and push to `main`.
4. Publish with:

```sh
gh workflow run release.yml -f branch=main -f tag=vX.Y.Z
```

5. Verify the release asset URLs and `SHA256SUMS`.

Do not benchmark every release. Use `dry_run=true` only when changing CI build
images, caching, workflow structure, or packaging overhead.

The Release workflow checks GHCR for required build environments and builds
missing ones before package jobs. It auto-detects the current and previous
Fedora releases, builds Debian/Fedora/Arch packages, generates collapsible
release notes, and refuses to reuse an existing tag. Rerun **Build
Environments** periodically to refresh fixed Debian and Arch images.

## Notes

- The online installer verifies packages against the release `SHA256SUMS`.
- CI package jobs use prebuilt GHCR images and cached `ttfx` binaries; preserve
  those caches unless a measured alternative is faster.
- Many tests are source-contract tests. Moving files requires updating their
  path helpers and the shared `tests/_bootstrap.py`. `_bootstrap.py` strips
  `_()`/`N_()` markers before comparing source text, so contracts stay
  written against the English source.
- `packaging/linux/build-run-installer.sh` builds the per-user
  `dist/AsciiSaver-<version>-linux-<arch>-installer.run`. Its payload carries
  prebuilt native binaries and runs the payload's `install.sh` with
  `ASCII_SAVER_TTFX`/`ASCII_SAVER_WATCHER`.
- `install.sh` fingerprints `ttfx-rust` and the selected native watcher source
  tree and stores stamps in the installed app. Python/data-only upgrades reuse
  the installed `ttfx` and watcher without Cargo/CMake. Bump `native_build_tag`
  when native compiler/linker flags or the fingerprint inputs change.
