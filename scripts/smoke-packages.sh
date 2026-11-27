#!/usr/bin/env bash
# Install, upgrade and remove released packages in fresh distro containers.
set -euo pipefail

tag=${1:?usage: smoke-packages.sh TAG [PREVIOUS_TAG]}
previous_tag=${2:-}
assets_dir=${PACKAGE_ASSETS_DIR:-}
version=${tag#v}
temporary_dir=

if [[ -z "$assets_dir" ]]; then
    command -v gh >/dev/null || {
        printf 'gh is required to download release assets.\n' >&2
        exit 1
    }
    temporary_dir=$(mktemp -d "${TMPDIR:-/tmp}/ascii-saver-packages.XXXXXX")
    trap 'rm -rf -- "$temporary_dir"' EXIT
    assets_dir="$temporary_dir/assets"
    mkdir -p "$assets_dir"
    gh release download "$tag" --pattern '*.deb' --pattern '*.rpm' \
        --pattern '*.pkg.tar.zst' --dir "$assets_dir"
    if [[ -n "$previous_tag" ]]; then
        gh release download "$previous_tag" --pattern '*.deb' --pattern '*.rpm' \
            --pattern '*.pkg.tar.zst' --dir "$assets_dir"
    fi
fi

asset_for() {
    local pattern=$1
    find "$assets_dir" -maxdepth 1 -type f -name "$pattern" -print | sort -V | tail -n 1
}

deb=$(asset_for "ascii-saver_${version}_amd64.deb")
rpm=$(asset_for "ascii-saver-${version}-*.rpm")
arch=$(asset_for "ascii-saver-${version}-*x86_64.pkg.tar.zst")
for asset in "$deb" "$rpm" "$arch"; do
    [[ -n "$asset" && -f "$asset" ]] || {
        printf 'Missing package asset for %s in %s\n' "$version" "$assets_dir" >&2
        exit 1
    }
done

run_debian() {
    local previous=$1 current=$2
    docker run --rm -v "$assets_dir:/pkg:ro" debian:latest bash -s -- \
        "$(basename "$previous")" "$(basename "$current")" "$version" <<'SH'
set -euo pipefail
previous=$1 current=$2 version=$3
apt-get update >/dev/null
if [[ -n "$previous" ]]; then apt-get install -y --no-install-recommends "/pkg/$previous" >/dev/null; fi
apt-get install -y --no-install-recommends "/pkg/$current" >/dev/null
/usr/bin/ascii-saver --version | grep -F "$version"
[[ -x /usr/bin/ascii-saver-watcher ]]
apt-get remove -y ascii-saver >/dev/null
[[ ! -e /usr/bin/ascii-saver ]]
SH
}

run_fedora() {
    local image=$1 previous=$2 current=$3
    docker run --rm -v "$assets_dir:/pkg:ro" "$image" bash -s -- \
        "$(basename "$previous")" "$(basename "$current")" "$version" <<'SH'
set -euo pipefail
previous=$1 current=$2 version=$3
if [[ -n "$previous" ]]; then dnf install -y "/pkg/$previous" >/dev/null; fi
dnf install -y "/pkg/$current" >/dev/null
/usr/bin/ascii-saver --version | grep -F "$version"
[[ -x /usr/bin/ascii-saver-watcher ]]
dnf remove -y ascii-saver >/dev/null
[[ ! -e /usr/bin/ascii-saver ]]
SH
}

run_arch() {
    local previous=$1 current=$2
    docker run --rm -v "$assets_dir:/pkg:ro" archlinux:base-devel bash -s -- \
        "$(basename "$previous")" "$(basename "$current")" "$version" <<'SH'
set -euo pipefail
previous=$1 current=$2 version=$3
pacman -Sy --noconfirm >/dev/null
if [[ -n "$previous" ]]; then pacman -U --needed --noconfirm "/pkg/$previous" >/dev/null; fi
pacman -U --needed --noconfirm "/pkg/$current" >/dev/null
/usr/bin/ascii-saver --version | grep -F "$version"
[[ -x /usr/bin/ascii-saver-watcher ]]
pacman -R --noconfirm ascii-saver >/dev/null
[[ ! -e /usr/bin/ascii-saver ]]
SH
}

previous_deb=""
previous_rpm=""
previous_arch=""
if [[ -n "$previous_tag" ]]; then
    previous_version=${previous_tag#v}
    previous_deb=$(asset_for "ascii-saver_${previous_version}_amd64.deb")
    previous_rpm=$(asset_for "ascii-saver-${previous_version}-*.rpm")
    previous_arch=$(asset_for "ascii-saver-${previous_version}-*x86_64.pkg.tar.zst")
fi

printf 'Debian install%s...\n' "${previous_tag:+ and upgrade}"
run_debian "$previous_deb" "$deb"
printf 'Fedora install%s...\n' "${previous_tag:+ and upgrade}"
fedora_version=$(basename "$rpm" | sed -n 's/.*\.fc\([0-9][0-9]*\)\..*/\1/p')
run_fedora "fedora:$fedora_version" "$previous_rpm" "$rpm"
printf 'Arch install%s...\n' "${previous_tag:+ and upgrade}"
run_arch "$previous_arch" "$arch"
printf 'Package install/upgrade/uninstall smoke checks passed for %s.\n' "$tag"
