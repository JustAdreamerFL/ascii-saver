#!/usr/bin/env bash
# Remove the per-user ASCII Saver installation on Windows.
#
# User configuration and artwork in ~/.config/ascii-saver are preserved,
# matching the Linux uninstaller's contract.
set -euo pipefail

home_dir=${HOME:?}
app_dir="$home_dir/.local/share/ascii-saver"
bin_dir="$home_dir/.local/bin"
config_dir="${ASCII_SAVER_CONFIG_DIR:-$home_dir/.config/ascii-saver}"

# Stop a running watcher and renderer before deleting their files. The PID
# files live in the per-user runtime directory.
runtime_base=${LOCALAPPDATA:-${TEMP:-$home_dir}}
runtime_dir="$runtime_base/ascii-saver"
for pid_file in "$runtime_dir"/ascii-saver*.pid; do
    [[ -f $pid_file ]] || continue
    pid=$(tr -dc '0-9' < "$pid_file" || true)
    [[ -n $pid ]] && cmd.exe //c "taskkill /PID $pid /F" >/dev/null 2>&1 || true
    rm -f "$pid_file"
done

if [[ -f $app_dir/windows/shortcuts.ps1 ]]; then
    powershell -NoProfile -ExecutionPolicy Bypass \
        -File "$(cygpath -w "$app_dir/windows/shortcuts.ps1")" -Action uninstall || true
fi

rm -f "$bin_dir/ascii-saver.cmd" "$bin_dir/ascii-saver-settings.cmd" \
      "$bin_dir/ascii-saverctl.cmd" "$bin_dir/ascii-saver-watcher.cmd"
rm -rf "$app_dir"
printf 'ASCII Saver removed. Settings and artwork remain in %s\n' "$config_dir"
