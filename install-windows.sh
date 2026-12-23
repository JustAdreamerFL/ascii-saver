#!/usr/bin/env bash
# Install ASCII Saver for the current user on Windows (inside MSYS2).
#
# This is the Windows counterpart of install.sh: no virtual environment, no
# systemd unit and no native watcher. The Python interpreter, GTK4 and
# libadwaita come from MSYS2 UCRT64; the installer only deploys the
# application files, ttfx.exe, launchers, a Start Menu shortcut and the
# per-user autostart entry.
#
# Usage: bash install-windows.sh [--no-autostart] [--no-shortcut] [--quiet]
set -euo pipefail

source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
home_dir=${HOME:?}
app_dir="$home_dir/.local/share/ascii-saver"
bin_dir="$home_dir/.local/bin"
config_dir="${ASCII_SAVER_CONFIG_DIR:-$home_dir/.config/ascii-saver}"

autostart=1
shortcut=1
for argument in "$@"; do
    case "$argument" in
        --no-autostart) autostart=0 ;;
        --no-shortcut) shortcut=0 ;;
        --quiet) ;;
        -h|--help)
            sed -n '2,12p' "$0"
            exit 0
            ;;
        *)
            printf 'Unknown option: %s\n' "$argument" >&2
            exit 2
            ;;
    esac
done

say() { printf '%s\n' "$*"; }

find_python() {
    if [[ -n ${ASCII_SAVER_PYTHON:-} ]]; then
        printf '%s' "$ASCII_SAVER_PYTHON"
        return
    fi
    local prefix candidates=()
    [[ -n ${MSYSTEM_PREFIX:-} ]] && candidates+=("$MSYSTEM_PREFIX/bin/python.exe")
    candidates+=(/ucrt64/bin/python.exe /c/msys64/ucrt64/bin/python.exe)
    for prefix in "${candidates[@]}"; do
        if [[ -x $prefix ]]; then
            printf '%s' "$prefix"
            return
        fi
    done
}

python_bin=$(find_python || true)
if [[ -z $python_bin ]]; then
    printf 'Python for GTK not found. Install MSYS2 UCRT64 GTK4:\n' >&2
    printf '  pacman -S mingw-w64-ucrt-x86_64-python-gobject \\\n' >&2
    printf '            mingw-w64-ucrt-x86_64-gtk4 \\\n' >&2
    printf '            mingw-w64-ucrt-x86_64-libadwaita\n' >&2
    printf 'Or set ASCII_SAVER_PYTHON to python.exe.\n' >&2
    exit 1
fi
pythonw_bin="${python_bin%python.exe}pythonw.exe"
[[ -x $pythonw_bin ]] || pythonw_bin=$python_bin

ttfx_bin=${ASCII_SAVER_TTFX:-}
if [[ -z $ttfx_bin ]]; then
    for candidate in "$source_dir/ttfx-rust/target/release/ttfx.exe" \
                     "$(command -v ttfx.exe 2>/dev/null || true)" \
                     "$(command -v ttfx 2>/dev/null || true)"; do
        if [[ -n $candidate && -f $candidate ]]; then
            ttfx_bin=$candidate
            break
        fi
    done
fi
if [[ -z $ttfx_bin || ! -f $ttfx_bin ]]; then
    printf 'ttfx.exe not found. Build it first (cargo build --release in ttfx-rust)\n' >&2
    printf 'or set ASCII_SAVER_TTFX to the Windows ttfx executable.\n' >&2
    exit 1
fi

if [[ ! $python_bin =~ ^/ ]]; then
    # Accept a Windows path for ASCII_SAVER_PYTHON and convert it for bash.
    python_bin=$(cygpath -u "$python_bin")
fi

say "Installing ASCII Saver to $app_dir"
mkdir -p "$app_dir" "$bin_dir" "$config_dir"
chmod 700 "$app_dir" 2>/dev/null || true

# Application modules. Anything imported by name must be in the app dir.
for module in "$source_dir"/src/*.py; do
    install -m 0644 "$module" "$app_dir/$(basename "$module")"
done
install -m 0755 "$ttfx_bin" "$app_dir/ttfx.exe"

mkdir -p "$app_dir/effects"
for pack in "$source_dir"/preview-packs/*.aspr; do
    [[ -f $pack ]] && install -m 0644 "$pack" "$app_dir/effects/$(basename "$pack")"
done
mkdir -p "$app_dir/windows"
install -m 0644 "$source_dir/data/windows/shortcuts.ps1" "$app_dir/windows/shortcuts.ps1"
install -m 0644 "$source_dir/data/icons/com.github.justadreamerfl.asciisaver.svg" "$app_dir/icon.svg"
if [[ -f $source_dir/data/icons/com.github.justadreamerfl.asciisaver.ico ]]; then
    install -m 0644 "$source_dir/data/icons/com.github.justadreamerfl.asciisaver.ico" "$app_dir/icon.ico"
fi

# Seed the user configuration without touching an existing one.
[[ -e $config_dir/config.json ]] || install -m 0644 "$source_dir/config/config.json" "$config_dir/config.json"
[[ -e $config_dir/logo.txt ]] || install -m 0644 "$source_dir/config/logo.txt" "$config_dir/logo.txt"

app_win=$(cygpath -w "$app_dir")
python_win=$(cygpath -w "$python_bin")

write_launcher() {
    local name=$1 script=$2
    cat > "$bin_dir/$name.cmd" <<EOF
@echo off
"%python_win%" "$app_win\\$script" %*
EOF
}
write_launcher ascii-saver cli.py
write_launcher ascii-saver-settings settings.py
write_launcher ascii-saverctl ctl.py
write_launcher ascii-saver-watcher watcher_windows.py

if [[ $shortcut -eq 1 || $autostart -eq 1 ]]; then
    powershell_args=(
        -NoProfile -ExecutionPolicy Bypass
        -File "$(cygpath -w "$app_dir/windows/shortcuts.ps1")"
        -Action install
        -Python "$(cygpath -w "$pythonw_bin")"
        -Script "$(cygpath -w "$app_dir/settings.py")"
        -AppDir "$app_win"
        -AutostartCommand "\"$(cygpath -w "$pythonw_bin")\" \"$(cygpath -w "$app_dir/watcher_windows.py")\""
    )
    [[ -f $app_dir/icon.ico ]] && powershell_args+=(-Icon "$(cygpath -w "$app_dir/icon.ico")")
    [[ $autostart -eq 1 ]] && powershell_args+=(-Autostart)
    [[ $shortcut -eq 1 ]] && powershell_args+=(-Shortcut)
    powershell "${powershell_args[@]}"
fi

say "Installed."
say "  app:      $app_dir"
say "  commands: $bin_dir/ascii-saver.cmd (add %USERPROFILE%\\.local\\bin to PATH)"
say "  settings: Start Menu > ASCII Saver"
