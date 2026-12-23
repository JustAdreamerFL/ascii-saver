# ASCII Saver V119 (0.119.0) | Windows support and lock-screen inhibitor

**Date:** 2026-12-23.

## User-facing changes

- ASCII Saver runs on Windows. The renderer paints the `ttfx` stream on a
  built-in GTK4 ANSI surface because VTE is Unix-only, the idle watcher polls
  the Windows idle clock instead of systemd or D-Bus, and launchers, a Start
  Menu shortcut and an autostart entry are installed per user.
- A self-contained Windows installer
  (`ASCII-Saver-0.119.0-win64-x86_64-installable.exe`) bundles the GTK4,
  libadwaita and Python runtime, so the target machine needs no MSYS2. It
  installs into `%LOCALAPPDATA%\Programs\ASCII Saver`, and the uninstaller
  keeps settings and artwork in `%USERPROFILE%\.config\ascii-saver`.
- New preference **Inhibit screen lock while running**. While the saver is
  showing, the session does not hand over to the lock screen. On Linux it
  takes the desktop ScreenSaver inhibitor, GNOME's idle inhibitor and a
  logind idle inhibitor, whichever exist; on Windows it holds
  `ES_DISPLAY_REQUIRED`. It is off by default, and a manual lock still ends
  the screensaver.
- The Release workflow now builds the Windows installer together with the
  Debian, Fedora and Arch packages, and `SHA256SUMS` covers it.

## Validation

- Linux: full offline test suite, static analysis, `compileall`, the ANSI
  terminal widget tests under Xvfb, and the Rust renderer tests pass.
- Windows (Windows Server 2025 VM, MSYS2 UCRT64, GTK 4.24, libadwaita 1.10,
  PyGObject 3.58): the installed saver runs fullscreen and plays effects, the
  settings window opens, the watcher starts the saver after the idle delay,
  and install and uninstall round trips were checked with the real installer,
  including that user configuration survives the uninstall.
- The lock inhibitor was exercised against a live KDE session on Linux
  (inhibitor cookie acquired and released). The Windows side holds
  `ES_DISPLAY_REQUIRED`; the actual lock-screen hand-off was not reproduced
  in the VM because no lock timeout was configured.
- The installer is unsigned. Windows SmartScreen may warn on first start.
