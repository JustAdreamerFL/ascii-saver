"""Deterministic artwork selection helpers, independently testable."""
from __future__ import annotations
from pathlib import Path
import secrets

def _existing(config_dir, reference):
    from artwork_library import valid_artwork_reference
    if not valid_artwork_reference(reference):
        return None
    base = Path(config_dir).resolve()
    try:
        candidate = (base / reference.strip()).resolve()
        if candidate.is_relative_to(base) and candidate.is_file():
            return candidate
    except (OSError, RuntimeError):
        pass
    return None


def default_artwork_path(config, config_dir, fallback):
    """The selected file stays editable in the library. Never copy over logo.txt."""
    return _existing(config_dir, config.get("default_artwork")) or fallback


def resolve_artwork_path(config, monitor_id, config_dir, fallback):
    if config.get("per_monitor"):
        selected = config.get("monitor_artwork", {}).get(monitor_id)
        path = _existing(config_dir, selected)
        if path:
            return path
    return default_artwork_path(config, config_dir, fallback)


def resolve_preview_artwork(config, config_dir, fallback, monitor_id=None):
    """Prefer the actual monitor, otherwise preview the first assigned file."""
    if monitor_id:
        return resolve_artwork_path(config, monitor_id, config_dir, fallback)
    if config.get("per_monitor"):
        for key in sorted(config.get("monitor_artwork", {})):
            path = _existing(config_dir, config["monitor_artwork"][key])
            if path:
                return path
    return default_artwork_path(config, config_dir, fallback)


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
