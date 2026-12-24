#!/usr/bin/env bash
# ASCII Saver @VERSION@ per-user installer for @ARCH@.
#
# One self-extracting file: this header, then a compressed payload. The
# payload carries the application source, the prebuilt native renderer and
# one prebuilt idle watcher per embedded desktop backend. Running it never
# needs root, Cargo, cmake or any other compiler: the project's own install.sh
# performs the installation with ASCII_SAVER_TTFX and ASCII_SAVER_WATCHER
# pointing at the prebuilt binaries.
set -euo pipefail

app_name="ASCII Saver"
app_version="@VERSION@"
embedded_arch="@ARCH@"
data_home=${XDG_DATA_HOME:-"$HOME/.local/share"}
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
app_dir="$data_home/ascii-saver"
installer_tmp=
ui_bin=
progress_pid=

usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS]

Install or remove $app_name for the current user, without root.
The idle watcher for the running desktop is selected automatically.

Options:
  --yes           Install missing system dependencies without confirmation
  --no-start      Do not enable or start the idle watcher
  --uninstall     Remove the application (settings and artwork are kept)
  --payload-info  List the version, architecture and embedded backends
  -h, --help      Show this help
EOF
}

payload_info() {
    printf 'version: %s\narchitecture: %s\n' "$app_version" "$embedded_arch"
    printf 'backends:'
    for backend in "$installer_tmp/payload"/watchers/*; do
        [[ -d "$backend" ]] && printf ' %s' "${backend##*/}"
    done
    printf '\n'
}

cleanup() {
    if [[ -n "$progress_pid" ]] && kill -0 "$progress_pid" 2>/dev/null; then
        kill "$progress_pid" 2>/dev/null || true
    fi
    if [[ -n "$installer_tmp" ]]; then
        rm -rf "$installer_tmp"
    fi
}
trap cleanup EXIT

have_ui() {
    [[ -n "$ui_bin" ]] && [[ -n "${DISPLAY:-${WAYLAND_DISPLAY:-}}" ]]
}

notify_error() {
    if have_ui; then
        "$ui_bin" --error --title "$app_name" --text "$1" 2>/dev/null || true
    fi
    printf '%s\n' "$1" >&2
}

notify_done() {
    if have_ui; then
        "$ui_bin" --info --title "$app_name" --text "$1" 2>/dev/null || true
    else
        printf '%s\n' "$1"
    fi
}

die() {
    notify_error "$1"
    exit 1
}

run_install() {
    local tree=$1 watcher=$2
    shift 2
    local log="$installer_tmp/install.log"
    if ! have_ui; then
        ASCII_SAVER_TTFX="$installer_tmp/payload/ttfx" \
        ASCII_SAVER_WATCHER="$watcher" \
            bash "$tree/install.sh" "$@"
        return
    fi
    : > "$log"
    ( tail -n +1 -f "$log" 2>/dev/null |
      "$ui_bin" --progress --pulsate --auto-close --no-cancel \
          --title "$app_name" --text "Installing $app_name $app_version…" ) &
    progress_pid=$!
    local status=0
    ASCII_SAVER_TTFX="$installer_tmp/payload/ttfx" \
    ASCII_SAVER_WATCHER="$watcher" \
        bash "$tree/install.sh" "$@" >"$log" 2>&1 || status=$?
    kill "$progress_pid" 2>/dev/null || true
    wait "$progress_pid" 2>/dev/null || true
    progress_pid=
    if ((status != 0)); then
        notify_error "Installation failed:
$(tail -n 12 "$log")"
        return "$status"
    fi
}

main() {
    local assume_args=() backend= mode=install
    while (($#)); do
        case "$1" in
            --yes) assume_args+=(--yes) ;;
            --no-start) assume_args+=(--no-start) ;;
            --uninstall) mode=uninstall ;;
            --payload-info) mode=info ;;
            -h|--help) usage; exit 0 ;;
            *)
                printf 'Unknown option: %s\n\n' "$1" >&2
                usage >&2
                exit 2
                ;;
        esac
        shift
    done

    # A double-clicked .run has no terminal. Prefer a GUI dialog helper, and
    # remember that no helper means the relaunch below must open a terminal.
    if [[ ! -t 1 ]]; then
        local candidate
        for candidate in zenity xenity; do
            if command -v "$candidate" >/dev/null 2>&1; then
                ui_bin=$candidate
                break
            fi
        done
    fi

    installer_tmp=$(mktemp -d "${TMPDIR:-/tmp}/ascii-saver-installer.XXXXXX")
    local marker payload_line
    marker='__ASCII_SAVER_PAYLOAD__'
    payload_line=$(awk -v m="$marker" '$0 == m { print NR + 1; exit }' "$0")
    [[ -n "$payload_line" ]] || die "This installer is incomplete: no payload found."
    mkdir -p "$installer_tmp/payload"
    tail -n +"$payload_line" "$0" | tar -xzf - -C "$installer_tmp/payload" ||
        die "The installer payload is corrupt."

    if [[ $mode == info ]]; then
        payload_info
        return
    fi

    local arch
    arch=$(uname -m)
    if [[ "$arch" != "$embedded_arch" ]]; then
        die "$app_name $app_version is built for $embedded_arch, but this machine is $arch.
Build or download the installer for your architecture."
    fi

    if [[ $mode == uninstall ]]; then
        if [[ ! -f "$app_dir/uninstall.sh" ]]; then
            notify_done "$app_name is not installed in $app_dir."
            return
        fi
        local stop_args=()
        [[ " ${assume_args[*]} " == *" --no-start "* ]] && stop_args+=(--no-stop)
        notify_done "Removing $app_name. Your settings and artwork are kept."
        bash "$app_dir/uninstall.sh" --non-interactive "${stop_args[@]}"
        rm -f "$HOME/.local/bin/ascii-saver-uninstall" \
              "$data_home/applications/ascii-saver-uninstall.desktop"
        return
    fi

    local tree="$installer_tmp/payload/tree"
    [[ -f "$tree/install.sh" ]] || die "The installer payload has no install.sh."

    # Reuse the project's own session detection so the watcher matches what
    # install.sh will select from the same environment.
    backend=$(
        # shellcheck disable=SC1091
        source "$tree/scripts/detect-session.sh"
        detect_desktop_session >/dev/null 2>&1 || true
        printf '%s' "${session_backend:-}"
    )
    local watcher="$installer_tmp/payload/watchers/$backend/ascii-saver-watcher"
    if [[ -z "$backend" || ! -x "$watcher" ]]; then
        local embedded
        embedded=$(payload_info | sed -n 's/^backends://p')
        die "No idle watcher for this desktop (detected: ${backend:-unknown}).
Embedded backends:${embedded}.
Supported sessions: KDE Plasma, GNOME and Cinnamon."
    fi

    # No terminal and no GUI helper: open a terminal instead of silently
    # reading EOF as consent for the remaining prompts.
    if [[ ! -t 1 ]] && ! have_ui && [[ -z "${ASCII_SAVER_INSTALLER_TERMINAL:-}" ]]; then
        local terminal wrapper
        for terminal in x-terminal-emulator gnome-terminal konsole xfce4-terminal \
                        mate-terminal kitty foot alacritty xterm; do
            command -v "$terminal" >/dev/null 2>&1 || continue
            wrapper="$installer_tmp/open-in-terminal.sh"
            printf '%s\n' '#!/usr/bin/env bash' \
                'ASCII_SAVER_INSTALLER_TERMINAL=1 "$@"' \
                'printf "%s\n" "Press Enter to close."; read -r _' > "$wrapper"
            chmod 0755 "$wrapper"
            case "$terminal" in
                gnome-terminal) exec "$terminal" -- "$wrapper" "$0" "$@" ;;
                *) exec "$terminal" -e "$wrapper" "$0" "$@" ;;
            esac
        done
        die "Run this installer from a terminal, or install a dialog helper (zenity)."
    fi

    local install_args=("${assume_args[@]}")
    if [[ ! -t 0 ]]; then
        install_args+=(--non-interactive)
    fi
    if ! run_install "$tree" "$watcher" "${install_args[@]}"; then
        return 1
    fi

    # The application menu entry for removal, next to the app itself.
    mkdir -p "$HOME/.local/bin" "$data_home/applications"
    ln -sfn "$app_dir/uninstall.sh" "$HOME/.local/bin/ascii-saver-uninstall"
    cat > "$data_home/applications/ascii-saver-uninstall.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Uninstall $app_name
Comment=Remove $app_name but keep settings and artwork
Exec=$HOME/.local/bin/ascii-saver-uninstall
Icon=com.github.justadreamerfl.asciisaver
Terminal=true
Categories=Utility;
EOF
    notify_done "$app_name $app_version installed."
}

main "$@"

exit 0
__ASCII_SAVER_PAYLOAD__
