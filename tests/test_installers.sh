#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
test_dir=$(mktemp -d "${TMPDIR:-/tmp}/ascii-saver-installer-test.XXXXXX")
delayed_watcher_pid=
cleanup() {
    if [[ -n "$delayed_watcher_pid" ]]; then
        kill -KILL "$delayed_watcher_pid" 2>/dev/null || true
        wait "$delayed_watcher_pid" 2>/dev/null || true
    fi
    rm -rf -- "$test_dir"
}
trap cleanup EXIT INT TERM HUP

fail() {
    printf 'installer test failed: %s\n' "$1" >&2
    exit 1
}

version=9.8.7
package_root="$test_dir/package/ascii-saver-$version"
release_root="$test_dir/releases"
specific_dir="$release_root/download/v$version"
latest_dir="$release_root/latest/download"
marker="$test_dir/installer-ran"
args_file="$test_dir/installer-args"
mkdir -p "$package_root" "$specific_dir" "$latest_dir" "$test_dir/download-tmp"

cat >"$package_root/install.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$@" >"$TEST_INSTALL_ARGS"
printf 'yes\n' >"$TEST_INSTALL_MARKER"
EOF
chmod 0755 "$package_root/install.sh"
tar -czf "$specific_dir/ascii-saver-$version.tar.gz" \
    -C "$test_dir/package" "ascii-saver-$version"
(
    cd -- "$specific_dir"
    sha256sum "ascii-saver-$version.tar.gz" \
        >"ascii-saver-$version.tar.gz.sha256"
)
cp -- "$specific_dir/ascii-saver-$version.tar.gz" "$latest_dir/ascii-saver.tar.gz"
(
    cd -- "$latest_dir"
    sha256sum ascii-saver.tar.gz >ascii-saver.tar.gz.sha256
)

TEST_INSTALL_MARKER="$marker" TEST_INSTALL_ARGS="$args_file" \
ASCII_SAVER_RELEASE_BASE_URL="file://$release_root" TMPDIR="$test_dir/download-tmp" \
    "$project_dir/install-online.sh" --source --version "v$version" --yes --no-start --non-interactive
[[ -f "$marker" ]] || fail 'verified versioned archive did not run its installer'
mapfile -t forwarded_args <"$args_file"
[[ "${forwarded_args[*]}" == '--yes --no-start --non-interactive' ]] || \
    fail 'bootstrap did not forward installer options'
if find "$test_dir/download-tmp" -mindepth 1 -print -quit | grep -q .; then
    fail 'bootstrap left its temporary download directory behind'
fi

rm -f -- "$marker" "$args_file"
TEST_INSTALL_MARKER="$marker" TEST_INSTALL_ARGS="$args_file" \
ASCII_SAVER_RELEASE_BASE_URL="file://$release_root" TMPDIR="$test_dir/download-tmp" \
    "$project_dir/install-online.sh" --source
[[ -f "$marker" ]] || fail 'latest release alias did not run its installer'

rm -f -- "$marker"
printf '%064d  %s\n' 0 "ascii-saver-$version.tar.gz" \
    >"$specific_dir/ascii-saver-$version.tar.gz.sha256"
if TEST_INSTALL_MARKER="$marker" TEST_INSTALL_ARGS="$args_file" \
    ASCII_SAVER_RELEASE_BASE_URL="file://$release_root" \
    "$project_dir/install-online.sh" --source --version "$version" >/dev/null 2>&1; then
    fail 'bootstrap accepted a bad checksum'
fi
[[ ! -e "$marker" ]] || fail 'installer ran after checksum failure'

# Package mode selects the exact distro release and verifies the package.
package_release="$test_dir/package-release/download/v$version"
mkdir -p "$package_release"
printf 'deb\n' >"$package_release/ascii-saver_${version}_amd64.deb"
printf 'fc45\n' >"$package_release/ascii-saver-$version-1.fc45.x86_64.rpm"
printf 'fc44\n' >"$package_release/ascii-saver-$version-1.fc44.x86_64.rpm"
printf 'arch\n' >"$package_release/ascii-saver-$version-1-x86_64.pkg.tar.zst"
(
    cd -- "$package_release"
    sha256sum "ascii-saver_${version}_amd64.deb" ascii-saver-"$version"-* \
        >SHA256SUMS
)
cat >"$test_dir/os-debian" <<'EOF'
ID=debian
VERSION_ID="13"
EOF
cat >"$test_dir/os-fedora-45" <<'EOF'
ID=fedora
VERSION_ID=45
EOF
cat >"$test_dir/os-fedora-44" <<'EOF'
ID=fedora
VERSION_ID=44
EOF
cat >"$test_dir/os-arch" <<'EOF'
ID=arch
EOF
for check in \
    "os-debian ascii-saver_${version}_amd64.deb" \
    "os-fedora-45 ascii-saver-$version-1.fc45.x86_64.rpm" \
    "os-fedora-44 ascii-saver-$version-1.fc44.x86_64.rpm" \
    "os-arch ascii-saver-$version-1-x86_64.pkg.tar.zst"; do
    os_file=${check%% *}
    expected_package=${check#* }
    output=$(ASCII_SAVER_RELEASE_BASE_URL="file://$test_dir/package-release" \
        ASCII_SAVER_OS_RELEASE="$test_dir/$os_file" \
        "$project_dir/install-online.sh" --version "v$version" --check)
    [[ "$output" == *"$expected_package"* ]] || \
        fail "package mode selected the wrong file for $os_file"
done
cat >"$test_dir/os-fedora-46" <<'EOF'
ID=fedora
VERSION_ID=46
EOF
cat >"$test_dir/os-debian-12" <<'EOF'
ID=debian
VERSION_ID="12"
EOF
if ASCII_SAVER_RELEASE_BASE_URL="file://$test_dir/package-release" \
    ASCII_SAVER_OS_RELEASE="$test_dir/os-fedora-46" \
    "$project_dir/install-online.sh" --version "v$version" --check >/dev/null 2>&1; then
    fail 'package mode accepted a Fedora release without a matching package'
fi
if ASCII_SAVER_RELEASE_BASE_URL="file://$test_dir/package-release" \
    ASCII_SAVER_OS_RELEASE="$test_dir/os-debian-12" \
    "$project_dir/install-online.sh" --version "v$version" --check >/dev/null 2>&1; then
    fail 'package mode accepted unsupported Debian 12'
fi

# Package mode must not require Python or Cargo on the installed machine.
mkdir -p "$test_dir/no-python"
cat >"$test_dir/no-python/python3" <<'EOF'
#!/bin/sh
echo 'python3 must not be invoked in package mode' >&2
exit 99
EOF
chmod 0755 "$test_dir/no-python/python3"
if ! PATH="$test_dir/no-python:$PATH" \
    ASCII_SAVER_RELEASE_BASE_URL="file://$test_dir/package-release" \
    ASCII_SAVER_OS_RELEASE="$test_dir/os-debian" \
    "$project_dir/install-online.sh" --version "v$version" --check >/dev/null 2>&1; then
    fail 'package mode unexpectedly invoked Python'
fi

printf '0%.0s' {1..64} >"$package_release/ascii-saver_${version}_amd64.deb"
(
    cd -- "$package_release"
    printf '%064d  %s\n' 0 "ascii-saver_${version}_amd64.deb" \
        >"$test_dir/bad-package.sha"
    cp "$test_dir/bad-package.sha" SHA256SUMS
)
if ASCII_SAVER_RELEASE_BASE_URL="file://$test_dir/package-release" \
    ASCII_SAVER_OS_RELEASE="$test_dir/os-debian" \
    "$project_dir/install-online.sh" --version "v$version" --check >/dev/null 2>&1; then
    fail 'package mode accepted the wrong checksum'
fi


# Exercise an upgrade and rollback without building or contacting the live
# session. The fakes only replace the expensive build/venv steps.
fake_bin="$test_dir/fake-bin"
install_home="$test_dir/install-home"
install_data="$test_dir/install-data"
install_config="$test_dir/install-config"
mkdir -p "$fake_bin" "$install_data/ascii-saver" \
    "$install_config/ascii-saver" "$install_home/.local/bin"
cat >"$fake_bin/cmake" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ "${TEST_CMAKE_FAIL:-0}" == 1 ]]; then
    printf 'cmake must not run when native sources are unchanged\n' >&2
    exit 92
fi
case "${1:-}" in
    -S)
        for argument in "$@"; do
            case "$argument" in
                -DCMAKE_INSTALL_PREFIX=*) printf '%s\n' "${argument#*=}" >"$TEST_CMAKE_STATE" ;;
            esac
        done
        ;;
    --build) ;;
    --install)
        prefix=$(head -n 1 "$TEST_CMAKE_STATE")
        mkdir -p "$prefix"
        printf '%s\n' '#!/bin/sh' 'exit 0' >"$prefix/ascii-saver-watcher"
        chmod 0755 "$prefix/ascii-saver-watcher"
        ;;
    *) exit 2 ;;
esac
EOF
cat >"$fake_bin/cargo" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf 'cargo called\n' >>"${TEST_CARGO_LOG:?}"
if [[ "${TEST_CARGO_FAIL:-0}" == 1 ]]; then
    printf 'cargo must not run when ttfx sources are unchanged\n' >&2
    exit 91
fi
mkdir -p "$CARGO_TARGET_DIR/release"
cat >"$CARGO_TARGET_DIR/release/ttfx" <<'TTFX'
#!/usr/bin/env bash
if [[ "${1:-}" == --help ]]; then
    printf '%s\n' '--stats-file --time-scale --duration-factor --simulation-hold'
    exit 0
fi
exit 2
TTFX
chmod 0755 "$CARGO_TARGET_DIR/release/ttfx"
EOF
cat >"$fake_bin/python3" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ "${1:-}" == - ]]; then
    while IFS= read -r _line; do :; done
elif [[ "${1:-}" == -m && "${2:-}" == venv ]]; then
    destination=${!#}
    mkdir -p "$destination/bin"
    cp -- "$0" "$destination/bin/python"
    chmod 0755 "$destination/bin/python"
elif [[ "${1:-}" == -m && "${2:-}" == pip ]]; then
    printf '%s\n' '#!/nonexistent/staged/python' >"$(dirname -- "$0")/tte"
    chmod 0755 "$(dirname -- "$0")/tte"
else
    exit 2
fi
EOF
cat >"$fake_bin/sed" <<'EOF'
#!/usr/bin/env bash
if [[ "${TEST_SED_FAIL:-0}" == 1 ]]; then
    exit 1
fi
exec /usr/bin/sed "$@"
EOF
cat >"$fake_bin/systemctl" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-}" == --user && "${2:-}" == show-environment ]]; then
    exit 1
fi
exit 0
EOF
cat >"$fake_bin/ttfx-test" <<'EOF'
#!/usr/bin/env bash
if [[ "${1:-}" == --help ]]; then
    printf '%s\n' '--stats-file --time-scale --duration-factor --simulation-hold'
    exit 0
fi
exit 2
EOF
chmod 0755 "$fake_bin/ttfx-test"
chmod 0755 "$fake_bin/cmake" "$fake_bin/cargo" "$fake_bin/python3" "$fake_bin/sed" "$fake_bin/systemctl"

printf 'old application\n' >"$install_data/ascii-saver/old-marker"
printf 'custom art\n' >"$install_config/ascii-saver/logo.txt"
printf '{"idle_delay": 777}\n' >"$install_config/ascii-saver/config.json"
printf 'old launcher\n' >"$install_home/.local/bin/ascii-saver"

install_env=(
    HOME="$install_home"
    XDG_DATA_HOME="$install_data"
    XDG_CONFIG_HOME="$install_config"
    XDG_RUNTIME_DIR="$test_dir/no-systemd-runtime"
    ASCII_SAVER_NO_SESSION=1
    XDG_CURRENT_DESKTOP=KDE
    TEST_CMAKE_STATE="$test_dir/cmake-prefix"
    ASCII_SAVER_TTFX="$fake_bin/ttfx-test"
    PATH="$fake_bin:$PATH"
)
if env "${install_env[@]}" TEST_SED_FAIL=1 "$project_dir/install.sh" >/dev/null 2>&1; then
    fail 'installer did not report a staged upgrade failure'
fi
[[ -f "$install_data/ascii-saver/old-marker" ]] || fail 'failed upgrade did not restore old app'
[[ $(<"$install_home/.local/bin/ascii-saver") == 'old launcher' ]] || \
    fail 'failed upgrade did not restore managed launcher'

# A replacement XDG watcher that exits before claiming its PID must make the
# install fail and roll back instead of reporting a successful upgrade.
mkdir -p "$test_dir/no-systemd-runtime"
session_install_env=(
    HOME="$install_home"
    XDG_DATA_HOME="$install_data"
    XDG_CONFIG_HOME="$install_config"
    XDG_RUNTIME_DIR="$test_dir/no-systemd-runtime"
    XDG_CURRENT_DESKTOP=KDE
    TEST_CMAKE_STATE="$test_dir/cmake-prefix"
    ASCII_SAVER_TTFX="$fake_bin/ttfx-test"
    PATH="$fake_bin:$PATH"
)
if env "${session_install_env[@]}" "$project_dir/install.sh" >/dev/null 2>&1; then
    fail 'installer accepted an XDG watcher that exited during startup'
fi
[[ -f "$install_data/ascii-saver/old-marker" ]] || \
    fail 'watcher startup failure did not restore the old application'
[[ $(<"$install_home/.local/bin/ascii-saver") == 'old launcher' ]] || \
    fail 'watcher startup failure did not restore the old launcher'

env "${install_env[@]}" "$project_dir/install.sh" >/dev/null
[[ ! -e "$install_data/ascii-saver/old-marker" ]] || fail 'successful upgrade kept old app payload'
[[ -x "$install_data/ascii-saver/uninstall.sh" ]] || \
    fail 'successful install did not include the hardened uninstaller'
[[ -x "$install_home/.local/bin/ascii-saver-settings" ]] || \
    fail 'successful install did not include the settings launcher'
[[ -f "$install_data/applications/com.github.justadreamerfl.asciisaver.desktop" ]] || \
    fail 'successful install did not include the control-panel desktop entry'
[[ -f "$install_data/metainfo/com.github.justadreamerfl.asciisaver.metainfo.xml" ]] || \
    fail 'successful install did not include AppStream metadata'
[[ $(<"$install_config/ascii-saver/logo.txt") == 'custom art' ]] || \
    fail 'upgrade overwrote custom art'
[[ $(<"$install_config/ascii-saver/config.json") == '{"idle_delay": 777}' ]] || \
    fail 'upgrade overwrote configuration'
[[ $(readlink "$install_data/ascii-saver/venv/bin/tte") == ttfx ]] || \
    fail 'TTE compatibility launcher must point at the bundled ttfx binary'

# A second successful run covers the normal idempotent-upgrade path.
env "${install_env[@]}" "$project_dir/install.sh" >/dev/null

# Python/data-only upgrades must reuse the installed ttfx and watcher instead
# of compiling native sources again.
reuse_env=()
for setting in "${install_env[@]}"; do
    [[ "$setting" == ASCII_SAVER_TTFX=* ]] || reuse_env+=("$setting")
done
cargo_log="$test_dir/cargo-calls"
: >"$cargo_log"
env "${reuse_env[@]}" TEST_CARGO_LOG="$cargo_log" \
    "$project_dir/install.sh" >/dev/null
[[ $(wc -l <"$cargo_log") -eq 1 ]] || fail 'normal install did not build ttfx once'
[[ -f "$install_data/ascii-saver/.ttfx-source.sha256" ]] || \
    fail 'ttfx source stamp missing after a built install'
[[ -f "$install_data/ascii-saver/.watcher-source.sha256" ]] || \
    fail 'watcher source stamp missing after install'
reuse_output=$(env "${reuse_env[@]}" TEST_CARGO_LOG="$cargo_log" \
    TEST_CARGO_FAIL=1 TEST_CMAKE_FAIL=1 "$project_dir/install.sh")
[[ $(wc -l <"$cargo_log") -eq 1 ]] || fail 'unchanged ttfx source was rebuilt'
[[ "$reuse_output" == *'reusing installed virtual environment and renderer'* ]] || \
    fail 'installer did not report ttfx reuse'
[[ "$reuse_output" == *'watcher source unchanged'* ]] || \
    fail 'installer did not report native watcher reuse'

# GNOME installation must never run CMake or depend on KDE Qt development
# files. Mock only compilation, and confirm that the staged native watcher is
# deployed and the existing custom configuration survives the backend switch.
cat >"$fake_bin/pkg-config" <<'MOCK_PKG'
#!/usr/bin/env bash
case "${1:-}" in
    --exists) exit 0 ;;
    --cflags) printf '%s\n' '-I/mock' ;;
    --libs) printf '%s\n' '-lmock' ;;
    *) exit 2 ;;
esac
MOCK_PKG
cat >"$fake_bin/cc" <<'MOCK_CC'
#!/usr/bin/env bash
set -euo pipefail
output=
while (( $# )); do
    if [[ "$1" == -o ]]; then
        shift
        output=${1:-}
    fi
    shift || true
done
[[ -n "$output" ]]
printf '#!/bin/sh\nexit 0\n' >"$output"
chmod 0755 "$output"
MOCK_CC
cat >"$fake_bin/cmake" <<'MOCK_CMAKE_FAILURE'
#!/bin/sh
printf 'GNOME installer attempted to invoke KDE CMake\n' >&2
exit 88
MOCK_CMAKE_FAILURE
chmod 0755 "$fake_bin/pkg-config" "$fake_bin/cc" "$fake_bin/cmake"
env "${install_env[@]}" XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_DESKTOP=gnome \
    "$project_dir/install.sh" >/dev/null
[[ -x "$install_data/ascii-saver/ascii-saver-watcher" ]] || \
    fail 'GNOME native watcher missing after install'
[[ $(<"$install_config/ascii-saver/config.json") == '{"idle_delay": 777}' ]] || \
    fail 'GNOME backend migration modified user settings'

# The uninstaller must wait for a non-systemd watcher to release its executable
# before removing the application directory. This reproduces the same lock race
# that the upgrader must avoid before starting a replacement watcher.
wait_home="$test_dir/wait-home"
wait_data="$test_dir/wait-data"
wait_config="$test_dir/wait-config"
wait_runtime="$test_dir/wait-runtime"
mkdir -p "$wait_home/.local/bin" "$wait_data/ascii-saver" \
    "$wait_config/ascii-saver" "$wait_runtime"
cp -- /bin/bash "$wait_data/ascii-saver/ascii-saver-watcher"
"$wait_data/ascii-saver/ascii-saver-watcher" -c \
    'trap "sleep 0.4; exit 0" TERM; while :; do sleep 1; done' &
delayed_watcher_pid=$!
printf '%s\n' "$delayed_watcher_pid" \
    >"$wait_runtime/ascii-saver-watcher-$(id -u).pid"
HOME="$wait_home" XDG_DATA_HOME="$wait_data" XDG_CONFIG_HOME="$wait_config" \
XDG_RUNTIME_DIR="$wait_runtime" PATH="$fake_bin:$PATH" "$project_dir/uninstall.sh" >/dev/null
if kill -0 "$delayed_watcher_pid" 2>/dev/null; then
    fail 'uninstaller returned before the XDG watcher exited'
fi
wait "$delayed_watcher_pid" 2>/dev/null || true
delayed_watcher_pid=

isolated_home="$test_dir/home"
isolated_data="$test_dir/data"
isolated_config="$test_dir/config"
mkdir -p "$isolated_home/.local/bin" "$isolated_data/ascii-saver" \
    "$isolated_data/applications" "$isolated_data/metainfo" \
    "$isolated_data/icons/hicolor/scalable/apps" "$isolated_config/ascii-saver" \
    "$isolated_config/systemd/user" "$isolated_config/autostart"
printf 'custom art\n' >"$isolated_config/ascii-saver/logo.txt"
printf '{}\n' >"$isolated_config/ascii-saver/config.json"
touch "$isolated_data/ascii-saver/app.py" \
    "$isolated_data/applications/io.github.kde_ascii_saver.AsciiSaver.desktop" \
    "$isolated_data/applications/com.github.justadreamerfl.asciisaver.desktop" \
    "$isolated_data/metainfo/com.github.justadreamerfl.asciisaver.metainfo.xml" \
    "$isolated_data/icons/hicolor/scalable/apps/com.github.justadreamerfl.asciisaver.svg" \
    "$isolated_data/applications/io.github.robbybobby77.AsciiSaver.desktop" \
    "$isolated_data/metainfo/io.github.robbybobby77.AsciiSaver.metainfo.xml" \
    "$isolated_data/icons/hicolor/scalable/apps/io.github.robbybobby77.AsciiSaver.svg" \
    "$isolated_home/.local/bin/ascii-saver" \
    "$isolated_home/.local/bin/ascii-saverctl" \
    "$isolated_home/.local/bin/ascii-saver-watcher" \
    "$isolated_home/.local/bin/ascii-saver-settings" \
    "$isolated_config/systemd/user/ascii-saver.service" \
    "$isolated_config/autostart/ascii-saver-watcher.desktop"
touch "$isolated_config/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop" \
    "$isolated_config/autostart/io.github.robbybobby77.AsciiSaver.Watcher.desktop"

HOME="$isolated_home" XDG_DATA_HOME="$isolated_data" XDG_CONFIG_HOME="$isolated_config" \
ASCII_SAVER_NO_SESSION=1 "$project_dir/uninstall.sh"
[[ ! -e "$isolated_data/ascii-saver" ]] || fail 'uninstaller left application data behind'
[[ -f "$isolated_config/ascii-saver/logo.txt" ]] || fail 'uninstaller removed custom art'
[[ -f "$isolated_config/ascii-saver/config.json" ]] || fail 'uninstaller removed configuration'
[[ ! -e "$isolated_data/applications/com.github.justadreamerfl.asciisaver.desktop" && \
   ! -e "$isolated_data/applications/io.github.robbybobby77.AsciiSaver.desktop" ]] || \
    fail 'uninstaller left desktop entries behind'
[[ ! -e "$isolated_config/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop" && \
   ! -e "$isolated_config/autostart/io.github.robbybobby77.AsciiSaver.Watcher.desktop" ]] || \
    fail 'uninstaller left autostart entries behind'

# The old KDE-prefixed installation is not migrated or modified by ASCII Saver.
legacy_home="$test_dir/legacy-home"
legacy_data="$test_dir/legacy-data"
legacy_config="$test_dir/legacy-config"
legacy_cache="$test_dir/legacy-cache"
mkdir -p "$legacy_home/.local/bin" "$legacy_config/kde-ascii-saver/artworks"     "$legacy_cache/kde-ascii-saver/cargo-target/release" "$legacy_data"
printf '{"idle_delay": 315, "enabled": true}
' > "$legacy_config/kde-ascii-saver/config.json"
printf 'legacy artwork
' > "$legacy_config/kde-ascii-saver/artworks/portrait.txt"
printf 'cached compilation
' > "$legacy_cache/kde-ascii-saver/cargo-target/release/cache-marker"
env HOME="$legacy_home" XDG_DATA_HOME="$legacy_data" XDG_CONFIG_HOME="$legacy_config"     XDG_CACHE_HOME="$legacy_cache" XDG_RUNTIME_DIR="$test_dir/no-systemd-runtime"     XDG_CURRENT_DESKTOP=GNOME ASCII_SAVER_NO_SESSION=1     ASCII_SAVER_TTFX="$fake_bin/ttfx-test" PATH="$fake_bin:$PATH"     "$project_dir/install.sh" >/dev/null
[[ -f "$legacy_config/ascii-saver/config.json" ]] || fail 'new config not created'
[[ $(<"$legacy_config/ascii-saver/config.json") != '{"idle_delay": 315, "enabled": true}' ]] ||     fail 'old configuration unexpectedly imported'
[[ ! -f "$legacy_config/ascii-saver/artworks/portrait.txt" ]] ||     fail 'old artwork unexpectedly imported'
[[ -f "$legacy_config/kde-ascii-saver/artworks/portrait.txt" ]] ||     fail 'old artwork unexpectedly modified'
[[ -f "$legacy_cache/kde-ascii-saver/cargo-target/release/cache-marker" ]] ||     fail 'old cache unexpectedly modified'

# The self-extracting .run installer: assemble a stub payload around the real
# header so its architecture check, backend selection, install forwarding and
# uninstall path are exercised without a multi-megabyte native build.
run_dir="$test_dir/run"
run_payload="$run_dir/payload"
mkdir -p "$run_payload/tree/scripts" "$run_payload/watchers/gnome"
cp -- "$project_dir/scripts/detect-session.sh" "$run_payload/tree/scripts/"
cat >"$run_payload/tree/install.sh" <<'STUB_INSTALL'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$@" >"$TEST_RUN_ARGS"
printf '%s\n' "$ASCII_SAVER_TTFX" "$ASCII_SAVER_WATCHER" >"$TEST_RUN_ENV"
mkdir -p "$XDG_DATA_HOME/ascii-saver"
printf '%s\n' '#!/usr/bin/env bash' \
    'printf "uninstalled\n" >"$TEST_RUN_UNINSTALLED"' \
    >"$XDG_DATA_HOME/ascii-saver/uninstall.sh"
chmod 0755 "$XDG_DATA_HOME/ascii-saver/uninstall.sh"
STUB_INSTALL
chmod 0755 "$run_payload/tree/install.sh"
printf '#!/bin/sh\nexit 0\n' >"$run_payload/watchers/gnome/ascii-saver-watcher"
printf '#!/bin/sh\nexit 0\n' >"$run_payload/ttfx"
chmod 0755 "$run_payload/watchers/gnome/ascii-saver-watcher" "$run_payload/ttfx"
printf '%s\n' "$(uname -m)" >"$run_payload/.arch"
printf '1.2.3\n' >"$run_payload/.version"

assemble_run() {
    local arch=$1 output=$2
    sed -e 's/@VERSION@/1.2.3/' -e "s/@ARCH@/$arch/" \
        "$project_dir/packaging/linux/run-installer-header.sh" >"$run_dir/header"
    bash -n "$run_dir/header"
    {
        cat "$run_dir/header"
        tar -C "$run_payload" -czf - .
    } >"$output"
    chmod 0755 "$output"
}
assemble_run "$(uname -m)" "$run_dir/ascii-saver.run"

run_home="$test_dir/run-home"
run_data="$test_dir/run-data"
run_config="$test_dir/run-config"
mkdir -p "$run_home/.local/bin" "$run_data/applications" "$run_config"
run_args_file="$test_dir/run-args"
run_env_file="$test_dir/run-env"
run_uninstalled="$test_dir/run-uninstalled"
# No display: the header must take its terminal path, never open a GUI dialog.
run_common=(HOME="$run_home" XDG_DATA_HOME="$run_data" XDG_CONFIG_HOME="$run_config"
    DISPLAY= WAYLAND_DISPLAY= XDG_CURRENT_DESKTOP=GNOME ASCII_SAVER_INSTALLER_TERMINAL=1
    TEST_RUN_ARGS="$run_args_file" TEST_RUN_ENV="$run_env_file"
    TEST_RUN_UNINSTALLED="$run_uninstalled")

info=$(env "${run_common[@]}" "$run_dir/ascii-saver.run" --payload-info)
[[ "$info" == *'version: 1.2.3'* && "$info" == *'backends: gnome'* ]] || \
    fail 'run installer did not report its payload'

env "${run_common[@]}" "$run_dir/ascii-saver.run" --yes --no-start < /dev/null > /dev/null
[[ $(tr '\n' ' ' <"$run_args_file") == '--yes --no-start --non-interactive ' ]] || \
    fail 'run installer did not forward its options'
mapfile -t run_env <"$run_env_file"
[[ ${run_env[0]} == */ttfx && ${run_env[1]} == */watchers/gnome/ascii-saver-watcher ]] || \
    fail 'run installer did not expose the prebuilt native binaries'
[[ -f "$run_data/applications/ascii-saver-uninstall.desktop" ]] || \
    fail 'run installer did not add the uninstall entry'

env "${run_common[@]}" "$run_dir/ascii-saver.run" --uninstall > /dev/null
[[ -f "$run_uninstalled" ]] || fail 'run installer did not run the uninstaller'
[[ ! -e "$run_data/applications/ascii-saver-uninstall.desktop" ]] || \
    fail 'run installer left its uninstall entry behind'

if env "${run_common[@]}" XDG_CURRENT_DESKTOP=KDE \
    "$run_dir/ascii-saver.run" --yes > /dev/null 2>&1; then
    fail 'run installer accepted a desktop without an embedded watcher'
fi
assemble_run mips64 "$run_dir/foreign.run"
if env "${run_common[@]}" "$run_dir/foreign.run" --yes > /dev/null 2>&1; then
    fail 'run installer accepted a foreign architecture'
fi

printf 'Installer tests passed.\n'
