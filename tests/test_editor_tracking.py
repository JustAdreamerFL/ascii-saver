import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _bootstrap import SRC  # noqa: F401

import ctl
from preferences_controls import PreferenceControlsMixin


class FakeEntry:
    def __init__(self, text):
        self.text = text

    def get_text(self):
        return self.text


class FakeEditor:
    instances = []

    def __init__(self, parent, target, on_finished=None, config_dir=None):
        self.target = target
        self.on_finished = on_finished
        self.config_dir = config_dir
        self.presented = 0
        FakeEditor.instances.append(self)

    def present(self):
        self.presented += 1


class FakePreferences:
    def __init__(self):
        self.monitor_artwork_entries = {"DP-1": FakeEntry("logo.txt")}
        self.notices = []

    def _set_notice(self, message, error=False):
        self.notices.append((message, error))


class EditorTrackingTests(unittest.TestCase):
    def test_repeated_monitor_artwork_editor_open_close(self):
        FakeEditor.instances = []
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "logo.txt").write_text("@\n", encoding="utf-8")
            preferences = FakePreferences()
            with (
                patch.object(ctl, "config_dir", root),
                patch("artwork_editor.ArtworkEditor", FakeEditor),
            ):
                PreferenceControlsMixin._edit_monitor_artwork(preferences, None, "DP-1")
                self.assertEqual(len(FakeEditor.instances), 1)
                first = FakeEditor.instances[0]
                self.assertEqual(first.presented, 1)

                PreferenceControlsMixin._edit_monitor_artwork(preferences, None, "DP-1")
                self.assertEqual(len(FakeEditor.instances), 1)
                self.assertEqual(first.presented, 2)

                first.on_finished("Artwork saved.")
                self.assertNotIn(first.target, preferences._artwork_editors)
                self.assertIn(("Artwork saved.", False), preferences.notices)

                PreferenceControlsMixin._edit_monitor_artwork(preferences, None, "DP-1")
                self.assertEqual(len(FakeEditor.instances), 2)
                self.assertEqual(FakeEditor.instances[1].presented, 1)


if __name__ == "__main__":
    unittest.main()
