#!/usr/bin/env bash
# Publish website/ to the gh-pages branch (GitHub Pages).
#
# The branch is a build artifact: every publish replaces its content with the
# current website/ directory. Pages must be enabled for the repository once
# (Settings > Pages, source: gh-pages branch, / root).
#
# Usage: scripts/publish-website.sh [remote]
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
remote=${1:-origin}
url=$(git -C "$repo" remote get-url "$remote")

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

cp -a "$repo/website/." "$work/"
cd "$work"
git init -q -b gh-pages
git add -A
git -c user.name="$(git -C "$repo" config user.name)" \
    -c user.email="$(git -C "$repo" config user.email)" \
    commit -q -m "Publish the ASCII Saver website"
git push -q -f "$url" gh-pages
printf 'published %s to gh-pages of %s\n' "$repo/website" "$url"
