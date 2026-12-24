"""Exercise the actual PyGObject overrides and the editor on a disposable file."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from _bootstrap import SRC  # noqa: F401
from artwork_editor import Adw, ArtworkEditor, Gdk, Gtk, mirror_selection, flip_selection
from gi.repository import GLib


def settle():
    loop = GLib.MainLoop()
    GLib.timeout_add(120, loop.quit)
    loop.run()


@unittest.skipUnless(Gdk.Display.get_default(), "requires a GTK display")
class ArtworkEditorTests(unittest.TestCase):
    def setUp(self):
        Adw.init()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "logo.txt"
        self.original = "ab\ncd\n"
        self.path.write_text(self.original, encoding="utf-8")
        self.parent = Adw.Window()
        self.addCleanup(self.parent.destroy)
        self.win = ArtworkEditor(self.parent, self.path)
        self.addCleanup(self.win.destroy)
        self.buf = self.win.editor.get_buffer()
        self.canvas = self.win.canvas_view
        self.win.present()
        settle()

    def test_drawn_glyph_stays_inside_last_cell_at_every_zoom(self):
        import cairo
        from artwork_canvas import ZOOM_LEVELS
        c = self.canvas
        c.show_grid = False
        c.hover = None
        c.keyboard_active = False
        self.win._commit_canvas_stroke(" " * 47 + "#")
        for zoom in ZOOM_LEVELS:
            with self.subTest(zoom=zoom):
                c.set_zoom(zoom)
                settle()
                scroll = c.get_hadjustment()
                scroll.set_value(scroll.get_upper() - scroll.get_page_size())
                cw, ch = c.cell_width, c.cell_height
                width, height = c.PAD * 2 + 48 * cw, c.PAD * 2 + ch
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
                c._draw(c.canvas, cairo.Context(surface), width, height)
                surface.flush()
                pixels = bytes(surface.get_data())
                background = pixels[:4]
                xs = [i // 4 % width for i in range(0, len(pixels), 4) if pixels[i:i+4] != background]
                self.assertTrue(xs)
                left = c.PAD + 47 * cw
                self.assertGreaterEqual(min(xs), left - 1)
                self.assertLessEqual(max(xs), left + cw)

    def test_fast_brush_reaches_edges_without_drawing_outside(self):
        c = self.canvas
        cw, ch = c.cell_width, c.cell_height
        self.win.canvas_ink.set_text("#")
        for start, offset, expected in (
                ((42, 17), (9, 0), {(x, 17) for x in range(42, 48)}),
                ((5, 3), (-9, 0), {(x, 3) for x in range(6)}),
                ((3, 5), (0, -9), {(3, y) for y in range(6)}),
                ((4, 12), (0, 9), {(4, y) for y in range(12, 18)})):
            with self.subTest(start=start):
                c._drag_begin(None, c.PAD + (start[0]+.5)*cw, c.PAD + (start[1]+.5)*ch)
                c._drag_end(None, offset[0]*cw, offset[1]*ch)
                lines = self.win._text().splitlines()
                painted = {(x, y) for y, row in enumerate(lines) for x, v in enumerate(row) if v == "#"}
                self.win._undo_edit()
                self.assertEqual(self.win._text(), self.original)
                self.assertEqual(painted, expected)

    def test_leave_and_reenter_does_not_smear_along_border(self):
        c = self.canvas
        cw, ch = c.cell_width, c.cell_height
        self.win.canvas_ink.set_text("#")
        c._drag_begin(None, c.PAD + 44.5*cw, c.PAD + 3.5*ch)
        c._drag_update(None, 8*cw, 0)
        c._drag_update(None, 8*cw, 5*ch)
        c._drag_end(None, 0, 5*ch)
        lines = self.win._text().splitlines()
        self.assertEqual(lines[3][44:], "####")
        self.assertEqual(lines[8][44:], "####")
        self.assertFalse(any(lines[4:8]))
        self.win.canvas_erase.set_active(True)
        c._drag_begin(None, c.PAD + 44.5*cw, c.PAD + 3.5*ch)
        c._drag_end(None, 8*cw, 0)
        self.assertEqual(self.win._text().splitlines()[3], " " * 48)

    def test_select_move_overlap_preview_cancel_and_undo(self):
        c = self.canvas
        self.win.canvas_select.set_active(True)
        cw, ch = c.cell_width, c.cell_height
        c._drag_begin(None, 17 + cw, 17 + ch)
        c._drag_end(None, -cw, -ch)
        self.assertEqual(c.selection, (0, 0, 2, 2))
        self.assertFalse(self.buf.get_can_undo())
        c._drag_begin(None, 17, 17)
        c._drag_update(None, cw, ch)
        self.assertEqual(self.win._text(), self.original)
        self.assertTrue(self.win.close_keys.emit("key-pressed", Gdk.KEY_Escape, 0, 0))
        c._drag_end(None, cw, ch)
        self.assertEqual(self.win._text(), self.original)
        c._drag_begin(None, 17, 17)
        c._drag_end(None, cw, ch)
        self.assertEqual(self.win._text(), "  \n ab\n cd\n")
        self.assertEqual(c.selection, (1, 1, 2, 2))
        self.assertEqual(self.path.read_text(), self.original)
        self.win._undo_edit()
        self.assertEqual(self.win._text(), self.original)
        self.assertIsNone(c.selection)
        self.win._redo_edit()
        self.assertEqual(self.win._text(), "  \n ab\n cd\n")

    def test_keyboard_selection_and_bounded_move(self):
        c = self.canvas
        self.win.canvas_select.set_active(True)
        c._key_pressed(None, Gdk.KEY_Down, 0, Gdk.ModifierType.SHIFT_MASK)
        self.assertEqual(c.selection, (0, 0, 1, 2))
        c._key_pressed(None, Gdk.KEY_Left, 0, 0)
        self.assertFalse(self.buf.get_can_undo())
        c._key_pressed(None, Gdk.KEY_Right, 0, 0)
        self.assertEqual(self.win._text(), " a\n c\n")
        self.assertEqual(c.selection, (1, 0, 1, 2))
        self.assertTrue(self.win.close_keys.emit("key-pressed", Gdk.KEY_Escape, 0, 0))
        self.assertIsNone(c.selection)
        self.win.canvas_erase.set_active(True)
        self.assertFalse(self.win.canvas_select.get_active())
        self.win._undo_edit()
        self.assertEqual(self.win._text(), self.original)

    def test_text_selection_actions_keep_selection_and_undo(self):
        self.win.editor_pages.set_visible_child_name("text")
        self.buf.select_range(*self.buf.get_bounds())
        self.win._paint_ink()
        self.assertEqual(self.win._text(), "@@\n@@\n")
        self.win._erase_ink()
        self.assertEqual(self.win._text(), "  \n  \n")
        self.win._undo_edit()
        self.win._undo_edit()
        self.assertEqual(self.win._text(), self.original)
        self.buf.select_range(*self.buf.get_bounds())
        self.win._transform_selection(mirror_selection)
        self.assertEqual(self.win._text(), "ba\ndc\n")
        self.win._transform_selection(flip_selection)
        self.assertEqual(self.win._text(), "dc\nba\n")
        self.assertEqual(self.path.read_text(), self.original)

    def test_template_is_one_undo_step_and_save_is_explicit(self):
        self.win._commit_canvas_stroke("draft")
        picker = Adw.Window()
        self.win._replace_with_template(SimpleNamespace(artwork="new"), picker)
        self.assertEqual(self.win._text(), "new")
        self.win._undo_edit()
        self.assertEqual(self.win._text(), "draft")
        self.win._undo_edit()
        self.assertEqual(self.win._text(), self.original)
        self.win._redo_edit()
        self.assertEqual(self.path.read_text(), self.original)
        self.win._save_shortcut()
        self.assertEqual(self.path.read_text(), "draft")
        self.assertFalse(self.win.save_button.get_sensitive())

    def test_escape_cancels_stroke_without_closing_or_committing(self):
        c = self.canvas
        c._drag_begin(None, 17, 17)
        c._drag_update(None, c.cell_width, 0)
        self.assertTrue(self.win.close_keys.emit("key-pressed", Gdk.KEY_Escape, 0, 0))
        c._drag_end(None, c.cell_width, 0)
        self.assertTrue(self.win.get_visible())
        self.assertEqual(self.win._text(), self.original)
        self.assertFalse(self.buf.get_can_undo())

    def test_discard_prompt_blocks_save_and_can_be_cancelled(self):
        self.win._commit_canvas_stroke("draft")
        self.win.close()
        settle()
        dialog = self.win.get_visible_dialog()
        self.assertIsNotNone(dialog)
        self.win._save_shortcut()
        self.assertEqual(self.path.read_text(), self.original)
        dialog.close()
        settle()
        self.assertTrue(self.win.get_visible())
        self.assertEqual(self.win._text(), "draft")

    def test_selected_eraser_works_with_space_and_mouse(self):
        self.win.canvas_erase.set_active(True)
        self.canvas._key_pressed(None, Gdk.KEY_space, 0, 0)
        self.assertEqual(self.win._text(), " b\ncd\n")
        self.win._undo_edit()
        self.canvas._drag_begin(None, 17, 17)
        self.canvas._drag_end(None, self.canvas.cell_width, 0)
        self.assertEqual(self.win._text(), "  \ncd\n")
        self.win._undo_edit()
        self.assertEqual(self.win._text(), self.original)

    def test_workspace_fits_at_default_size_and_history_is_reachable(self):
        c = self.canvas
        self.assertGreaterEqual(c.get_height(), 0.75 * self.win.get_height())
        self.assertGreaterEqual(c.get_height(), c.canvas.get_content_height())
        self.assertTrue(self.win.retouch_undo.get_mapped())
        self.assertTrue(self.win.retouch_redo.get_mapped())
        self.win._commit_canvas_stroke("changed")
        self.win.retouch_undo.emit("clicked")
        self.assertEqual(self.win._text(), self.original)
        self.assertTrue(c.canvas.has_focus() or self.win.get_focus() == c.canvas)
        self.win.set_default_size(420, 540)
        settle()
        self.assertLess(self.win.get_width(), 460)
        for control in (self.win.canvas_ink, self.win.canvas_zoom, self.win.canvas_workspace,
                        self.win.canvas_erase, self.win.canvas_select, self.win.canvas_grid, self.win.save_button):
            ok, rect = control.compute_bounds(self.win)
            self.assertTrue(ok and control.get_mapped())
            self.assertGreaterEqual(rect.get_x(), 0)
            self.assertLessEqual(rect.get_x() + rect.get_width(), self.win.get_width())

    def test_box_drawing_brush_and_mirror(self):
        self.win.canvas_erase.set_active(True)
        self.win.canvas_ink.set_text("█")
        self.assertFalse(self.win.canvas_erase.get_active())
        self.canvas._paint_keyboard_cell(erase=False)
        self.assertEqual(self.win._text(), "█b\ncd\n")
        self.assertEqual(mirror_selection("╭───╮\n│abc│\n╰───╯"), "╭───╮\n│cba│\n╰───╯")

    def test_zoom_preserves_scrolled_cell_after_allocation(self):
        c = self.canvas
        c.set_workspace(200, 100)
        settle()
        horizontal, vertical = c.get_hadjustment(), c.get_vadjustment()
        horizontal.set_value(16 + 95 * c.cell_width)
        vertical.set_value(16 + 65 * c.cell_height)
        # Trigger the zoom just after a frame, before GTK resizes the viewport.
        clock = c.get_frame_clock()
        def zoom(frame):
            frame.disconnect(handler)
            c.set_zoom(200)
        handler = clock.connect("after-paint", zoom)
        c.canvas.queue_draw()
        settle()
        self.assertAlmostEqual(horizontal.get_value(), 16 + 95 * c.cell_width, delta=1)
        self.assertAlmostEqual(vertical.get_value(), 16 + 65 * c.cell_height, delta=1)

    def test_library_returns_to_same_document_and_refreshes_on_save(self):
        self.win._commit_canvas_stroke("draft")
        self.win._open_library()
        library = self.win._library_window
        self.addCleanup(library.destroy)
        library.page._open_artwork()
        opened = [w for w in Gtk.Window.list_toplevels()
                  if isinstance(w, ArtworkEditor) and w.path == self.path]
        for extra in opened:
            if extra != self.win:
                self.addCleanup(extra.destroy)
        self.assertEqual(opened, [self.win])
        self.win._save_shortcut()
        preview = library.page.preview.get_buffer()
        self.assertEqual(preview.get_text(*preview.get_bounds(), False), "draft")

    def test_library_preview_reachable_in_small_window(self):
        self.win._open_library()
        library = self.win._library_window
        self.addCleanup(library.destroy)
        library.set_default_size(420, 540)
        settle()
        library.page.actual.set_active(True)
        settle()
        item = library.page.preview
        while item and not (isinstance(item, Gtk.ScrolledWindow) and item.get_child() != library.page.preview):
            item = item.get_parent()
        if item:
            adj = item.get_vadjustment()
            adj.set_value(adj.get_upper() - adj.get_page_size())
            settle()
        bounds = library.page.preview.compute_bounds(library)[1]
        self.assertLess(bounds.get_y(), library.get_height() - 70)
        self.assertLessEqual(bounds.get_y() + bounds.get_height(), library.get_height() + 1)

    def test_artwork_page_tracks_saved_file_and_protects_open_draft(self):
        from unittest.mock import patch
        import ctl
        from preferences_actions import PreferenceActionsMixin
        from preferences_controls import PreferenceControlsMixin

        class Settings(Adw.Window, PreferenceActionsMixin, PreferenceControlsMixin):
            def _request_artwork_previews(self, *_args):
                pass

            def _refresh_fit_warnings(self):
                pass

            def _set_notice(self, message, **kwargs):
                self.notice = message

        with patch.object(ctl, "config_dir", self.path.parent), patch.object(ctl, "data_dir", self.path.parent):
            parent = Settings()
            self.addCleanup(parent.destroy)
            parent.sections = Adw.ViewStack()
            parent.set_content(parent.sections)
            parent._make_artwork_page()
            parent.set_default_size(580, 400)
            parent.present()
            settle()
            self.win._commit_canvas_stroke("first save")
            self.win._save_shortcut()
            self.assertEqual(parent.artwork_page.preview.get_buffer().props.text, "first save")
            self.win._commit_canvas_stroke("unsaved draft")
            with self.assertRaises(OSError):
                parent._write_default_artwork("replacement")
            self.assertEqual(self.path.read_text(), "first save")
            self.assertEqual(self.win._text(), "unsaved draft")
