#!/usr/bin/env bash
# Install ASCII Saver as an explicitly marked development build.
#
# This wrapper reuses the normal installer, then marks the installed
# application so the development header and Tools -> Development actions are
# enabled. A later ./install.sh replaces the marked tree with a normal build.
set -euo pipefail

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
app_dir="$data_home/ascii-saver"
system_autostart_file="/etc/xdg/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop"

install_build=true
for argument in "$@"; do
    case "$argument" in
        --check|--detect-session|-h|--help) install_build=false ;;
    esac
done

"$source_dir/install.sh" "$@"

if [[ "$install_build" != true ]]; then
    exit 0
fi

if [[ ! -d "$app_dir" ]]; then
    printf 'Development build marker not installed: %s is missing.\n' "$app_dir" >&2
    exit 1
fi

printf 'ASCII Saver development build\n' >"$app_dir/.development-build"

if [[ -f "$system_autostart_file" ]]; then
    # A source build and a distro package share one per-user watcher lock.
    # Keep the package's login entry from starting a competing watcher.
    mkdir -p "$config_home/autostart"
    {
        printf '%s\n' '[Desktop Entry]'
        printf '%s\n' 'Type=Application'
        printf '%s\n' 'Name=ASCII Saver idle watcher'
        printf '%s\n' 'Hidden=true'
    } >"$config_home/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop"
    chmod 0644 "$config_home/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop"
fi

printf '\nDevelopment build installed. Development header and Tools -> Development are enabled.\n'
