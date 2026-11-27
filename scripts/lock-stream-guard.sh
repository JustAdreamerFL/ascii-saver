#!/usr/bin/env bash
# Keep the lock-stream service aligned with the installed app version.
set -euo pipefail

app_dir=${1:-${ASCII_SAVER_PACKAGE_DIR:-/usr/bin/../lib/ascii-saver}}
unit_name=ascii-saver-lock-stream.service
unit_dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
unit="$unit_dir/$unit_name"
plugin=org.asciisaver.lockstream
backup=${XDG_CONFIG_HOME:-$HOME/.config}/ascii-saver/lock-stream-plugin.before
python="$app_dir/venv/bin/python"
[[ -x "$python" ]] || python=/usr/bin/python3

systemctl --user >/dev/null 2>&1 || exit 0

if [[ -f "$app_dir/lock_stream.py" && -f "$app_dir/lock_stream_listener.py" ]]; then
    selected=$(kreadconfig6 --file kscreenlockerrc --group Greeter \
        --key WallpaperPlugin 2>/dev/null || true)
    if [[ "$selected" == "$plugin" ]]; then
        if [[ ! -f "$unit" ]]; then
            mkdir -p "$unit_dir"
            cat >"$unit" <<UNIT
[Unit]
Description=ASCII Saver lock-screen stream listener

[Service]
ExecStart=$python $app_dir/lock_stream_listener.py
Restart=on-failure

[Install]
WantedBy=default.target
UNIT
            systemctl --user daemon-reload >/dev/null 2>&1 || true
        fi
        systemctl --user enable --now "$unit_name" >/dev/null 2>&1 || true
    else
        systemctl --user disable --now "$unit_name" >/dev/null 2>&1 || true
    fi
else
    systemctl --user disable --now "$unit_name" >/dev/null 2>&1 || true
    rm -f "$unit"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    if command -v kwriteconfig6 >/dev/null; then
        previous=""
        [[ -f "$backup" ]] && previous=$(<"$backup")
        [[ -n "$previous" && "$previous" != __NONE__ ]] || previous=org.kde.image
        kwriteconfig6 --file kscreenlockerrc --group Greeter \
            --key WallpaperPlugin "$previous" >/dev/null 2>&1 || true
        command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
        rm -f "$backup"
    fi
fi
