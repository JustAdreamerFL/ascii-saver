"""Exercise the full library -> persistent selection -> renderer path."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _bootstrap import SRC  # noqa: F401
import ctl
from artwork_selection import resolve_artwork_path, resolve_preview_artwork
from artwork_library_view import Adw, Gdk, Gtk
from preferences_actions import PreferenceActionsMixin
from preferences_controls import PreferenceControlsMixin
from test_artwork_editor_gtk import settle


class Host(PreferenceActionsMixin, PreferenceControlsMixin, Adw.Window):
    def _refresh_gallery_palette(self, *_args):
        pass

    def _request_artwork_previews(self, *_args):
        pass

    def _refresh_fit_warnings(self):
        pass

    def _set_notice(self, message, error=False):
        self.notice = (message, error)


@unittest.skipUnless(Gdk.Display.get_default(), "requires a GTK display")
class ArtworkFlowTests(unittest.TestCase):
    def setUp(self):
        Adw.init()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logo = self.root / "logo.txt"
        self.logo.write_text("original")
        self.ref = "artworks/waves.txt"
        self.art = self.root / self.ref
        self.art.parent.mkdir()
        self.art.write_text("~~~")
        self.file = self.root / "config.json"
        self.file.write_text(json.dumps({"future": 42, "monitor_artwork": {"away": "saved.txt"}}))
        self.enterContext(patch.object(ctl, "config_dir", self.root))
        self.enterContext(patch.object(ctl, "config_file", self.file))
        h = self.host = Host()
        h.monitor_labels = {"DP-1": "Studio", "DP-2": "Office"}
        h._monitor_connected = set(h.monitor_labels)
        h.monitor_artwork_entries = {k: Gtk.Entry() for k in h.monitor_labels}
        h.per_monitor = Adw.SwitchRow()
        h.sections = Adw.ViewStack()
        h.sections.add_named(Gtk.Box(), "home")
        h.set_content(h.sections)
        h.set_default_size(700, 640)
        h._make_artwork_page()
        h._open_artwork_library()
        self.lib = h.artwork_page
        self.addCleanup(h.destroy)
        settle()

    def test_artwork_is_a_main_page_with_direct_actions(self):
        self.assertIsInstance(self.lib, Adw.BreakpointBin)
        self.assertIs(self.host.sections.get_visible_child(), self.lib)
        self.assertIs(self.lib.get_root(), self.host)
        for width in (960, 700, 360):
            self.host.set_default_size(width, 630)
            settle()
            for b in (*self.lib.create_buttons, self.lib.apply_button, self.lib.open_button):
                self.assertTrue(b.get_mapped())
                ok, rect = b.compute_bounds(self.host)
                self.assertTrue(ok)
                self.assertLessEqual(rect.get_x() + rect.get_width(), width + 1)
        self.host.sections.set_visible_child_name("home")
        self.host._choose_monitor_artwork(None, "DP-1")
        self.assertEqual(self.host.sections.get_visible_child_name(), "artwork")
        self.assertEqual(self.lib._target, "DP-1")

    def test_display_background_inherits_until_edited_and_resets_live(self):
        from preferences_state import PreferenceStateMixin
        from helpers import new_config
        h = self.host
        h._loading_preferences = False
        h.palette_entries = []
        h._rgba_hex = PreferenceStateMixin._rgba_hex
        h._mark_dirty = unittest.mock.Mock()
        h.background = Gtk.ColorDialogButton.new(Gtk.ColorDialog())
        h._make_monitor_widgets()
        shared = next(iter(h.monitor_backgrounds.values()))[1]
        config = new_config()
        config["monitor_visuals"] = {"test-display": {"background": "#334455"}}
        h._create_monitor_widgets("test-display", "Test", config)
        row, custom, reset, _signal = h.monitor_backgrounds["test-display"]
        self.assertEqual(h._rgba_hex(custom), "#334455")
        rgb = Gdk.RGBA()
        rgb.parse("#FF0099")
        h.background.set_rgba(rgb)
        self.assertEqual(h._rgba_hex(shared), "#FF0099")
        self.assertEqual(h._rgba_hex(custom), "#334455")
        h._mark_dirty.assert_not_called()
        reset.emit("clicked")
        self.assertFalse(reset.get_sensitive())
        self.assertEqual(h._rgba_hex(custom), "#FF0099")
        self.assertIsNone(h._monitor_background_value("test-display"))
        rgb.parse("#777777")
        custom.set_rgba(rgb)
        self.assertEqual(h._monitor_background_value("test-display"), "#777777")
        self.assertEqual(h._rgba_hex(shared), "#FF0099")
        self.assertTrue(reset.get_sensitive())
        self.assertEqual(row.get_subtitle(), "#777777")
        self.assertEqual(h._mark_dirty.call_count, 2)

    def test_library_explains_only_the_affected_display(self):
        self.file.write_text(json.dumps({"per_monitor": True, "monitor_artwork": {"DP-2": self.ref}}))
        self.logo.write_text("\n       +---+  \n       | * |\n       +---+\n\n")
        self.lib.focus_target(None)
        self.assertFalse(self.lib.results.get_visible())
        self.assertFalse(self.lib.current.get_visible())
        self.assertIn("Studio", self.lib.usage.get_text())
        self.assertNotIn("Office", self.lib.usage.get_text())
        with patch("artwork_library_view.draw_fitted_artwork") as draw:
            self.lib._draw_fitted(None, None, 300, 240)
            self.assertEqual(draw.call_args.args[-1], "+---+\n| * |\n+---+")
        self.assertTrue(self.logo.read_text().startswith("\n       +"))
        self.select(self.ref)
        self.assertIn("Studio", self.lib.current.get_text())
        self.assertNotIn("logo.txt", self.lib.current.get_text())
        self.assertNotIn("Office", self.lib.current.get_text())

    def test_new_canvas_creates_nothing_until_save(self):
        self.lib.new_button.emit("clicked")
        draft = self.lib.draft
        self.addCleanup(draft.destroy)
        self.assertEqual(draft._text(), "")
        self.assertEqual(list(self.art.parent.iterdir()), [self.art])
        draft._commit_canvas_stroke("first")
        draft._save_shortcut()
        settle()
        self.assertIsNotNone(draft.get_visible_dialog())
        draft.new_name.set_text("waves")
        self.click_response(draft.get_visible_dialog(), "save")
        settle()
        self.assertEqual(draft.path.read_text(), "first")
        self.assertEqual(self.art.read_text(), "~~~")
        self.assertEqual(self.lib._selected_reference, "artworks/waves-2.txt")
        self.assertEqual(self.host._default_artwork_path(), self.logo)

    def select(self, ref):
        self.lib.listbox.select_row(next(row for row, item in self.lib._rows.items() if item.reference == ref))

    def test_select_does_not_apply_and_apply_does_not_replace_logo(self):
        self.assertEqual(self.lib._selected_reference, "logo.txt")
        before = self.file.read_bytes()
        self.select(self.ref)
        self.assertEqual(before, self.file.read_bytes())
        self.lib.apply_button.emit("clicked")
        config = ctl.load_config()
        self.assertEqual(resolve_artwork_path(config, "DP-1", self.root, self.logo), self.art)
        self.assertEqual(resolve_preview_artwork(config, self.root, self.logo), self.art)
        self.assertEqual(self.lib.preview.get_buffer().props.text, "~~~")
        self.assertEqual(self.logo.read_text(), "original")
        self.assertEqual(ctl.load_raw_config()["future"], 42)
        self.assertFalse(self.lib.apply_button.get_sensitive())
        self.art.write_text("new")
        self.assertEqual(self.host._default_artwork_path().read_text(), "new")
        self.art.unlink()
        self.assertEqual(resolve_artwork_path(config, "DP-1", self.root, self.logo), self.logo)

    def test_display_pick_confirm_and_return_to_default(self):
        self.host._choose_monitor_artwork(None, "DP-2")
        self.assertIs(self.host.artwork_page, self.lib)
        self.select(self.ref)
        self.lib.apply_button.emit("clicked")
        self.assertFalse(ctl.load_config()["per_monitor"])
        self.confirm()
        config = ctl.load_config()
        self.assertTrue(config["per_monitor"])
        self.assertEqual(resolve_artwork_path(config, "DP-1", self.root, self.logo), self.logo)
        self.assertEqual(resolve_artwork_path(config, "DP-2", self.root, self.logo), self.art)
        self.assertEqual(self.host.monitor_artwork_entries["DP-2"].get_text(), self.ref)
        self.assertIn("Office", self.lib.usage.get_text())
        self.lib.inherit_button.emit("clicked")
        self.assertEqual(ctl.load_raw_config()["monitor_artwork"], {"away": "saved.txt"})
        self.assertEqual(self.host.monitor_artwork_entries["DP-2"].get_text(), "")
        self.assertEqual(self.lib._selected_reference, "logo.txt")

    def test_import_clears_filter_but_does_not_activate(self):
        self.lib.search.set_text("nothing matches")
        self.lib._apply_filter()
        self.assertFalse(self.lib.apply_button.get_sensitive())
        source = self.root / "outside.txt"
        source.write_text("+--+")
        self.lib._import_path(source)
        self.assertEqual(self.lib._selected_reference, "artworks/outside.txt")
        self.assertEqual(self.lib.preview.get_buffer().get_char_count(), 4)
        self.assertEqual(self.host._default_artwork_path(), self.logo)

    def test_error_or_missing_file_never_claims_success(self):
        self.select(self.ref)
        self.file.write_text("broken")
        self.lib.apply_button.emit("clicked")
        self.assertEqual(self.file.read_text(), "broken")
        self.assertTrue(self.lib.apply_button.get_sensitive())
        self.file.write_text("{}")
        self.art.unlink()
        self.lib.apply_button.emit("clicked")
        self.assertEqual(self.file.read_text(), "{}")

    def confirm(self):
        dialog = self.host.get_visible_dialog()
        self.assertIsNotNone(dialog)
        settle()
        self.click_response(dialog, "apply")
        for _step in range(6):
            settle()
            if self.host.get_visible_dialog() is None:
                break
        self.assertIsNone(self.host.get_visible_dialog())

    def click_response(self, dialog, response):
        def buttons(widget):
            if isinstance(widget, Gtk.Button):
                yield widget
            for child in widget:
                yield from buttons(child)
        next(b for b in buttons(dialog) if b.get_label() == dialog.get_response_label(response)).emit("clicked")

    def test_apply_all_clears_only_connected_choices(self):
        ctl.update_config_values({"per_monitor": True,
                                  "monitor_artwork": {"DP-1": self.ref, "away": "saved.txt"}})
        self.lib.focus_target("", "logo.txt")
        self.lib.apply_button.emit("clicked")
        self.assertIn("DP-1", ctl.load_config()["monitor_artwork"])
        self.confirm()
        self.assertEqual(ctl.load_raw_config()["monitor_artwork"], {"away": "saved.txt"})
        self.assertEqual(self.lib._target, None)
        self.assertEqual(self.lib._active, {"DP-1": "logo.txt", "DP-2": "logo.txt"})

    def test_editor_and_library_keep_display_and_protect_draft(self):
        ctl.update_config_values({"per_monitor": True})
        self.lib.focus_target("DP-2", self.ref)
        self.lib.open_button.emit("clicked")
        editor = self.lib._opened_editors[self.ref]
        self.addCleanup(editor.destroy)
        editor._commit_canvas_stroke("draft")
        self.lib.apply_button.emit("clicked")
        self.assertNotIn("DP-2", ctl.load_config()["monitor_artwork"])
        editor._save_shortcut()
        editor._open_library()
        self.assertEqual(self.lib._target, "DP-2")
        self.assertEqual(self.lib._selected_reference, self.ref)
        self.lib.apply_button.emit("clicked")
        self.assertEqual(ctl.load_config()["monitor_artwork"]["DP-2"], self.ref)
        self.assertEqual(self.art.read_text(), "draft")

    def test_selection_revealed_after_adding_offscreen_file(self):
        for i in range(25):
            (self.art.parent / f"item-{i}.txt").write_text("item")
        self.host.set_default_size(390, 535)
        self.lib._show_added(self.ref)
        settle()
        settle()
        adj = self.lib.list_scroll.get_vadjustment()
        self.assertGreater(adj.get_value(), 0)
        valid, rect = self.lib.listbox.get_selected_row().compute_bounds(self.lib.listbox)
        self.assertTrue(valid)
        self.assertLessEqual(rect.get_y() + rect.get_height(), adj.get_value() + adj.get_page_size() + 1)
