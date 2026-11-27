#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"

if command -v ruff >/dev/null 2>&1; then
    ruff check src scripts tests --select F821,F811,F401,F841
elif command -v uvx >/dev/null 2>&1; then
    uvx ruff check src scripts tests --select F821,F811,F401,F841
else
    printf 'Install ruff or uv to run static analysis.\n' >&2
    exit 1
fi
python3 -m compileall -q src scripts tests
