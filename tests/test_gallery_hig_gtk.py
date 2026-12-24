"""Exercise the Effect Library on GTK with the actual preview packs and a disposable config."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _bootstrap import SRC

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk
except (ImportError, ValueError):
    raise unittest.SkipTest("requires GTK 4 and libadwaita") from None

if not Gdk.Display.get_default():
    raise unittest.SkipTest("requires a GTK display")

import ctl
from effect_catalog import EFFECTS
from effect_library import select_effects
from settings import SettingsApplication, SettingsWindow


def settle(delay=220):
    loop = GLib.MainLoop()
    GLib.timeout_add(delay, loop.quit)
    loop.run()


def descendants(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from descendants(child)
        child = child.get_next_sibling()


def button(widget, label):
    return next(child for child in descendants(widget)
                if isinstance(child, Gtk.Button) and child.get_label() == label)


class GalleryHarness:
    """Shared GTK setup; not a TestCase so subclasses can use their own app id."""

    application_id = "org.example.AsciiSaverGalleryTest"

    @classmethod
    def setUpClass(cls):
        Adw.init()
        cls.app = SettingsApplication()
        cls.app.set_application_id(cls.application_id)
        cls.app.set_flags(Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register()

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="ascii-gallery-test-")))
        (folder / "effects").symlink_to(SRC.parent / "preview-packs", target_is_directory=True)
        (folder / "logo.txt").write_text("ASCII\nSAVER\n", encoding="utf-8")
        self.config = folder / "config.json"
        self.initial = {"exclude_effects": ["bouncyballs", "futureeffect"],
                        "effect_preview_mode": "window", "future_field": {"flag": True}}
        self.config.write_text(json.dumps(self.initial), encoding="utf-8")
        self.enterContext(patch.multiple(ctl, config_file=self.config, config_dir=folder, data_dir=folder))
        self.enterContext(patch.object(SettingsWindow, "_check_updates_in_background", return_value=False))
        self.enterContext(patch.object(SettingsWindow, "_refresh_status", return_value=True))
        self.win = self.app._ensure_window()
        self.addCleanup(self.win.close)
        self.win.set_default_size(840, 650)
        self.win.show_section("library")
        settle()


class GalleryHigTests(GalleryHarness, unittest.TestCase):

    def visible_effects(self):
        return [name for name, card in self.win.effect_cells.items() if card.get_parent().get_child_visible()]

    def test_search_filters_and_empty_state_keep_card_selection(self):
        win = self.win
        rain = win.effect_cells["rain"]
        win.effect_switches["rain"].set_active(False)
        self.assertTrue(win.library_unsaved_banner.get_reveal_child())
        win.library_search.set_text("  RAIN  ")
        settle()
        self.assertEqual(self.visible_effects(), ["rain"])
        self.assertIs(win.effect_cells["rain"], rain)
        self.assertTrue(win.library_count.get_visible())
        win.library_duration.set_selected(1)
        win.library_intensity.set_selected(2)
        self.assertEqual(self.visible_effects(), select_effects(EFFECTS, "rain", "short", "moderate"))
        win.library_reset_filters.emit("clicked")
        self.assertEqual(self.visible_effects(), ["rain"])
        self.assertEqual(win.library_search.get_text(), "  RAIN  ")
        win.library_search.set_text("no such effect")
        settle()
        self.assertEqual(win.gallery_stack.get_visible_child_name(), "empty")
        button(win.gallery_stack.get_visible_child(), "Clear Search and Filters").emit("clicked")
        settle()
        self.assertEqual(win.gallery_stack.get_visible_child_name(), "gallery")
        self.assertEqual(self.visible_effects(), EFFECTS)
        self.assertFalse(win.effect_switches["rain"].get_active())
        self.assertTrue(win.get_focus().is_ancestor(win.library_search))
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_scoped_save_and_discard_preserve_future_settings(self):
        win = self.win
        win.delay.set_value(win.delay.get_value() + 1)
        win.effect_switches["rain"].set_active(False)
        settle()
        self.assertFalse(win.changes_tray.get_mapped())
        button(win.library_unsaved_banner, "Save").emit("clicked")
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved["exclude_effects"], ["bouncyballs", "rain", "futureeffect"])
        self.assertEqual(saved["future_field"], self.initial["future_field"])
        self.assertEqual(saved["idle_delay"], ctl.load_config()["idle_delay"])
        self.assertNotEqual(saved["idle_delay"], win.delay.get_value())
        self.assertTrue(win._pending_changes)
        self.assertFalse(win.library_unsaved_banner.get_reveal_child())
        win.library_preview_mode.set_selected(1)
        self.assertEqual(win.effect_preview_mode.get_selected(), 1)
        win.effect_switches["rain"].set_active(True)
        button(win.library_unsaved_banner, "Discard").emit("clicked")
        self.assertFalse(win.effect_switches["rain"].get_active())
        self.assertEqual(win.library_preview_mode.get_selected(), 0)
        self.assertEqual(win.effect_preview_mode.get_selected(), 0)
        self.assertEqual(json.loads(self.config.read_text()), saved)
        win.sections.set_visible_child_name("general")
        settle()
        self.assertTrue(win.changes_tray.get_mapped())

    def test_preview_and_replay_do_not_enable_effects(self):
        win = self.win
        check = win.effect_switches["bouncyballs"]
        self.assertFalse(check.get_active())
        with patch("preferences_gallery.EffectPreviewWindow") as preview_window:
            preview = button(win.effect_cells["bouncyballs"], "Preview")
            self.assertTrue(preview.get_focusable())
            preview.emit("clicked")
            player = preview_window.return_value
            self.assertEqual(player.play.call_args.args[0], "bouncyballs")
            self.assertTrue(win.replay_preview_button.get_sensitive())
            win.replay_preview_button.emit("clicked")
            self.assertEqual(player.play.call_count, 2)
            self.assertFalse(check.get_active())
            self.assertFalse(win.library_unsaved_banner.get_reveal_child())
            win._effect_preview_window = None
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX fixture renderer")
    def test_inline_preview_starts_and_stops_a_child_at_narrow_width(self):
        win = self.win
        renderer = self.config.with_name("ttfx-fixture")
        renderer.write_text("#!/bin/sh\nprintf 'sample'\nexec sleep 10\n", encoding="utf-8")
        renderer.chmod(0o700)
        win.set_default_size(360 + 840 - win.library_page.get_width(),
                             580 + 650 - win.library_page.get_height())
        settle()
        with patch.object(ctl, "ttfx_binary", renderer):
            win.library_preview_mode.set_selected(1)
            button(win.effect_cells["beams"], "Preview").emit("clicked")
            settle(420)
        self.assertIsNotNone(win._effect_preview_pid, win.preview_title.get_text())
        self.assertTrue(win.live_preview_revealer.get_reveal_child())
        self.assertGreater(win.gallery_scroll.get_height(), 200)
        self.assertTrue(win.effect_switches["beams"].get_active())
        win._stop_effect_preview()
        self.assertIsNone(win._effect_preview_pid)
        self.assertFalse(win.live_preview_revealer.get_reveal_child())
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_reflow_and_viewport_limit_preview_packs(self):
        win = self.win
        # Exercise the viewport independently of the external renderer.
        win._pack_queue.close()
        win._preview_key = 'fixture'
        for name in EFFECTS:
            win._pack_ready('fixture', name, SRC.parent / 'preview-packs' / (name + '.aspr'))
        settle()
        cards = tuple(win.effect_cells.values())
        self.assertEqual(len(win.effect_previews), len(EFFECTS))
        first = cards[0]
        third = cards[2]
        self.assertAlmostEqual(first.compute_bounds(win.gallery_scroll)[1].get_y(),
                               third.compute_bounds(win.gallery_scroll)[1].get_y())
        horizontal_chrome = 840 - win.library_page.get_width()
        vertical_chrome = 650 - win.library_page.get_height()
        for width, height in ((360, 580), (840, 600)):
            win.set_default_size(width + horizontal_chrome, height + vertical_chrome)
            settle(420)
            self.assertEqual((win.library_page.get_width(), win.library_page.get_height()), (width, height))
            if width == 360:
                self.assertGreater(third.compute_bounds(win.gallery_scroll)[1].get_y(),
                                   first.compute_bounds(win.gallery_scroll)[1].get_y())
            active = [p for p in win.effect_previews.values() if p._active]
            self.assertGreater(len(active), 0)
            self.assertLess(len(active), len(EFFECTS))
            scroll = win.gallery_scroll.get_vadjustment()
            self.assertGreater(scroll.get_upper(), scroll.get_page_size())
            scroll.set_value(scroll.get_upper() - scroll.get_page_size())
            settle()
            self.assertTrue(win.effect_previews[EFFECTS[-1]]._active)
            self.assertFalse(win.effect_previews[EFFECTS[0]]._active)
            scroll.set_value(0)
            settle()
        win.sections.set_visible_child_name("general")
        settle()
        self.assertTrue(all(preview.get_paintable() is None for preview in win.effect_previews.values()))
