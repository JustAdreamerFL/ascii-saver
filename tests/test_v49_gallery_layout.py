"""Protect against V48's narrow-strip gallery regression without GTK access."""
from _bootstrap import SRC, read_source  # noqa: F401
from ui_sources import all_ui_source

from pathlib import Path
import ast
import unittest

ROOT = Path(__file__).resolve().parent.parent


class GalleryLayoutTests(unittest.TestCase):
    def test_library_has_genuine_expanding_scroll_region(self):
        s = all_ui_source()
        self.assertIn('gallery_scroll = Gtk.ScrolledWindow(vexpand=True)', s)
        self.assertIn('gallery_shell.add_top_bar(header_clamp)', s)
        self.assertIn('gallery_shell.set_content(self.gallery_stack)', s)
        self.assertIn('gallery_shell.add_bottom_bar(self._make_library_live_preview())', s)
        self.assertIn('gallery_scroll.set_child(Adw.Clamp(', s)
        self.assertIn('child=effect_grid))', s)

    def test_live_preview_is_bounded_and_uses_scrolled_window_child(self):
        s = all_ui_source()
        self.assertIn('max_content_height=280', s)
        self.assertIn('compact.add_setter(self.preview_area, "min-content-height", 96)', s)
        self.assertIn('self.preview_area.set_child(host)', s)
        self.assertIn('self.preview_area.set_child(None)', s)
        self.assertNotIn('self.preview_area.append(terminal)', s)

    def test_playlist_thumbnail_click_toggles_and_play_is_separate(self):
        s = read_source('preferences_gallery_view.py')
        self.assertIn('self.playlists.checks[_button.effect_name]', s)
        self.assertIn('preview.connect("clicked", self._preview_effect, name)', s)
        self.assertIn('thumbnail_button.connect("clicked", self._toggle_gallery_thumbnail, check)', s)

    def test_preview_launcher_uses_vte_keyword_arguments_and_installs(self):
        source = (SRC / 'effect_preview_window.py').read_text()
        tree = ast.parse(source)
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "spawn_terminal"]
        self.assertEqual(1, len(calls))
        self.assertEqual([], calls[0].args)
        self.assertIn('timeout', {kw.arg for kw in calls[0].keywords})
        self.assertIn('cancellable', {kw.arg for kw in calls[0].keywords})
        install = (ROOT / 'install.sh').read_text()
        self.assertIn('"$py_src/effect_preview_window.py"', install)


if __name__ == '__main__':
    unittest.main()