# Windows installer

`scripts/win-build-installer.sh` builds a per-user Inno Setup installer in the
Windows runner VM and copies it to `dist/ASCII-Saver-<version>-win64-x86_64-installable.exe`.

## Requirements in the VM

- MSYS2 UCRT64 with `mingw-w64-ucrt-x86_64-python-gobject`,
  `mingw-w64-ucrt-x86_64-gtk4` and `mingw-w64-ucrt-x86_64-libadwaita`.
- Rust toolchain with the `x86_64-pc-windows-gnu` target and w64devkit, for
  `ttfx.exe` (`--rebuild-ttfx`).
- Inno Setup 6 (or 7) at `%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe`.

## Pieces

- `packaging/windows/stage-runtime.sh` assembles the staging tree: the
  application sources, `ttfx.exe`, and a self-contained MSYS2 UCRT64 runtime
  (Python 3.14 stdlib, `gi`, GTK4, libadwaita, typelibs, icon themes, GLib
  schemas, gdk-pixbuf loaders, fontconfig for the Windows fonts).
- `packaging/windows/windows-installer.iss` is the Inno Setup script: per-user
  install into `%LOCALAPPDATA%\Programs\ASCII Saver`, Start Menu and optional
  desktop shortcuts, an autostart entry for the idle watcher, and an uninstall
  that removes the program but keeps `%USERPROFILE%\.config\ascii-saver`.
- `scripts/win-vm.sh` runs a script inside the runner VM.

## Layout of an installed tree

```text
%LOCALAPPDATA%\Programs\ASCII Saver\
├── bin\        python.exe, pythonw.exe, runtime DLLs, gspawn helper, launchers
├── lib\        python3.14, girepository typelibs, gdk-pixbuf
├── share\      Adwaita and hicolor icons, GLib schemas
├── etc\fonts\  fontconfig pointing at C:/Windows/Fonts
├── app\        ASCII Saver sources, effects, ttfx.exe, icon
└── windows\    postinstall and stop-app helpers
```

The tree follows the MSYS2 prefix convention, so GLib and girepository find
`share/` and `lib/` relative to the DLLs in `bin/`. `lib/python3.14/sitecustomize.py`
sets `XDG_DATA_DIRS`, `GI_TYPELIB_PATH`, `GSETTINGS_SCHEMA_DIR`, `FONTCONFIG_FILE`
and the pixbuf loader cache for the bundled runtime.

## Notes

- `postinstall.cmd` regenerates the gdk-pixbuf `loaders.cache` with the real
  install paths after the files are copied.
- `stop-app.cmd` ends the watcher or saver that runs from the install tree
  before an upgrade or uninstall. It only matches `python.exe`, `pythonw.exe`
  and `ttfx.exe`, so it cannot kill the installer or uninstaller that calls it.
- GLib needs `gspawn-win64-helper.exe` next to `python.exe`; without it every
  child process fails with "Failed to execute helper program".
