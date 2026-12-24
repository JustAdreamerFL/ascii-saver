"""Exercise the converter with a real decoded image and disposable projects."""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from _bootstrap import SRC  # noqa: F401
from artwork_library_view import ArtworkLibraryWindow
from photo_ascii_view import PhotoAsciiWindow, Adw, Gdk, GdkPixbuf, GLib
from photo_ascii import PhotoSettings, AVAILABLE_RAMPS
from photo_project import load_photo_project
from test_artwork_editor_gtk import settle


@unittest.skipUnless(Gdk.Display.get_default(), "requires a GTK display")
class PhotoDialogTests(unittest.TestCase):
    def setUp(self):
        Adw.init()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        pixels = bytes(v for y in range(64) for x in range(80) for v in (x * 3, y * 4, x + y, 255))
        pix = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(pixels), GdkPixbuf.Colorspace.RGB,
                                               True, 8, 80, 64, 320)
        self.source = self.root / "Gradient.png"
        pix.savev(str(self.source), "png", [], [])
        self.host = Adw.Window()
        self.addCleanup(self.host.destroy)
        self.result = []
        self.win = PhotoAsciiWindow(self.host, self.root, lambda text, win: self.result.append(text))
        self.addCleanup(self.win.destroy)

    def load(self, window=None):
        w = window or self.win
        w._image_chosen(SimpleNamespace(open_finish=lambda result: SimpleNamespace(
            get_path=lambda: str(self.source))), None)

    def test_new_photo_preserves_all_edges_and_crop_remains_opt_in(self):
        for width, height in ((1800, 300), (300, 1800)):
            with self.subTest(width=width, height=height):
                pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
                pix.fill(0xffffffff)
                for x in (0, width - width // 5):
                    for y in (0, height - height // 5):
                        pix.new_subpixbuf(x, y, width // 5, height // 5).fill(0x000000ff)
                pix.savev(str(self.source), 'png', [], [])
                self.load()
                rows = [row for row in self.win._artwork.splitlines() if row.strip()]
                self.assertTrue(rows, 'all four corner markers were lost')
                for row in (rows[0], rows[-1]):
                    self.assertIn('@', row[:len(row) // 2])
                    self.assertIn('@', row[len(row) // 2:])
                self.assertEqual(self.win._settings().fit, 'fit')
                self.win.fit.set_selected(1)
                settle()
                self.assertEqual(self.win._settings().fit, 'crop')
                self.assertFalse(self.win._artwork.strip())
                self.win.fit.set_selected(0)
                settle()

    def test_neutral_first_conversion_matches_classic_preset(self):
        self.load()
        self.assertEqual(self.win._settings(), PhotoSettings())
        self.assertGreater(len(set(self.win._artwork.strip())), 4)
        self.assertTrue(self.win.alpha_background.get_sensitive())

    def test_personal_preset_matching_builtin_keeps_identity_and_can_be_removed(self):
        from gi.repository import Gtk
        from photo_presets import list_presets
        w = self.win
        w.present()
        self.load()
        w.look.set_selected(5)
        blueprint = w._settings()
        for name in ("Twin A", "Twin B"):
            w.preset_name.set_text(name)
            w.save_preset_button.emit("clicked")
        w.look.set_selected(1)
        index = next(i for i, p in enumerate(w._presets) if p.name == "Twin A")
        w.look.set_selected(index)
        settle()
        self.assertEqual(w._settings(), blueprint)
        self.assertEqual(w._selected_preset().name, "Twin A")
        self.assertTrue(w.delete_preset_button.is_sensitive())
        w.delete_preset_button.emit("clicked")
        settle()
        dialog = w.get_visible_dialog()
        self.assertIsNotNone(dialog)
        def buttons(widget):
            if isinstance(widget, Gtk.Button):
                yield widget
            for child in widget:
                yield from buttons(child)
        next(b for b in buttons(dialog) if b.get_label() == dialog.get_response_label("remove")).emit("clicked")
        settle()
        self.assertEqual([p.name for p in list_presets(self.root)[0] if not p.builtin], ["Twin B"])
        self.assertEqual(w._settings(), blueprint)
        self.assertTrue(w._selected_preset().builtin)
        self.assertFalse(w.delete_preset_button.is_sensitive())

    def test_preset_selection_is_live_and_reset_restores_original_settings(self):
        self.load()
        original = self.win._artwork
        self.win.source_toggle.set_active(True)
        self.assertEqual(self.win.views.get_visible_child_name(), "photo")
        self.win.look.set_selected(1)
        self.assertEqual(self.win.views.get_visible_child_name(), "fit")
        self.assertEqual(self.win._settings(), self.win._presets[1].settings)
        self.assertNotEqual(original, self.win._artwork)
        self.win._reset_settings()
        self.assertEqual(original, self.win._artwork)

    def test_output_is_current_and_invalid_or_blank_previews_cannot_replace_text(self):
        self.load()
        self.win.columns.set_value(88)
        self.win._use_in_editor()
        self.assertEqual(len(self.result[-1].splitlines()[0]), 88)
        self.win.ramp.set_selected(AVAILABLE_RAMPS.index("Custom"))
        self.win.custom_ramp.set_text("##")
        self.win._use_in_editor()
        self.assertFalse(self.win.save_new_button.get_sensitive())
        self.win.ramp.set_selected(0)
        self.win.brightness.set_value(100)
        self.win._use_in_editor()
        self.assertEqual(len(self.result), 1)
        self.assertFalse(self.win.use_button.get_sensitive())

    def test_preview_and_save_remain_visible_when_scrolling(self):
        w = self.win
        w.present()
        settle()
        self.assertFalse(w.save_new_button.get_mapped())
        self.load()
        w.advanced.set_expanded(True)
        for width, height in ((1040, 670), (390, 550)):
            w.set_default_size(width, height)
            settle()
            settle()
            if width > 800:
                self.assertGreaterEqual(w.controls.get_width(), 360)
            scroll = w.controls.get_vadjustment()
            scroll.set_value(scroll.get_upper() - scroll.get_page_size())
            settle()
            self.assertGreater(scroll.get_value(), 0)
            for widget in (w.fit_preview, w.save_new_button, w.art_name):
                self.assertTrue(widget.get_mapped())
                ok, box = widget.compute_bounds(w)
                self.assertTrue(ok)
                self.assertGreaterEqual(box.get_y(), 0)
                self.assertLessEqual(box.get_y() + box.get_height(), w.get_height() + 1)
                self.assertLessEqual(box.get_x() + box.get_width(), w.get_width() + 1)

    def test_library_photo_save_reopen_and_variant_preserve_original(self):
        window = ArtworkLibraryWindow(self.host, self.root)
        self.addCleanup(window.destroy)
        window.present()
        lib = window.page
        lib._add_photo()
        w = lib._photo_window
        self.addCleanup(w.destroy)
        self.assertFalse(w.use_button.get_visible())
        before = self.source.read_bytes()
        self.load(w)
        w.columns.set_value(86)
        w.save_new_button.emit("clicked")
        settle()
        self.assertEqual(lib._selected_reference, "artworks/gradient.txt")
        self.assertTrue(lib.reopen_button.get_visible())
        project = load_photo_project(self.root, lib._selected_reference)
        self.assertEqual(project.settings.columns, 86)
        self.assertEqual(project.source_path.read_bytes(), before)
        self.assertFalse((self.root / "config.json").exists())
        path = self.root / lib._selected_reference
        path.write_text("manual edits")
        lib.reopen_button.emit("clicked")
        variant = lib._photo_window
        self.addCleanup(variant.destroy)
        self.assertEqual(variant._settings(), project.settings)
        variant.contrast.set_value(155)
        variant.save_new_button.emit("clicked")
        self.assertNotEqual(lib._selected_reference, "artworks/gradient.txt")
        self.assertEqual(path.read_text(), "manual edits")
        self.assertEqual(self.source.read_bytes(), before)
