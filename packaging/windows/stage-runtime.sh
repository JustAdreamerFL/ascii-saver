#!/usr/bin/env bash
# Assemble a self-contained Windows staging tree for the ASCII Saver installer.
#
# Runs inside MSYS2 UCRT64 (in the Windows runner VM or any MSYS2 install with
# GTK4/libadwaita/PyGObject). Layout uses the MSYS2 prefix convention so the
# bundled runtime finds its own files relative to python.exe:
#
#   <stage>/bin/        python.exe, pythonw.exe, every runtime DLL
#   <stage>/lib/        python3.14 stdlib, girepository typelibs, gdk-pixbuf
#   <stage>/share/      icon themes, GLib schemas
#   <stage>/etc/fonts/  fontconfig pointing at the Windows font directory
#   <stage>/app/        the ASCII Saver Python sources, effects and ttfx.exe
#   <stage>/windows/    helper scripts used by the installer
#
# Usage: bash stage-runtime.sh --stage DIR --ttfx PATH [--source DIR]
set -euo pipefail

stage=
ttfx=
source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)

while [[ $# -gt 0 ]]; do
    case $1 in
        --stage) stage=$2; shift 2 ;;
        --ttfx) ttfx=$2; shift 2 ;;
        --source) source_dir=$(cd "$2" && pwd); shift 2 ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; exit 2 ;;
    esac
done

[[ -n $stage ]] || { echo "--stage is required" >&2; exit 2; }
[[ -n $ttfx && -f $ttfx ]] || { echo "--ttfx PATH is required (ttfx.exe)" >&2; exit 2; }

prefix=${MSYSTEM_PREFIX:-/ucrt64}
# A login MSYS shell reports /usr; the GTK runtime always lives in a mingw prefix.
if [[ ! -d $prefix/bin || $prefix == /usr ]]; then
    prefix=/ucrt64
fi
if [[ ! -d $prefix/bin && -d /clang64/bin ]]; then
    prefix=/clang64
fi
[[ -d $prefix/bin ]] || { echo "MSYS2 UCRT64 prefix not found: $prefix" >&2; exit 1; }

say() { printf '%s\n' "$*"; }

python_exe=$prefix/bin/python.exe
[[ -f $python_exe ]] || { echo "python.exe not found in $prefix/bin" >&2; exit 1; }
pyver=$("$python_exe" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
# Remove any previous staging tree so stale files never leak into the package.
rm -rf "$stage"
mkdir -p "$stage"/{bin,lib,share,etc/fonts,app,windows}

say "== python $pyver from $prefix =="

# --- Python runtime -------------------------------------------------------
cp "$prefix/bin/python.exe" "$prefix/bin/pythonw.exe" "$stage/bin/"
# GLib starts child processes through this helper on Windows.
for helper in "$prefix"/bin/gspawn-win*-helper*.exe; do
    [[ -f $helper ]] && cp "$helper" "$stage/bin/"
done
for dll in "$prefix"/bin/python3*.dll; do
    [[ -f $dll && $dll != *.a ]] && cp "$dll" "$stage/bin/"
done
cp -a "$prefix/lib/python$pyver" "$stage/lib/"
rm -rf "$stage/lib/python$pyver"/{test,tests,idlelib,tkinter,turtledemo,ensurepip} \
       "$stage/lib/python$pyver"/config-* \
       "$stage/lib/python$pyver"/lib2to3
# Trim the bundled pieces we never import; site-packages is copied below.
rm -rf "$stage/lib/python$pyver/site-packages"
cp -a "$prefix/lib/python$pyver/site-packages" "$stage/lib/python$pyver/"
rm -rf "$stage/lib/python$pyver/site-packages"/{pip,pip-*,setuptools,setuptools-*,wheel,wheel-*,pkg_resources}
find "$stage/lib/python$pyver" -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null || true

# --- typelibs, schemas, icons ---------------------------------------------
cp -a "$prefix/lib/girepository-1.0" "$stage/lib/"
mkdir -p "$stage/share/glib-2.0/schemas"
cp -a "$prefix"/share/glib-2.0/schemas/*.xml "$prefix/share/glib-2.0/schemas/gschemas.compiled" \
    "$stage/share/glib-2.0/schemas/"
mkdir -p "$stage/share/icons"
cp -a "$prefix/share/icons/Adwaita" "$prefix/share/icons/hicolor" "$stage/share/icons/"
# Register the application icon so window and task bar lookups find it.
app_id=com.github.justadreamerfl.asciisaver
mkdir -p "$stage/share/icons/hicolor/scalable/apps"
cp "$source_dir/data/icons/$app_id.svg" "$stage/share/icons/hicolor/scalable/apps/$app_id.svg"

# --- gdk-pixbuf loaders ----------------------------------------------------
pixbuf_dir=$prefix/lib/gdk-pixbuf-2.0/2.10.0
if [[ -d $pixbuf_dir/loaders ]]; then
    mkdir -p "$stage/lib/gdk-pixbuf-2.0/2.10.0/loaders"
    cp -a "$pixbuf_dir"/loaders/*.dll "$stage/lib/gdk-pixbuf-2.0/2.10.0/loaders/"
    cp "$prefix/bin/gdk-pixbuf-query-loaders.exe" "$stage/bin/"
fi

# --- DLL closure ----------------------------------------------------------
# Walk the PE import tables with objdump and copy every dependency that lives
# in the UCRT64 prefix (system DLLs stay on the system).
roots=(
    "$prefix/bin/python.exe"
    "$prefix/bin/openssl.exe"
    "$prefix"/lib/python$pyver/lib-dynload/*.pyd
    "$prefix/bin/python3${pyver//./}.dll"
    "$prefix"/bin/python3*.dll
    "$prefix"/lib/python$pyver/site-packages/gi/_gi*.pyd
    "$prefix"/lib/python$pyver/site-packages/cairo/*.pyd
    "$prefix/bin/libgtk-4-1.dll"
    "$prefix/bin/libadwaita-1-0.dll"
    "$prefix/bin/libgdk_pixbuf-2.0-0.dll"
    "$prefix/bin/libgirepository-1.0-1.dll"
    "$prefix/bin/libgirepository-2.0-0.dll"
    "$prefix/bin/libpangocairo-1.0-0.dll"
    "$prefix/bin/librsvg-2-2.dll"
)
if [[ -d $pixbuf_dir/loaders ]]; then
    for loader in "$pixbuf_dir"/loaders/*.dll; do
        roots+=("$loader")
    done
fi

declare -A seen=()
queue=()
for root in "${roots[@]}"; do
    [[ -f $root ]] && queue+=("$root")
done
copied=0
while ((${#queue[@]})); do
    file=${queue[0]}
    queue=("${queue[@]:1}")
    [[ -n ${seen[$file]:-} ]] && continue
    seen[$file]=1
    [[ $file == "$prefix/bin/"* && $(dirname "$file") == "$prefix/bin" ]] || true
    while IFS= read -r name; do
        [[ -z $name ]] && continue
        dep=$prefix/bin/$name
        if [[ -f $dep && -z ${seen[$dep]:-} ]]; then
            queue+=("$dep")
        fi
    done < <(objdump -p "$file" 2>/dev/null | sed -n 's/^\s*DLL Name: //p')
done
for file in "${!seen[@]}"; do
    if [[ $(dirname "$file") == "$prefix/bin" && $file != *.a ]]; then
        cp -n "$file" "$stage/bin/" && copied=$((copied + 1))
    fi
done
say "== copied $copied runtime DLLs =="

# --- fontconfig -----------------------------------------------------------
cat > "$stage/etc/fonts/fonts.conf" <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>C:/Windows/Fonts</dir>
  <cachedir prefix="relative">../../cache/fontconfig</cachedir>
  <config></config>
</fontconfig>
EOF

# --- application files ----------------------------------------------------
app=$stage/app
for module in "$source_dir"/src/*.py; do
    cp "$module" "$app/"
done
cp "$ttfx" "$app/ttfx.exe"
cp "$source_dir/VERSION" "$app/"
cp "$source_dir/config/logo.txt" "$app/"
cp -a "$source_dir/src/locale" "$app/"
cp "$prefix/bin/openssl.exe" "$stage/bin/"
cp "$source_dir/packaging/windows/apply-update.ps1" "$stage/windows/"
mkdir -p "$app/effects"
shopt -s nullglob
for pack in "$source_dir"/preview-packs/*.aspr; do
    cp "$pack" "$app/effects/"
done
shopt -u nullglob
cp "$source_dir/data/icons/com.github.justadreamerfl.asciisaver.svg" "$app/icon.svg"
[[ -f $source_dir/data/icons/com.github.justadreamerfl.asciisaver.ico ]] &&
    cp "$source_dir/data/icons/com.github.justadreamerfl.asciisaver.ico" "$app/icon.ico"

# Environment for the bundled runtime: everything is resolved relative to the
# tree, so the install can live anywhere.
cat > "$stage/lib/python$pyver/sitecustomize.py" <<'EOF'
# ASCII Saver bundled runtime: point GTK at the files shipped next to python.exe.
import os

_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_share = os.path.join(_root, "share")


def _default(name, value):
    if not os.environ.get(name):
        os.environ[name] = value


_default("XDG_DATA_DIRS", _share)
_default("GI_TYPELIB_PATH", os.path.join(_root, "lib", "girepository-1.0"))
_default("GSETTINGS_SCHEMA_DIR", os.path.join(_share, "glib-2.0", "schemas"))
_default("FONTCONFIG_FILE", os.path.join(_root, "etc", "fonts", "fonts.conf"))
_default("FC_CACHEDIR", os.path.join(_root, "cache", "fontconfig"))
_pixbuf_cache = os.path.join(_root, "lib", "gdk-pixbuf-2.0", "2.10.0", "loaders.cache")
if os.path.exists(_pixbuf_cache):
    _default("GDK_PIXBUF_MODULE_FILE", _pixbuf_cache)
del _root, _share, _default, _pixbuf_cache
EOF

# --- installer helper scripts --------------------------------------------
cat > "$stage/windows/postinstall.cmd" <<'EOF'
@echo off
rem Regenerate the gdk-pixbuf loader cache with the real install paths.
set "GDK_PIXBUF_MODULEDIR=%~dp0..\lib\gdk-pixbuf-2.0\2.10.0\loaders"
if exist "%~dp0..\bin\gdk-pixbuf-query-loaders.exe" (
  "%~dp0..\bin\gdk-pixbuf-query-loaders.exe" > "%~dp0..\lib\gdk-pixbuf-2.0\2.10.0\loaders.cache" 2>nul
)
exit /b 0
EOF
cat > "$stage/windows/stop-app.cmd" <<'EOF'
@echo off
rem Stop a running watcher or saver that was started from this install tree.
rem Only python and ttfx processes are touched, never the installer or
rem uninstaller, whose own command line also mentions this directory.
set "ROOT=%~dp0.."
for %%I in ("%ROOT%") do set "ROOT=%%~fI"
powershell -NoProfile -Command "$bins = @('bin\python.exe','bin\pythonw.exe','app\ttfx.exe') | ForEach-Object { Join-Path $env:ROOT $_ }; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -in $bins } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
exit /b 0
EOF
cat > "$stage/bin/ascii-saver.cmd" <<'EOF'
@echo off
"%~dp0python.exe" "%~dp0..\app\cli.py" %*
EOF
cat > "$stage/bin/ascii-saverctl.cmd" <<'EOF'
@echo off
"%~dp0python.exe" "%~dp0..\app\ctl.py" %*
EOF

du -sh "$stage" | sed 's/^/staging size: /'
say "== staging tree ready: $stage =="
