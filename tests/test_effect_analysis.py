import json
import tempfile
import unittest
from pathlib import Path

from _bootstrap import SRC  # noqa: F401

from auto_playlists import PATTERNS, generate
from effect_profiles import profile, read_records, recommend_groups
from effect_timing import BoundedLog, duration_summaries


class EffectProfileTests(unittest.TestCase):
    def test_profile_filters_unknown_failed_and_short_samples(self):
        records = [
            {"event": "effect_duration", "success": True, "effect": "beams",
             "monitor": "DP-1", "duration_seconds": value}
            for value in (1.0, 2.0, 3.0)
        ] + [
            {"event": "effect_duration", "success": True, "effect": "decrypt",
             "monitor": "DP-1", "duration_seconds": value}
            for value in (9.0, 10.0, 11.0)
        ] + [
            {"event": "effect_duration", "success": True, "effect": "wipe",
             "monitor": "DP-1", "duration_seconds": value}
            for value in (5.0, 5.5, 6.0)
        ] + [
            {"event": "effect_duration", "success": False, "effect": "beams",
             "monitor": "DP-1", "duration_seconds": 4.0},
            {"event": "effect_duration", "success": True, "effect": "random",
             "monitor": "DP-1", "duration_seconds": 4.0},
            {"event": "effect_duration", "success": True, "effect": "beams",
             "monitor": "DP-2", "duration_seconds": 4.0},
        ]
        rows = profile(records)
        self.assertEqual([row["effect"] for row in rows], ["beams", "decrypt", "wipe"])
        self.assertEqual(rows[0]["median_seconds"], 2.0)
        self.assertEqual(rows[0]["relative_duration"], "short")
        self.assertEqual(rows[1]["relative_duration"], "long")
        self.assertEqual(rows[2]["relative_duration"], "medium")
        groups = recommend_groups(rows)
        self.assertEqual(groups, {"short": ["beams"], "medium": ["wipe"], "long": ["decrypt"]})

    def test_read_records_ignores_malformed_json_and_missing_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "performance.jsonl.1").write_text('{"old": 1}\nnot-json\n', encoding="utf-8")
            (root / "performance.jsonl").write_text('{"new": 2}\n', encoding="utf-8")
            self.assertEqual(list(read_records(root)), [{"old": 1}, {"new": 2}])


class EffectTimingTests(unittest.TestCase):
    def test_bounded_log_rotates_and_appends(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "performance.jsonl"
            path.write_text("x" * 20, encoding="utf-8")
            log = BoundedLog(path, limit_bytes=10)
            log.append({"event": "ready"})
            self.assertTrue((path.parent / "performance.jsonl.1").is_file())
            self.assertEqual(json.loads(path.read_text()), {"event": "ready"})

    def test_duration_summaries_filter_and_aggregate(self):
        records = [
            {"event": "effect_duration", "success": True, "effect": "beams",
             "monitor": "DP-1", "duration_seconds": 1.0},
            {"event": "effect_duration", "success": True, "effect": "beams",
             "monitor": "DP-1", "duration_seconds": 3.0},
            {"event": "effect_duration", "success": False, "effect": "beams",
             "monitor": "DP-1", "duration_seconds": 99.0},
            {"event": "effect_duration", "success": True, "effect": "random",
             "monitor": "DP-1", "duration_seconds": 2.0},
        ]
        self.assertEqual(duration_summaries(records), [{
            "monitor": "DP-1", "effect": "beams", "runs": 2,
            "avg_seconds": 2.0, "min_seconds": 1.0, "max_seconds": 3.0,
        }])


class GeneratedPlaylistTests(unittest.TestCase):
    def test_generation_is_deterministic_and_uses_known_patterns(self):
        first = generate("Smooth wave", per_stage=2, seed=7)
        second = generate("Smooth wave", per_stage=2, seed=7)
        self.assertEqual(first, second)
        self.assertEqual(len(first), len(PATTERNS["Smooth wave"]))
        self.assertTrue(all(stage["enabled"] for stage in first))
        self.assertTrue(all(stage["effects"] for stage in first))

    def test_exclusions_and_invalid_arguments(self):
        result = generate("Always calm", per_stage=1, seed=1, excluded={"beams"})
        self.assertEqual(len(result), 1)
        self.assertNotIn("beams", result[0]["effects"])
        with self.assertRaises(ValueError):
            generate("missing pattern")
        with self.assertRaises(ValueError):
            generate("Always calm", per_stage=0)
        with self.assertRaises(ValueError):
            generate("Always calm", duration="unknown")


if __name__ == "__main__":
    unittest.main()
