#!/usr/bin/env bash
# Build the Windows installer (Inno Setup) in the Windows runner VM and copy
# the resulting .exe back into dist/.
#
# The VM must have MSYS2 UCRT64 with GTK4/libadwaita/PyGObject, the Rust
# toolchain, and Inno Setup 6 installed. See docs/windows-installer.md.
#
# Usage: scripts/win-build-installer.sh [--rebuild-ttfx]
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
rebuild_ttfx=0
for argument in "$@"; do
    case $argument in
        --rebuild-ttfx) rebuild_ttfx=1 ;;
        -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$argument" >&2; exit 2 ;;
    esac
done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

version=$(tr -d '[:space:]' < "$repo/VERSION")
archive="$work/ascii-saver-src.tgz"
tar czf "$archive" -C "$repo" --exclude=./.git --exclude=./ttfx-rust/target \
    --exclude='*/__pycache__' --exclude=./dist .

cat > "$work/vm-build.sh" <<EOF
#!/bin/bash
set -e
export MSYSTEM=UCRT64
export MSYSTEM_PREFIX=/ucrt64
export PATH=/ucrt64/bin:\$PATH
SRC=/c/Users/Administrator/ascii-saver-src
BUILD=/c/Users/Administrator/ascii-saver-build
rm -rf "\$SRC" && mkdir -p "\$SRC"
tar xzf /c/Users/Administrator/ascii-saver-src.tgz -C "\$SRC"
cd "\$SRC"
mkdir -p "\$BUILD"
if [[ $rebuild_ttfx -eq 1 ]]; then
    export PATH="\$HOME/.cargo/bin:/c/runner/w64devkit/w64devkit/bin:\$PATH"
    export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER="C:/runner/w64devkit/w64devkit/bin/gcc.exe"
    (cd ttfx-rust && cargo build --release --quiet)
    cp ttfx-rust/target/release/ttfx.exe "\$BUILD/ttfx.exe"
fi
[[ -f \$BUILD/ttfx.exe ]] || { echo "no \$BUILD/ttfx.exe; run with --rebuild-ttfx first" >&2; exit 1; }
bash packaging/windows/stage-runtime.sh --stage "\$BUILD/stage" --ttfx "\$BUILD/ttfx.exe"
powershell -NoProfile -ExecutionPolicy Bypass \\
    -File "\$(cygpath -w "\$SRC/packaging/windows/build-installer.ps1")" \\
    -Version "$version" \\
    -StagingDir "\$(cygpath -w "\$BUILD/stage")" \\
    -OutDir "\$(cygpath -w "\$BUILD/dist")"
ls -la "\$BUILD/dist"
EOF

scp -q "$archive" justadreamer@100.104.151.41:/tmp/
ssh justadreamer@100.104.151.41 'scp -q -P 2222 -i ~/.hermes/vms/windows-runner/id_ed25519 /tmp/'"$(basename "$archive")"' Administrator@127.0.0.1:C:/Users/Administrator/'
"$repo/scripts/win-vm.sh" "$work/vm-build.sh"

name="ASCII-Saver-$version-win64-x86_64-installable.exe"
mkdir -p "$repo/dist"
ssh justadreamer@100.104.151.41 'scp -q -P 2222 -i ~/.hermes/vms/windows-runner/id_ed25519 Administrator@127.0.0.1:C:/Users/Administrator/ascii-saver-build/dist/'"$name"' /tmp/'
scp -q "justadreamer@100.104.151.41:/tmp/$name" "$repo/dist/"
printf '%s\n' "$repo/dist/$name"
