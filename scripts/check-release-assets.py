#!/usr/bin/env python3
"""Offline checks for installer, preview packs and renderer payload."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root / "src"))


def require(condition, message):
    if not condition:
        raise SystemExit(message)

from effect_selection import EFFECTS
from preview_asset import PackedPreview

require(len(EFFECTS) == len(set(EFFECTS)) == 37, "Effect catalog should contain 37 names")
preview_dir = root / "preview-packs"
missing = [name for name in EFFECTS if not (preview_dir / f"{name}.aspr").is_file()]
require(not missing, f"Missing packed previews: {missing}")
for name in EFFECTS:
    path = preview_dir / f"{name}.aspr"
    require(path.stat().st_size < 750_000, f"Preview pack unexpectedly large: {name}")
    with PackedPreview(path) as pack:
        require(pack.width <= 256 and pack.height <= 100, f"Preview dimensions out of range: {name}")
        require(2 <= pack.frame_count <= 40, f"Preview frame count out of range: {name}")
        first = pack.frame(0)
        middle = pack.frame(pack.frame_count // 2)
        require(first != middle, f"Preview does not change frames: {name}")
        require(len(pack.mask_frame(0)) == pack.width * pack.height, f"Missing tint mask: {name}")
        require(len(pack.mask_frame(pack.frame_count - 1)) == pack.width * pack.height, f"Missing final tint mask: {name}")
installer = (root / "install.sh").read_text()
for marker in ("preview-packs/*.aspr", '"$staged_app/effects"',
               '"$py_src/preview_asset.py"', '"$py_src/preview_tint.py"',
               '"$py_src/effect_library.py"'):
    require(marker in installer, f"Installer missing asset staging instruction: {marker}")
for module in ('artwork_preview_cache', 'artwork_preview_pack', 'playlist_editor'):
    require((root / 'src' / (module + '.py')).is_file() and f'"$py_src/{module}.py"' in installer,
            f'Missing per-display library module: {module}')
view = (root / 'src' / 'preferences_gallery_view.py').read_text()
require('ArtworkPacks(ctl.ttfx_binary' in view and 'ctl.data_dir / "effects"' not in view,
        'Gallery must render the assigned artwork, not the stock samples')
require((root / "ttfx-rust/Cargo.lock").is_file(), "Cargo.lock is missing")
print(f"PASS: {len(EFFECTS)} effect IDs, small decoder-free preview packs and installer payload")
