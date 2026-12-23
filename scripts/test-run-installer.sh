#!/usr/bin/env bash
# End-to-end check of the real .run artifact in a throwaway HOME.
set -euo pipefail
project=$(cd -- "$(dirname -- "$0")/.." && pwd)
run=$(ls "$project"/dist/AsciiSaver-*-linux-*-installer.run)
home=$(mktemp -d)
export HOME=$home XDG_DATA_HOME=$home/.local/share XDG_CONFIG_HOME=$home/.config
export XDG_RUNTIME_DIR=$home/run DISPLAY= WAYLAND_DISPLAY=
export XDG_CURRENT_DESKTOP=GNOME ASCII_SAVER_INSTALLER_TERMINAL=1
mkdir -p "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME/ascii-saver" "$home/fakebin"
printf '{"idle_delay": 777}\n' >"$XDG_CONFIG_HOME/ascii-saver/config.json"
printf 'custom art\n' >"$XDG_CONFIG_HOME/ascii-saver/logo.txt"
# The payload is prebuilt: invoking either toolchain is a failure.
for tool in cargo cmake cc; do
    printf '#!/bin/sh\necho "%s must not run" >&2\nexit 99\n' "$tool" >"$home/fakebin/$tool"
    chmod 0755 "$home/fakebin/$tool"
done
export PATH="$home/fakebin:/usr/bin:$PATH"

"$run" --yes --no-start
[[ -x $HOME/.local/bin/ascii-saver ]]
[[ -x $HOME/.local/bin/ascii-saver-settings ]]
[[ -x $XDG_DATA_HOME/ascii-saver/ascii-saver-watcher ]]
[[ -x $XDG_DATA_HOME/ascii-saver/venv/bin/ttfx ]]
[[ -f $XDG_DATA_HOME/ascii-saver/locale/sk/LC_MESSAGES/ascii-saver.mo ]]
[[ -f $XDG_DATA_HOME/applications/com.github.justadreamerfl.asciisaver.desktop ]]
[[ -f $XDG_DATA_HOME/applications/ascii-saver-uninstall.desktop ]]
[[ -f $XDG_DATA_HOME/metainfo/com.github.justadreamerfl.asciisaver.metainfo.xml ]]
[[ -f $XDG_DATA_HOME/icons/hicolor/scalable/apps/com.github.justadreamerfl.asciisaver.svg ]]
[[ $(cat "$XDG_CONFIG_HOME/ascii-saver/config.json") == '{"idle_delay": 777}' ]]
[[ $(cat "$XDG_CONFIG_HOME/ascii-saver/logo.txt") == 'custom art' ]]
desktop=$(cat "$XDG_DATA_HOME/applications/com.github.justadreamerfl.asciisaver.desktop")
[[ $desktop == *"Exec=$HOME/.local/bin/ascii-saver"* ]] || { echo "bad Exec: $desktop"; exit 1; }
launcher=$(cat "$HOME/.local/bin/ascii-saver")
# The launcher resolves the data directory at runtime instead of baking it in.
[[ $launcher == *'ascii-saver/venv/bin/python'* ]] || { echo "bad launcher: $launcher"; exit 1; }

# The installed app starts and reports the version.
version=$("$XDG_DATA_HOME/ascii-saver/venv/bin/python" "$XDG_DATA_HOME/ascii-saver/app.py" --version)
[[ -n $version ]] || { echo "no version"; exit 1; }
printf 'installed version: %s\n' "$version"

# A second run is an upgrade and keeps user data.
"$run" --yes --no-start
[[ $(cat "$XDG_CONFIG_HOME/ascii-saver/config.json") == '{"idle_delay": 777}' ]]

"$run" --uninstall
[[ ! -e $XDG_DATA_HOME/ascii-saver ]]
[[ ! -e $XDG_DATA_HOME/applications/com.github.justadreamerfl.asciisaver.desktop ]]
[[ ! -e $XDG_DATA_HOME/applications/ascii-saver-uninstall.desktop ]]
[[ $(cat "$XDG_CONFIG_HOME/ascii-saver/config.json") == '{"idle_delay": 777}' ]]
[[ $(cat "$XDG_CONFIG_HOME/ascii-saver/logo.txt") == 'custom art' ]]
rm -rf "$home"
echo "run installer e2e passed"
