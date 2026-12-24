"""V75: playlist editor uses a gallery-first layout and independent filters."""
from _bootstrap import SRC, read_source  # noqa: F401
import ast
from pathlib import Path
import unittest

from playlist_engine import EFFECTS
from playlist_gallery_model import visible_effects, selection_caption

ROOT = Path(__file__).resolve().parents[1]


class GalleryModelTests(unittest.TestCase):
    def test_search_is_casefolded_and_whitespace_trimmed(self):
        self.assertEqual(visible_effects(EFFECTS, query='  RaIN '), ['rain'])
        self.assertEqual(visible_effects(EFFECTS, query='unfindable effect'), [])
        self.assertEqual(visible_effects(EFFECTS, query=''), EFFECTS)

    def test_duration_and_intensity_compose_with_search(self):
        self.assertEqual(visible_effects(EFFECTS, query='w', duration='long',
                                         intensity='gentle'), ['waves'])
        self.assertEqual(visible_effects(EFFECTS, query='matrix', duration='short'), [])
        self.assertEqual(visible_effects(EFFECTS, intensity='energetic',
                                         duration='long'), ['matrix', 'orbittingvolley',
                                                            'rings', 'swarm', 'thunderstorm'])

    def test_filter_does_not_erase_hidden_playlist_selection(self):
        selected = ['matrix', 'rain', 'waves']
        original = selected[:]
        filtered = visible_effects(EFFECTS, query='rain')
        self.assertEqual(filtered, ['rain'])
        self.assertEqual(selection_caption(selected, EFFECTS, len(filtered)),
                         f'3 of {len(EFFECTS)} selected · 1 shown')
        self.assertEqual(selected, original)
        self.assertEqual(selection_caption(['rain', 'rain', 'made-up'], EFFECTS, 0),
                         f'1 of {len(EFFECTS)} selected · 0 shown')


class GalleryFirstUiContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (SRC / 'playlist_editor.py').read_text()
        cls.tree = ast.parse(cls.source)

    def test_spare_window_height_belongs_to_effect_gallery(self):
        s = self.source
        self.assertIn('self.gallery_stack = Gtk.Stack(vexpand=True)', s)
        self.assertIn('self.effect_scroller = Gtk.ScrolledWindow(child=self.effects_box', s)
        self.assertIn("self.gallery_stack.add_named(self.effect_scroller, 'gallery')", s)
        self.assertIn('body.append(self.gallery_stack)', s)
        self.assertIn('self.options_dialog = self._build_options()', s)
        self.assertIn('header.pack_end(self.options_button)', s)

    def test_gallery_search_empty_results_and_cards_use_single_hover_surface(self):
        s = self.source
        self.assertIn("self.search.connect('search-changed', self.refresh_effects)", s)
        self.assertIn("self.gallery_stack.add_named(empty, 'empty')", s)
        self.assertIn("'gallery' if matches else 'empty'", s)
        self.assertIn('row = Adw.ActionRow(title=effect', s)
        self.assertIn('activatable_widget=check', s)
        self.assertIn("check.connect('toggled', self.toggle_effect, effect)", s)
        self.assertIn('self.effects_box.append(row)', s)

    def test_sidebar_and_play_actions_retained(self):
        s = self.source
        self.assertIn('columns = Adw.NavigationSplitView(vexpand=True', s)
        self.assertIn('self.columns.set_show_content(True)', s)
        self.assertIn('self._play_effect, effect)', s)
        self.assertIn('toolbar.add_bottom_bar(self.draft_bar)', s)
        self.assertIn("self.discard_button.connect('clicked', self.discard)", s)
        self.assertIn("self.save_button.connect('clicked', self.save)", s)

    def test_new_filter_module_is_shipped(self):
        installer = (ROOT / 'install.sh').read_text()
        self.assertIn('"$py_src/playlist_gallery_model.py"', installer)
        self.assertIn('from playlist_gallery_model import visible_effects', self.source)


if __name__ == '__main__':
    unittest.main()
