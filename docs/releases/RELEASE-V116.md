# ASCII Saver V116 (0.116.0) | tooling and polish

**Date:** 2026-11-24. Prepared locally; not yet published.

## User-facing changes

- Merge **Automatic activation** and **Idle watcher** into one Preferences
  switch that starts or stops the watcher and persists the activation
  preference.
- Add `ascii-saver watcher status|on|off` (also `ascii-saverctl watcher ...`)
  to inspect, start, stop and persist the idle watcher independently of the
  automatic-activation preference.
- Add optional Photo to ASCII **Softening blur** and **Fine sharpening**
  controls. Both are neutral by default and persist in photo projects and
  presets; older recipes remain readable.
- Add accessible labels to icon-only controls across Preferences, libraries,
  playlist editing, diagnostics and background reset actions.
- Refresh Debian desktop-entry and icon caches when the package is installed or
  removed.

## Tooling and reliability

- Fix the Photo to ASCII window's missing `Gdk` import.
- Terminate verified stale development Preferences processes that still own
  the shared GApplication ID, with an isolated fallback if they do not exit.
- Clean shadowed and unused imports/locals found by Pyflakes.
- Make the development installer copy every source module and test that no
  module is omitted.
- Separate development installs from normal source installs: `install-dev.sh`
  marks the installed tree, while `install.sh` stays a non-development build.
  Only marked builds use the libadwaita devel header and Tools → Development.
- Detect and repair idle-watcher conflicts left by mixed distribution/source
  installs, including suppressing a competing packaged login autostart.
- Add `scripts/check-static.sh` for local `F821`/`F811`/`F401`/`F841` checks.
- Add `scripts/bump-version.py` to update VERSION, build metadata, Debian
  changelog, RPM spec, Arch PKGBUILD and AppStream together.
- Add `scripts/smoke-packages.sh` for install/upgrade/uninstall checks in
  Debian, Fedora and Arch containers.
- Add documentation link validation and make release-asset checks robust when
  Python assertions are disabled with `-O`.
- Generated release notes now include the online installer command.
- Refresh CI dependency images weekly and auto-detect current/previous Fedora;
  Release still builds missing images immediately before packaging.

## Validation

- Offline tests, installer integration tests, static analysis, metadata
  validation, Xvfb smoke construction and container package install/upgrade
  checks pass locally.
- Real GNOME/KDE visual and hardware verification remains tracked separately in
  TASKS.md.
