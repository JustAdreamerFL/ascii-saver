"""Regression tests for resolving the artwork a monitor renders."""
from _bootstrap import SRC  # noqa: F401
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from artwork_selection import resolve_artwork_path, resolve_preview_artwork


class ArtworkSelectionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        (self.base / "artworks").mkdir()
        (self.base / "artworks" / "selected.txt").write_text("selected\n", encoding="utf-8")
        self.logo = self.base / "logo.txt"
        self.logo.write_text("default\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_per_display_artwork_applies_with_shared_palettes(self):
        config = {
            "per_monitor": True,
            "per_monitor_visuals": False,
            "monitor_artwork": {"DP-1": "artworks/selected.txt"},
        }
        self.assertEqual(
            resolve_artwork_path(config, "DP-1", self.base, self.logo),
            self.base / "artworks" / "selected.txt",
        )

    def test_per_display_artwork_is_ignored_in_shared_playback(self):
        config = {
            "per_monitor": False,
            "monitor_artwork": {"DP-1": "artworks/selected.txt"},
        }
        self.assertEqual(
            resolve_artwork_path(config, "DP-1", self.base, self.logo), self.logo)

    def test_missing_or_escaping_artwork_falls_back(self):
        for reference in ("artworks/missing.txt", "../outside.txt", "/tmp/outside.txt"):
            with self.subTest(reference=reference):
                config = {"per_monitor": True, "monitor_artwork": {"DP-1": reference}}
                self.assertEqual(
                    resolve_artwork_path(config, "DP-1", self.base, self.logo), self.logo)

    def test_other_monitor_still_uses_default(self):
        config = {
            "per_monitor": True,
            "monitor_artwork": {"DP-1": "artworks/selected.txt"},
        }
        self.assertEqual(
            resolve_artwork_path(config, "DP-2", self.base, self.logo), self.logo)

    def test_preview_uses_first_applied_artwork_without_a_monitor(self):
        config = {
            "per_monitor": True,
            "per_monitor_visuals": False,
            "monitor_artwork": {"DP-2": "artworks/selected.txt", "DP-1": ""},
        }
        self.assertEqual(
            resolve_preview_artwork(config, self.base, self.logo),
            self.base / "artworks" / "selected.txt",
        )

    def test_preview_prefers_its_own_monitor_artwork(self):
        config = {
            "per_monitor": True,
            "monitor_artwork": {"DP-1": "artworks/selected.txt",
                                "DP-2": "artworks/selected.txt"},
        }
        (self.base / "artworks" / "other.txt").write_text("other\n", encoding="utf-8")
        config["monitor_artwork"]["DP-2"] = "artworks/other.txt"
        self.assertEqual(
            resolve_preview_artwork(config, self.base, self.logo, "DP-2"),
            self.base / "artworks" / "other.txt",
        )

    def test_preview_monitor_without_choice_uses_another_applied_artwork(self):
        config = {
            "per_monitor": True,
            "monitor_artwork": {"DP-1": "artworks/selected.txt", "DP-2": ""},
        }
        self.assertEqual(
            resolve_preview_artwork(config, self.base, self.logo, "DP-2"),
            self.base / "artworks" / "selected.txt",
        )

    def test_preview_falls_back_to_logo_without_applied_artwork(self):
        for config in (
            {"per_monitor": False, "monitor_artwork": {"DP-1": "artworks/selected.txt"}},
            {"per_monitor": True, "monitor_artwork": {}},
            {"per_monitor": True, "monitor_artwork": {"DP-1": "artworks/missing.txt"}},
        ):
            with self.subTest(config=config):
                self.assertEqual(
                    resolve_preview_artwork(config, self.base, self.logo), self.logo)

    def test_renderer_delegates_to_the_shared_resolver(self):
        source = (SRC / "app.py").read_text()
        start = source.index("    def _artwork_path(self)")
        end = source.index("    def _auto_fit_monitor_artwork(self)", start)
        body = source[start:end]
        self.assertIn("resolve_artwork_path(", body)
        self.assertIn("resolve_preview_artwork(", body)
        self.assertIn("if self.monitor is None:", body)
        self.assertNotIn("per_monitor_visuals", body)

    def test_effect_previews_use_the_shared_resolver(self):
        for name in ("effect_preview_window.py", "preferences_gallery.py"):
            with self.subTest(file=name):
                source = (SRC / name).read_text()
                self.assertIn("resolve_preview_artwork(", source)

    def test_preview_windows_size_to_the_artwork(self):
        source = (SRC / "app.py").read_text()
        start = source.index("    def _fit_preview_window(self")
        end = source.index("    def _artwork_path(self)", start)
        body = source[start:end]
        self.assertIn("preview_window_size(", body)
        self.assertIn("self._preview_header.measure(", body)
        self.assertIn('self.connect("map", self._fit_preview_window)', source)
        self.assertIn("self._preview_padding = 32", source)
        self.assertNotIn("set_show_end_title_buttons(False)", source)
        self.assertIn("preview_chrome_colors(self.config)", source)
        effect = (SRC / "effect_preview_window.py").read_text()
        self.assertIn("preview_window_size(", effect)
        self.assertIn("self._preview_header.measure(", effect)
        self.assertIn("self._fit_preview_window()", effect)
        self.assertIn("self._preview_padding = 32", effect)
        self.assertNotIn("set_show_end_title_buttons(False)", effect)
        self.assertIn("preview-action", effect)
        self.assertIn("window.ascii-preview headerbar {", effect)


if __name__ == "__main__":
    unittest.main()
