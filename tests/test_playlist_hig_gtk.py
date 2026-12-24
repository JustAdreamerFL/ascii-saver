"""One Effect Library grid handles random playback and ordered playlists."""
import json
from unittest.mock import patch
import test_gallery_hig_gtk as gallery
from playlist_engine import Scheduler
from preferences_shell import PAGES


class LibraryPlaylistTests(gallery.unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gallery.Adw.init()
        cls.app = gallery.SettingsApplication()
        cls.app.set_application_id('org.example.AsciiSaverPlaylistsTest')
        cls.app.set_flags(gallery.Gio.ApplicationFlags.NON_UNIQUE)
        cls.app.register()
    setUp = gallery.GalleryHigTests.setUp

    def test_monitor_selection_uses_same_artwork_for_cards_and_large_preview(self):
        w = self.win
        root = self.config.parent
        (root / 'artworks').mkdir()
        for name in ('one', 'two'):
            (root / 'artworks' / (name + '.txt')).write_text(name, encoding='utf8')
        w.per_monitor.set_active(True)
        w._monitor_connected = {'A', 'B'}
        for key, name in (('A', 'one'), ('B', 'two')):
            w.monitor_artwork_entries[key] = gallery.Gtk.Entry(text='artworks/' + name + '.txt')
            w.monitor_labels[key] = key
        self.assertTrue(hasattr(w, 'preview_display'))
        w._refresh_artwork_previews()
        for index, name in enumerate(('one', 'two')):
            w.preview_display.set_selected(index)
            self.assertEqual(w._preview_artwork_path(w).stem, name)
            self.assertEqual(w._preview_sources[w._selected_display()].stem, name)
        w.per_monitor.set_active(False)
        w._refresh_artwork_previews()
        self.assertEqual(w._preview_artwork_path(w), root / 'logo.txt')

    def test_explicit_playlist_can_use_an_effect_disabled_in_random_mode(self):
        from effect_selection import select_effect
        w = self.win
        p = w.playlists
        p.add.emit('clicked')
        p.popover.popdown()
        p.name.set_text('Only balls')
        p.thumbnails['bouncyballs'].emit('clicked')
        p.solo.emit('clicked')
        w._save_library_changes()
        config = json.loads(self.config.read_text())
        self.assertIn('bouncyballs', config['exclude_effects'])
        effect = Scheduler(config['playlists']).next()
        self.assertEqual(select_effect(config, playlist_effect=effect), 'bouncyballs')

    def test_replacing_current_file_triggers_a_fresh_request(self):
        w = self.win
        with patch.object(w._pack_queue, 'request', return_value={}) as request:
            w._refresh_artwork_previews()
            gallery.settle(280)
            request.reset_mock()
            new = self.config.with_name('new.txt')
            new.write_text('different contents', encoding='utf8')
            new.replace(self.config.with_name('logo.txt'))
            gallery.settle(460)
            self.assertTrue(request.called)

    def test_select_solo_edit_and_reopen(self):
        w = self.win
        self.assertNotIn('playlist', [key for key, *_ in PAGES])
        p = w.playlists
        grid = w.library_grid
        p.selector.set_selected(2)
        self.assertIs(grid, w.library_grid)
        self.assertTrue(p.checks['beams'].get_active())
        self.assertFalse(p.checks['rain'].get_active())
        self.assertTrue(w.effect_switches['rain'].get_active())
        p.checks['rain'].set_active(True)
        p.solo.emit('clicked')
        self.assertTrue(w.library_unsaved_banner.get_reveal_child())
        self.assertEqual(json.loads(self.config.read_text()), self.initial)
        w._save_library_changes()
        saved = json.loads(self.config.read_text())
        self.assertTrue(saved['playlist_mode'])
        self.assertEqual([x['enabled'] for x in saved['playlists']], [False, True, False, False])
        sched = Scheduler(saved['playlists'], saved['exclude_effects'])
        self.assertEqual([sched.next() for _ in range(5)], ['decrypt', 'beams', 'rings', 'synthgrid', 'rain'])
        self.assertFalse(w.library_unsaved_banner.get_reveal_child())
        self.assertFalse(w._pending_changes)
        w.close()
        self.win = w = self.app._ensure_window()
        self.addCleanup(w.close)
        self.assertEqual(w.playlists.selector.get_selected(), 2)
        self.assertTrue(w.playlists.checks['rain'].get_active())

    def test_library_save_does_not_commit_unrelated_unsaved_preferences(self):
        w = self.win
        w.delay.set_value(w.delay.get_value() + 1)
        w.playlists.selector.set_selected(1)
        w.playlists.name.set_text('My mix')
        w._save_library_changes()
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved['playlists'][0]['name'], 'My mix')
        self.assertNotEqual(w.delay.get_value(), saved['idle_delay'])
        self.assertTrue(w._pending_changes)
        self.assertFalse(w.library_unsaved_banner.get_reveal_child())
        w._on_save(None)
        self.assertEqual(json.loads(self.config.read_text())['playlists'], saved['playlists'])

    def test_create_order_rename_and_discard(self):
        w = self.win
        p = w.playlists
        p.add.emit('clicked')
        p.name.set_text('My mix')
        p.checks['matrix'].set_active(True)
        p.checks['rain'].set_active(True)
        p.move_effect(1, -1)
        p.shuffle.set_active(True)
        self.assertEqual(p.current['effects'], ['rain', 'matrix'])
        self.assertEqual(p.current['order'], 'shuffle')
        self.assertEqual(p.current['name'], 'My mix')
        w._discard_library_changes()
        self.assertEqual(len(p.items), 4)
        self.assertFalse(w.library_unsaved_banner.get_reveal_child())
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_filter_preview_and_scope_switch_do_not_modify_the_draft(self):
        w = self.win
        p = w.playlists
        p.selector.set_selected(2)
        w.library_search.set_text('rain')
        gallery.settle()
        with patch('preferences_gallery.EffectPreviewWindow'):
            gallery.button(w.effect_cells['rain'], 'Preview').emit('clicked')
            w._effect_preview_window = None
        self.assertFalse(w.library_unsaved_banner.get_reveal_child())
        p.checks['rain'].set_active(True)
        p.selector.set_selected(0)
        p.selector.set_selected(2)
        self.assertTrue(p.checks['rain'].get_active())
        self.assertEqual(w.library_search.get_text(), 'rain')
        w._discard_library_changes()
        self.assertFalse(p.checks['rain'].get_active())
