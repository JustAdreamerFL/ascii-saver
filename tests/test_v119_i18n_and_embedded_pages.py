"""Embedded library/playlist pages and the Slovak gettext catalog."""
from __future__ import annotations

import ast
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from _bootstrap import ROOT, SRC, read_source

POT = ROOT / 'po' / 'ascii-saver.pot'
SK_PO = ROOT / 'po' / 'sk.po'
MO = SRC / 'locale' / 'sk' / 'LC_MESSAGES' / 'ascii-saver.mo'


def parse_catalog(path):
    """Return {msgid: msgstr} for a PO/POT file, without needing gettext."""
    entries = {}
    msgid = []
    msgstr = []
    field = None
    for line in path.read_text(encoding='utf-8').splitlines() + ['']:
        if not line.strip():
            key = ''.join(msgid)
            if key:
                entries[key] = ''.join(msgstr)
            msgid, msgstr, field = [], [], None
            continue
        if line.startswith('#'):
            continue
        if line.startswith('msgid '):
            field = msgid
            field.append(ast.literal_eval(line[len('msgid '):]))
        elif line.startswith('msgstr '):
            field = msgstr
            field.append(ast.literal_eval(line[len('msgstr '):]))
        elif line.startswith('"') and field is not None:
            field.append(ast.literal_eval(line))
    return entries


class EmbeddedPagesTests(unittest.TestCase):
    def test_pages_order_has_library_and_playlist_and_no_preview(self):
        source = read_source('preferences_shell.py')
        tree = ast.parse(source)
        pages = next(node for node in tree.body
                     if isinstance(node, ast.Assign)
                     and any(getattr(t, 'id', '') == 'PAGES' for t in node.targets))
        names = [element.elts[0].value for element in pages.value.elts]
        self.assertEqual(names, ['home', 'general', 'appearance', 'displays',
                                 'animations', 'library', 'playlist', 'tools'])
        self.assertNotIn('preview', names)
        self.assertLess(names.index('library'), names.index('playlist'))

    def test_library_and_playlist_share_the_main_window(self):
        view = read_source('preferences_gallery_view.py')
        self.assertIn('self.library_page = Adw.BreakpointBin()', view)
        self.assertIn('self.sections.add_titled(self.library_page, "library", "Effect Library")', view)
        pages = read_source('preferences_pages.py')
        self.assertIn('self.sections.add_titled(page, "playlist", "Playlist Editor")', pages)
        editor = read_source('playlist_editor.py')
        self.assertIn('class PlaylistEditor(Adw.BreakpointBin)', editor)
        self.assertNotIn('Adw.ApplicationWindow', editor)

    def test_appearance_page_builds_the_artwork_changer(self):
        controls = read_source('preferences_controls.py')
        pages = read_source('preferences_pages.py')
        self.assertIn('def _make_artwork_changer', controls)
        self.assertIn('self._make_artwork_changer()', pages)
        for action in ('_choose_default_artwork', '_open_artwork_library',
                       '_edit_default_artwork', '_reset_default_artwork'):
            self.assertIn(action, controls)
        actions = read_source('preferences_actions.py')
        for method in ('_choose_default_artwork', '_open_artwork_library',
                       '_edit_default_artwork', '_reset_default_artwork',
                       '_refresh_artwork_preview'):
            self.assertIn(f'def {method}', actions)


class CatalogTests(unittest.TestCase):
    def test_every_extracted_string_has_a_slovak_translation(self):
        template = parse_catalog(POT)
        translations = parse_catalog(SK_PO)
        self.assertGreater(len(template), 400)
        missing = sorted(set(template) - set(translations))
        self.assertEqual(missing, [])
        empty = sorted(msgid for msgid, msgstr in translations.items() if not msgstr)
        self.assertEqual(empty, [])

    def test_catalog_has_no_stale_entries(self):
        template = set(parse_catalog(POT))
        stale = sorted(set(parse_catalog(SK_PO)) - template)
        self.assertEqual(stale, [])

    def test_compiled_catalog_matches_the_po_file(self):
        self.assertTrue(MO.is_file(), MO)
        if not shutil.which('msgfmt'):
            self.skipTest('msgfmt is not installed')
        import subprocess
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            fresh = Path(directory) / 'fresh.mo'
            subprocess.run(['msgfmt', '--check', '--check-format', '-o', str(fresh), str(SK_PO)],
                           check=True, capture_output=True)
            self.assertEqual(fresh.read_bytes(), MO.read_bytes(),
                             'run scripts/build-locales.sh after editing po/sk.po')

    def test_language_setting_translates_and_restores(self):
        import i18n
        original = i18n.current_language()
        try:
            i18n.load_language('sk')
            self.assertEqual(i18n._('Save'), 'Uložiť')
            self.assertEqual(i18n.N_('Save'), 'Save')
            i18n.load_language('en')
            self.assertEqual(i18n._('Save'), 'Save')
        finally:
            i18n.load_language(original)
        self.assertIn('sk', i18n.LANGUAGE_CHOICES)

    def test_preferences_expose_the_language_choice(self):
        controls = read_source('preferences_controls.py')
        self.assertIn('Gtk.DropDown.new_from_strings(language_labels())', controls)
        # The selector lives on the Home page, not in a playback settings tab.
        self.assertIn('"Interface language"', read_source('main_view.py'))
        self.assertNotIn('"Interface language"', read_source('preferences_pages.py'))


class LanguagePersistenceTests(unittest.TestCase):
    """The saved language must survive a restart, not only the dropdown."""

    def _config(self, directory, value):
        path = Path(directory) / 'config.json'
        path.write_text(json.dumps({'language': value}), encoding='utf-8')
        return path

    def test_saved_language_is_loaded_back(self):
        from helpers import load_config
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(load_config(self._config(directory, 'sk'))['language'], 'sk')

    def test_unknown_language_falls_back_to_system(self):
        from helpers import load_config
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(load_config(self._config(directory, 'klingon'))['language'], 'system')

    def test_renderer_and_settings_read_the_saved_language(self):
        load_saved = 'load_language(load_config(ctl.config_file).get("language"))'
        self.assertIn(load_saved, read_source('app.py'))
        self.assertIn(load_saved, read_source('settings.py'))


def own_scope_nodes(node):
    """Descendants in this scope, not in a nested function or comprehension."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda,
                              ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        yield child
        yield from own_scope_nodes(child)


class TranslationShadowingTests(unittest.TestCase):
    def test_no_function_shadows_the_translation_helper(self):
        """A local `_` (loop or unpack target) hides _() for the whole scope."""
        offenders = []
        for path in sorted(SRC.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                bound = called = False
                for child in own_scope_nodes(node):
                    if (isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                            and child.func.id == '_'):
                        called = True
                    elif isinstance(child, ast.Name) and child.id == '_' \
                            and isinstance(child.ctx, ast.Store):
                        bound = True
                if bound and called:
                    offenders.append(f'{path.name}:{node.name}')
        self.assertEqual(offenders, [])


if __name__ == '__main__':
    unittest.main()
