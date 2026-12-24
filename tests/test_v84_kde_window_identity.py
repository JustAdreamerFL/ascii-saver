"""V84: source-level KDE taskbar identity and in-process editor lifecycle.

These checks do not assert that KWin has grouped the real Wayland windows.
"""
from __future__ import annotations
from _bootstrap import SRC, read_source  # noqa: F401

import ast
from pathlib import Path
import types
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


def source_method(filename, owner, name):
    tree = ast.parse(read_source(filename))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner)
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name)
    module = ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[]))
    scope = {}
    exec(compile(module, filename, 'exec'), scope)
    return scope[name]


class DummyEditor:
    created = []

    def __init__(self, app):
        self.app = app
        self.handlers = {}
        self.present_count = 0
        self.created.append(self)

    def connect(self, name, callback):
        self.handlers[name] = callback

    def present(self):
        self.present_count += 1


class WindowIdentityTests(unittest.TestCase):
    def test_library_and_playlist_are_pages_of_the_main_window(self):
        source = (SRC / 'preferences_gallery_view.py').read_text()
        self.assertIn('self.sections.add_titled(self.library_page, "library", "Effect Library")', source)
        self.assertNotIn('self.gallery_window = Adw.Window(', source)
        pages = (SRC / 'preferences_pages.py').read_text()
        self.assertIn('self.sections.add_titled(page, "playlist", "Playlist Editor")', pages)
        self.assertIn('class PlaylistEditor(Adw.BreakpointBin)', (SRC / 'playlist_editor.py').read_text())

    def test_playlist_editor_uses_main_application_id_and_no_process_spawn(self):
        action = (SRC / 'preferences_actions.py').read_text()
        self.assertIn('self.get_application().open_playlist_editor()', action)
        fn = source_method('preferences_actions.py', 'PreferenceActionsMixin', '_open_playlist_editor')
        app = types.SimpleNamespace(open_playlist_editor=Mock())
        fn(types.SimpleNamespace(get_application=lambda: app), None)
        app.open_playlist_editor.assert_called_once_with()
        source = (SRC / 'playlist_editor.py').read_text()
        self.assertIn("from settings import SettingsApplication", source)
        self.assertIn("'--playlist-editor'", source)
        self.assertNotIn('AsciiSaver.Playlists', source)
        self.assertIn('class PlaylistEditor(Adw.BreakpointBin)', source)
        settings = (SRC / 'settings.py').read_text()
        self.assertIn('application_id=settings_application_id()', settings)
        self.assertIn('from app_identity import APP_ID as APP_ID, settings_application_id', settings)
        self.assertIn('com.github.justadreamerfl.asciisaver', read_source('app_identity.py'))
        self.assertIn('com.github.justadreamerfl.asciisaver.desktop', (ROOT / 'install.sh').read_text())

    def test_open_editor_navigates_to_the_playlist_page(self):
        fn = source_method('application_actions.py', 'ApplicationActionsMixin', 'open_playlist_editor')
        app = types.SimpleNamespace(open_preferences=Mock())
        fn(app)
        app.open_preferences.assert_called_once_with('playlist')

    def test_playlist_save_reloads_only_saved_playlists(self):
        editor = (SRC / 'playlist_editor.py').read_text()
        self.assertIn("self.host._reload_external_playlists()", editor)
        state = (SRC / 'preferences_state.py').read_text()
        method = next(n for n in ast.parse(state).body
                      if isinstance(n, ast.ClassDef) and n.name == 'PreferenceStateMixin')
        reload_fn = next(n for n in method.body
                         if isinstance(n, ast.FunctionDef) and n.name == '_reload_external_playlists')
        snippet = ast.unparse(reload_fn)
        self.assertNotIn('_load_preferences(', snippet)
        self.assertIn('ctl.load_raw_config', snippet)

    def test_editor_cleanup_releases_preview_pty_and_thumbnail_timers(self):
        fn = source_method('playlist_editor.py', 'PlaylistEditor', 'cleanup')
        active = types.SimpleNamespace(close=Mock())
        previews = [types.SimpleNamespace(release=Mock()) for _ in range(3)]
        editor = types.SimpleNamespace(_closed=False, live_preview_window=active,
                                       preview_entries=[(object(), p) for p in previews])
        release = source_method('playlist_editor.py', 'PlaylistEditor', '_release_previews')
        editor._release_previews = lambda: release(editor)
        fn(editor)
        self.assertTrue(editor._closed)
        self.assertIsNone(editor.live_preview_window)
        active.close.assert_called_once_with()
        self.assertEqual(editor.preview_entries, [])
        for preview in previews:
            preview.release.assert_called_once_with()
        editor.live_preview_window = None
        fn(editor)

    def test_stale_queued_thumbnail_refresh_is_ignored_after_close(self):
        fn = source_method('playlist_editor.py', 'PlaylistEditor', '_sync_effect_previews')
        fn.__globals__['GLib'] = types.SimpleNamespace(SOURCE_REMOVE=False)
        # The early return must happen before any GTK APIs are touched.
        self.assertIs(fn(types.SimpleNamespace(_closed=True)), False)

    def test_version_is_dated_and_explicitly_unverified(self):
        self.assertGreaterEqual(tuple(map(int, (ROOT / 'VERSION').read_text().strip().split('.'))), (0, 84, 0))
        notes = (ROOT / 'docs/releases/RELEASE-V84.md').read_text()
        self.assertIn('KDE Wayland', notes)
        self.assertIn('not verified', notes)
        self.assertIn('## 0.84.0 (experimental) - 2026-11-07', (ROOT / 'CHANGELOG.md').read_text())


if __name__ == '__main__':
    unittest.main()
