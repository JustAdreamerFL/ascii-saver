"""Cross-version config compatibility contracts.

A config written by a newer version must survive being opened and saved by
an older one, and an older config must gain defaults in a newer one. The
playback view may filter what this version cannot use, but persistence must
not delete future keys, nested fields or playlist data.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _bootstrap import read_source

import ctl
from helpers import load_config
from playlist_engine import Scheduler, sanitize, validate_preserving
from preferences_model import validate_form
from update_prefs import UpdateSettings


FUTURE_PLAYLIST = {
    "name": "Future",
    "enabled": True,
    "order": "future_order",
    "effects": ["rain", "nonexistent_future_effect"],
    "future_field": 42,
}
KNOWN_PLAYLIST = {
    "name": "Known",
    "enabled": True,
    "order": "shuffle",
    "effects": ["matrix"],
}


class LoadCompatTests(unittest.TestCase):
    def write(self, directory: str, data: dict) -> Path:
        path = Path(directory) / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_future_playlist_does_not_discard_known_playlists(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, {"playlists": [FUTURE_PLAYLIST, KNOWN_PLAYLIST]})
            loaded = load_config(path)
        names = [entry["name"] for entry in loaded["playlists"]]
        self.assertEqual(names, ["Future", "Known"])
        future = loaded["playlists"][0]
        self.assertEqual(future["effects"], ["rain"])
        self.assertEqual(future["order"], "sequential")

    def test_playlist_with_only_future_effects_is_skipped_not_fatal(self):
        result = sanitize([
            {"name": "Alien", "enabled": True, "order": "sequential",
             "effects": ["nonexistent_future_effect"]},
            KNOWN_PLAYLIST,
            "not an object",
            {"name": "", "effects": ["rain"]},
        ])
        self.assertEqual([entry["name"] for entry in result], ["Known"])

    def test_scheduler_survives_future_effects(self):
        scheduler = Scheduler([FUTURE_PLAYLIST, KNOWN_PLAYLIST], seed=1)
        self.assertEqual(
            [entry["name"] for entry in scheduler.playlists], ["Future", "Known"]
        )
        self.assertTrue(scheduler.next())


class PreserveValuesTests(unittest.TestCase):
    def test_unmodified_future_value_is_dropped_from_updates(self):
        kept = ctl.preserve_unmodified_values(
            {"speed": 1.0, "font": "Monospace 20"},
            {"speed": 1.0, "font": "Monospace 18"},
            {"speed": 9.5, "font": "Monospace 18"},
        )
        self.assertNotIn("speed", kept)
        self.assertEqual(kept["font"], "Monospace 20")

    def test_changed_value_still_wins_over_future_raw(self):
        kept = ctl.preserve_unmodified_values(
            {"speed": 1.5},
            {"speed": 1.0},
            {"speed": 9.5},
        )
        self.assertEqual(kept, {"speed": 1.5})

    def test_matching_raw_value_is_not_dropped(self):
        kept = ctl.preserve_unmodified_values(
            {"speed": 1.0},
            {"speed": 1.0},
            {"speed": 1.0},
        )
        self.assertEqual(kept, {"speed": 1.0})

    def test_missing_raw_key_is_not_dropped(self):
        kept = ctl.preserve_unmodified_values(
            {"speed": 1.0},
            {"speed": 1.0},
            {},
        )
        self.assertEqual(kept, {"speed": 1.0})


class RawRoundTripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.config_dir = Path(self.tmpdir.name)
        self.config_file = self.config_dir / "config.json"
        self.patches = [
            mock.patch.object(ctl, "config_dir", self.config_dir),
            mock.patch.object(ctl, "config_file", self.config_file),
        ]
        for patcher in self.patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in self.patches:
            patcher.stop()
        self.tmpdir.cleanup()

    def test_ctl_save_preserves_future_top_level_and_nested_data(self):
        self.config_file.write_text(json.dumps({
            "future_new_key": {"nested": [1, 2, 3]},
            "speed": 9.5,
            "monitor_visuals": {"DP-1": {"palette": ["#AABBCC"], "future_field": "keepme"}},
            "playlists": [FUTURE_PLAYLIST],
        }), encoding="utf-8")
        ctl.update_config_values({"font": "Monospace 23"})
        saved = json.loads(self.config_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["future_new_key"], {"nested": [1, 2, 3]})
        self.assertEqual(saved["speed"], 9.5)
        self.assertEqual(saved["monitor_visuals"]["DP-1"]["future_field"], "keepme")
        self.assertEqual(saved["playlists"], [FUTURE_PLAYLIST])
        self.assertEqual(saved["font"], "Monospace 23")

    def test_load_raw_config_returns_file_as_written(self):
        self.config_file.write_text('{"future_new_key": 1}', encoding="utf-8")
        self.assertEqual(ctl.load_raw_config(), {"future_new_key": 1})
        self.config_file.write_text("{bad", encoding="utf-8")
        self.assertEqual(ctl.load_raw_config(), {})


class PlaylistPreservingTests(unittest.TestCase):
    def test_validate_preserving_keeps_future_data(self):
        result = validate_preserving([FUTURE_PLAYLIST])
        self.assertEqual(result, [FUTURE_PLAYLIST])

    def test_validate_preserving_still_rejects_structural_damage(self):
        for broken in (
            "not a list",
            [{"effects": ["rain"]}],
            [{"name": "X", "effects": []}],
            [{"name": "X", "effects": "rain"}],
            [{"name": "X", "effects": ["rain"], "enabled": "yes"}],
            [{"name": "X", "effects": ["rain"], "order": 3}],
        ):
            with self.subTest(broken=broken):
                with self.assertRaises(ValueError):
                    validate_preserving(broken)

    def test_validate_form_accepts_and_preserves_future_playlist(self):
        form = validate_form(
            playlist_json=json.dumps([FUTURE_PLAYLIST]),
            playlist_enabled=False,
            font="Monospace 18",
            background="#000000",
            excluded_effects=[],
            monitor_artwork={},
        )
        self.assertEqual(form.playlists, [FUTURE_PLAYLIST])


class UpdatePrefsCompatTests(unittest.TestCase):
    def test_unknown_fields_survive_record_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "updates.json"
            path.write_text(json.dumps({
                "auto": True,
                "future_update_field": {"channel": "beta"},
            }), encoding="utf-8")
            settings = UpdateSettings.load(path)
            settings.record("up_to_date", "0.117.0", path=path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["future_update_field"], {"channel": "beta"})
            self.assertEqual(saved["last_result"], "up_to_date")
            self.assertEqual(saved["offered_version"], "0.117.0")


class GuiSaveContractTests(unittest.TestCase):
    def test_preferences_save_merges_against_raw_file(self):
        state = read_source("preferences_state.py")
        self.assertIn("merge_monitor_settings(\n            raw_saved or validated", state)
        self.assertIn("ctl.preserve_unmodified_values(updates, validated, raw_saved)", state)
        self.assertIn("raw_playlists = ctl.load_raw_config().get(\"playlists\")", state)
        self.assertNotIn("raw = load_config(ctl.config_file)", state)

    def test_playlist_editor_loads_and_saves_preserving_data(self):
        editor = read_source("playlist_editor.py")
        self.assertIn('ctl.load_raw_config().get("playlists")' , read_source('preferences_state.py'))
        self.assertIn("validate_preserving(raw or DEFAULT_PLAYLISTS)", editor)


if __name__ == "__main__":
    unittest.main()