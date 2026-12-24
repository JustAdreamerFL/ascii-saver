"""GTK-free validation for editable user preferences.

Widgets are deliberately *not* imported here. The same validation can be
run in a headless unit test, a future CLI, or an alternative frontend.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from collections.abc import Mapping, Iterable

from helpers import valid_color
from artwork_library import valid_artwork_reference
from playlist_engine import DEFAULT_PLAYLISTS, validate_preserving as validate_playlists
from i18n import _


@dataclass(frozen=True)
class ValidatedForm:
    playlists: list[dict]
    font: str
    background: str
    excluded_effects: list[str]
    monitor_artwork: dict[str, str]


def validate_form(
    *, playlist_json: str | None, playlist_enabled: bool, font: str,
    background: str, excluded_effects: Iterable[str],
    monitor_artwork: Mapping[str, str],
) -> ValidatedForm:
    """Validate every human-editable free-form value before persistence.

    Invalid monitor artwork names are rejected with an actionable error rather
    than silently removed from the saved configuration. Playlist entries are
    validated structurally but keep unknown effects, order values and extra
    fields, so a config written by a newer version survives saving here.
    """
    # None means the playlist controls were not edited. An explicit [] uses
    # the built-ins, just like the editor and renderer, and stays [] on disk.
    playlists = []
    if playlist_json is not None:
        try:
            playlists = validate_playlists(json.loads(playlist_json))
        except (ValueError, TypeError) as error:
            raise ValueError(_("Playlist format invalid: {error}").format(error=error)) from error
        if playlist_enabled and not any(p["enabled"] for p in (playlists or DEFAULT_PLAYLISTS)):
            raise ValueError(_("Enable at least one playlist before turning on playlist mode."))
    font = font.strip()
    if not font:
        raise ValueError(_("Choose a terminal font."))
    if not valid_color(background):
        raise ValueError(_("Background must be a six-digit #RRGGBB color."))
    excluded = sorted(set(excluded_effects))
    if any(not name or name.startswith("-") for name in excluded):
        raise ValueError(_("Excluded effect names cannot be empty or start with '-'."))
    artwork = {}
    for monitor, raw in monitor_artwork.items():
        name = raw.strip()
        if not name:
            continue
        if not valid_artwork_reference(name):
            raise ValueError(_(
                "Artwork for {display}: choose a .txt from the artwork library "
                "or enter a filename in the configuration folder.").format(display=monitor))
        artwork[monitor] = name
    return ValidatedForm(playlists, font, background, excluded, artwork)
