#!/usr/bin/env bash
# Build the per-user self-extracting installer:
#   dist/AsciiSaver-<version>-linux-<arch>-installer.run
#
# The payload carries the source tree plus prebuilt native binaries: the
# instrumented ttfx renderer and one idle watcher per embedded desktop
# backend. install.sh inside the payload does the real installation, so the
# .run and a source install share one integration implementation.
#
# Backends are detected from what can be built here: the KDE watcher needs
# Qt 6/KF6 development files, the GNOME watcher needs gio-2.0 and
# json-glib-1.0. Override with BACKENDS="kde gnome".
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
version=$(head -n 1 VERSION)
arch=${ARCH:-$(uname -m)}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
payload=$work/payload
mkdir -p "$payload/watchers"

printf 'Building the instrumented ttfx renderer...\n'
cargo_target_dir=${CARGO_TARGET_DIR:-$root/ttfx-rust/target}
cargo build --release --locked --manifest-path ttfx-rust/Cargo.toml
install -m 0755 "$cargo_target_dir/release/ttfx" "$payload/ttfx"

stage_backend() {
    local backend=$1 home=$work/stage-$backend
    mkdir -p "$home"
    # Prefer the system Python: install.sh checks for the GTK bindings with
    # `python3`, and a build agent's virtualenv often shadows it without gi.
    if ! PATH=/usr/bin:$PATH HOME=$home XDG_DATA_HOME=$home/data XDG_CONFIG_HOME=$home/config \
        ASCII_SAVER_BACKEND=$backend ASCII_SAVER_TTFX=$payload/ttfx \
        ./install.sh --yes --no-install-deps --no-start --non-interactive \
            >"$work/stage-$backend.log" 2>&1; then
        printf 'Skipping %s watcher, it cannot be built here:\n' "$backend" >&2
        tail -n 4 "$work/stage-$backend.log" >&2
        return 1
    fi
    mkdir -p "$payload/watchers/$backend"
    install -m 0755 "$home/data/ascii-saver/ascii-saver-watcher" \
        "$payload/watchers/$backend/ascii-saver-watcher"
    printf 'Embedded the %s idle watcher.\n' "$backend"
}

backends=${BACKENDS:-auto}
if [[ "$backends" == auto ]]; then
    # Both are attempted; stage_backend skips one whose development files are
    # missing on this machine.
    backends="kde gnome cinnamon"
fi
built=
for backend in $backends; do
    if [[ -d "$payload/watchers/$backend" ]]; then
        continue
    fi
    if stage_backend "$backend"; then
        built+=" $backend"
    fi
done
if [[ -z "$built" ]]; then
    printf 'No idle watcher could be built. Install the development files for\n' >&2
    printf 'Qt 6/KF6 (KDE) or gio-2.0 and json-glib-1.0 (GNOME) and retry.\n' >&2
    exit 1
fi

printf 'Staging the source tree...\n'
mkdir -p "$payload/tree"
tar -C "$root" -cf - \
    --exclude=./.git --exclude='*/target' --exclude=./target \
    --exclude=./dist --exclude='*/__pycache__' --exclude='*.pyc' \
    --exclude=./.ruff_cache \
    --exclude=./tests --exclude=./.hermes \
    . | tar -C "$payload/tree" -xf -

printf '%s\n' "$arch" > "$payload/.arch"
printf '%s\n' "$version" > "$payload/.version"

header=$work/header.sh
sed -e "s/@VERSION@/$version/g" -e "s/@ARCH@/$arch/g" \
    packaging/linux/run-installer-header.sh > "$header"
bash -n "$header"

mkdir -p dist
output=dist/AsciiSaver-${version}-linux-${arch}-installer.run
{
    cat "$header"
    tar -C "$payload" -czf - .
} > "$output"
chmod 0755 "$output"
printf 'Wrote %s (%s, backends:%s)\n' "$output" "$(du -h "$output" | cut -f1)" "$built"
