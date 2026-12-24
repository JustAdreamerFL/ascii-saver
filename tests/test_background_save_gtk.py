"""Exercise the Appearance save button with a previously saved playlist mode."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _bootstrap import SRC  # noqa: F401
import ctl
from settings import Adw, Gdk, Gio, SettingsApplication, SettingsWindow


@unittest.skipUnless(Gdk.Display.get_default(), "requires a GTK display")
class BackgroundSaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Adw.init()
        cls.app = SettingsApplication()
        cls.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register(None)

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "config.json"
        self.enterContext(patch.multiple(ctl, config_dir=folder, config_file=self.path))
        self.enterContext(patch.multiple(SettingsWindow, _refresh_status=lambda *_: False,
                                         _refresh_activation_control=lambda *_: None,
                                         _check_updates_in_background=lambda *_: False,
                                         _apply_update_on_close=lambda *_: None))

    def open_form(self, playlists, mode=True):
        self.path.write_text(json.dumps(dict(playlist_mode=mode, playlists=playlists,
                                             background="#000000")), encoding="utf-8")
        self.w = SettingsWindow(self.app)
        self.addCleanup(self.w.destroy)
        self.addCleanup(self.w._preferences_closing)
        self.w.sections.set_visible_child_name("appearance")
        self.save = self.w.banner_discard.get_next_sibling()

    def save_yellow(self):
        color = Gdk.RGBA()
        color.parse("#FFFF00")
        self.w.background.set_rgba(color)
        self.assertTrue(self.w._pending_changes)
        self.save.emit("clicked")
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["background"], "#FFFF00")
        self.assertFalse(self.w._pending_changes)
        self.w._load_preferences()
        self.assertEqual(self.w._rgba_hex(self.w.background), "#FFFF00")
        return saved

    def test_save_appearance_with_implicit_default_playlists(self):
        self.open_form([])
        self.assertTrue(self.w.playlist_mode.get_active())
        self.assertTrue(self.w.playlist_editor.items)
        saved = self.save_yellow()
        self.assertEqual(saved["playlists"], [])
        self.assertTrue(saved["playlist_mode"])

    def test_existing_disabled_playlists_do_not_block_or_change_on_color_save(self):
        playlists = [dict(name="Night", enabled=False, effects=["rain"], extra=42)]
        self.open_form(playlists)
        saved = self.save_yellow()
        self.assertEqual(saved["playlists"], playlists)
        self.assertTrue(saved["playlist_mode"])

    def test_explicit_activation_still_rejects_all_disabled(self):
        self.open_form([dict(name="Night", enabled=False, effects=["rain"])], mode=False)
        self.w.playlist_mode.set_active(True)
        with patch.object(self.w, "_set_notice") as notice:
            self.save.emit("clicked")
        notice.assert_called_once()
        self.assertTrue(notice.call_args.kwargs["error"])
        self.assertTrue(self.w._pending_changes)
        self.assertFalse(json.loads(self.path.read_text(encoding="utf-8"))["playlist_mode"])

    def test_background_save_keeps_a_newer_playlist_on_disk(self):
        self.open_form([])
        latest = [dict(name="Updated", enabled=True, effects=["matrix"])]
        self.path.write_text(json.dumps(dict(playlists=latest, playlist_mode=False)), encoding="utf-8")
        saved = self.save_yellow()
        self.assertEqual(saved["playlists"], latest)
        self.assertFalse(saved["playlist_mode"])
