"""Deterministic artwork selection helpers, independently testable."""
from __future__ import annotations
from pathlib import Path
import secrets

def resolve_artwork_path(config, monitor_id, config_dir, fallback):
    """Resolve the artwork a monitor should render.

    A stored per-display artwork is an explicit user choice. Apply it whenever
    per-display playback is enabled, independently of whether palettes also
    differ per display.
    """
    base = Path(config_dir).resolve()
    selected = config.get("monitor_artwork", {}).get(monitor_id)
    if config.get("per_monitor") and isinstance(selected, str) and selected.strip():
        candidate = (base / selected.strip()).resolve()
        if candidate.is_relative_to(base) and candidate.is_file():
            return candidate
    return fallback

def resolve_preview_artwork(config, config_dir, fallback, monitor_id=None):
    """Pick the applied artwork for a one-effect preview.

    The preview is a single renderer, so it uses the display it opens on. When
    that display has no stored choice, the first display with applied artwork
    is a better representation of the saved configuration than silently
    showing the default logo.
    """
    if monitor_id:
        resolved = resolve_artwork_path(config, monitor_id, config_dir, fallback)
        if resolved != fallback:
            return resolved
    if not config.get("per_monitor"):
        return fallback
    for key in sorted(config.get("monitor_artwork", {})):
        resolved = resolve_artwork_path(config, key, config_dir, fallback)
        if resolved != fallback:
            return resolved
    return fallback

def choose_surprise(identifiers, previous=None, chooser=None):
    candidates = tuple(dict.fromkeys(identifiers))
    if not candidates:
        return None
    alternatives = tuple(item for item in candidates if item != previous)
    pool = alternatives or candidates
    return (chooser or secrets.choice)(pool)


def prioritize_selection(items, identifier):
    """Keep the chosen artwork in the *loaded* gallery page after sorting.

    Paged GTK list views cannot select an artwork on an unseen page. Move only
    the chosen item to the front, leaving the remaining shuffled order intact.
    """
    ordered = list(items)
    if identifier is None:
        return ordered
    index = next((i for i, item in enumerate(ordered)
                  if getattr(item, 'number', None) == identifier), None)
    if index is None:
        return ordered
    return [ordered.pop(index), *ordered]
