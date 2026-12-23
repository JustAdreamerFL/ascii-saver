#!/usr/bin/env bash
# Compile po/<language>.po into src/locale/<language>/LC_MESSAGES/ascii-saver.mo.
#
# The compiled catalogs are what the application loads at runtime; install.sh
# and packaging/linux/build-payload.sh copy the whole src/locale tree beside
# the Python modules. Run this after editing a .po file.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
command -v msgfmt >/dev/null || {
    printf 'Missing gettext tool: msgfmt\n' >&2
    exit 1
}
status=0
for catalog in po/*.po; do
    [[ -f "$catalog" ]] || continue
    language=$(basename "$catalog" .po)
    target="src/locale/$language/LC_MESSAGES/ascii-saver.mo"
    mkdir -p "$(dirname "$target")"
    msgfmt --check --check-format --statistics -o "$target" "$catalog" || status=1
done
exit "$status"
