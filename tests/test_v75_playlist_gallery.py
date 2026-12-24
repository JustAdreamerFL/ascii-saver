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

    def test_library_owns_the_only_gallery_and_filter_bar(self):
        view = read_source('preferences_gallery_view.py')
        self.assertIn('gallery_shell.set_content(self.gallery_stack)', view)
        self.assertIn('self.playlists.card(name, thumbnail_button)', view)
        self.assertNotIn('Gtk.SearchEntry', self.source)
        self.assertNotIn('Gtk.FlowBox', self.source)

    def test_library_and_playlist_commands_are_installed_together(self):
        installer = (ROOT / 'install.sh').read_text()
        for name in ('playlist_editor', 'artwork_preview_cache', 'artwork_preview_pack'):
            self.assertIn(f'"$py_src/{name}.py"', installer)


if __name__ == '__main__':
    unittest.main()
