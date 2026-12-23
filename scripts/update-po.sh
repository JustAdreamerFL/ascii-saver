#!/usr/bin/env bash
# Regenerate the translation template and merge it into every catalog.
#
# New strings are extracted from _() and N_() calls in src/. N_ marks text that
# is translated later, for example titles stored in a module-level table.
# Run this after changing user-facing text, then translate the new entries in
# po/<language>.po (msgattrib --untranslated lists them).
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
for command in xgettext msgmerge; do
    command -v "$command" >/dev/null || {
        printf 'Missing gettext tool: %s\n' "$command" >&2
        exit 1
    }
done
xgettext --language=Python --from-code=UTF-8 --add-comments=Translators: \
    --keyword=_ --keyword=N_ \
    --package-name="ASCII Saver" --package-version="$(cat VERSION)" \
    --output=po/ascii-saver.pot src/*.py
for catalog in po/*.po; do
    [[ -f "$catalog" ]] || continue
    msgmerge --update --backup=none "$catalog" po/ascii-saver.pot
done
# A fuzzy entry is a copied old translation, never a valid one.
if grep -n '^#, fuzzy' po/*.po; then
    printf 'Resolve the fuzzy entries above by hand before building.\n' >&2
    exit 1
fi
