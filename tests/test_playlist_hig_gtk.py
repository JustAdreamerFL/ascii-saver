"""Exercise the playlist draft through live GTK and libadwaita widgets."""
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from _bootstrap import SRC
from i18n import _

try:
    from playlist_editor import Adw, GLib, Gtk, PlaylistEditor, ctl
    from gi.repository import Gdk
except (ImportError, ValueError):
    Adw = None


def settle(ms=170):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


def descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from descendants(child)
        child = child.get_next_sibling()


@unittest.skipUnless(Adw is not None, 'requires GTK and libadwaita')
class PlaylistEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not Gtk.init_check() or Gdk.Display.get_default() is None:
            raise unittest.SkipTest('requires a GTK display')
        Adw.init()

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='ascii-playlist-test-')))
        self.path = folder / 'config.json'
        self.original = [
            dict(name='Morning', enabled=True, order='future-order',
                 effects=['beams', 'future-effect', 'beams', 'rain'], extra={'mode': 'future'}),
            dict(name='Night', enabled=False, order='sequential', effects=['matrix']),
        ]
        self.path.write_text(json.dumps({'playlists': self.original, 'future_key': ['untouched']}),
                             encoding='utf-8')
        (folder / 'logo.txt').write_text('ASCII SAVER\nPLAYLIST PREVIEW\n', encoding='utf-8')
        (folder / 'effects').mkdir()
        for effect in ('beams', 'rain', 'wipe'):
            shutil.copyfile(SRC.parent / 'preview-packs' / f'{effect}.aspr',
                            folder / 'effects' / f'{effect}.aspr')
        self.enterContext(patch.multiple(ctl, config_dir=folder, config_file=self.path,
                                         data_dir=folder, ttfx_binary=Path(os.environ.get(
                                             'ASCII_PLAYLIST_TEST_TTFX', folder / 'ttfx'))))
        self.host = SimpleNamespace(_reload_external_playlists=self._reload)
        self.reloaded = 0
        self.window = Adw.Window(decorated=False)
        self.addCleanup(self.window.destroy)
        self.page = PlaylistEditor(self.host)
        self.addCleanup(self.page.cleanup)
        self.window.set_content(self.page)

    def _reload(self):
        self.reloaded += 1

    def present(self, width=840, height=600):
        self.window.set_default_size(width, height)
        self.window.present()
        settle(320)
        # Adwaita counts the client-side shadow in the initial X11 request.
        size = self.page.get_width(), self.page.get_height()
        if size != (width, height):
            self.window.set_default_size(2 * width - size[0], 2 * height - size[1])
            settle(250)
        self.assertEqual((self.page.get_width(), self.page.get_height()), (width, height))

    def stored(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def test_move_effect_keeps_duplicate_and_future_data_until_explicit_save(self):
        self.present()
        self.page.effect_order.select_row(self.page.effect_order.get_row_at_index(2))
        self.page.effect_up.emit('clicked')
        self.assertEqual(self.page.items[0]['effects'], ['beams', 'beams', 'future-effect', 'rain'])
        self.assertEqual(self.page.effect_order.get_selected_row().get_index(), 1)
        self.page.name.set_text('Fresh morning')
        self.assertEqual(self.page.items[0]['order'], 'future-order')
        self.assertTrue(self.page.draft_bar.get_revealed())
        self.assertEqual(self.stored()['playlists'], self.original)
        self.page.save_button.emit('clicked')
        self.assertFalse(self.page.draft_bar.get_revealed())
        self.assertEqual(self.reloaded, 1)
        saved = self.stored()
        self.assertEqual(saved['playlists'][0], self.page.items[0])
        self.assertEqual(saved['playlists'][0]['extra'], {'mode': 'future'})
        self.assertEqual(saved['future_key'], ['untouched'])

    def test_narrow_selection_stays_on_sidebar_until_row_activated(self):
        self.present(360, 580)
        self.assertTrue(self.page.columns.get_collapsed())
        self.assertFalse(self.page.columns.get_show_content())
        row = self.page.chooser.get_row_at_index(1)
        self.page.chooser.select_row(row)
        self.assertFalse(self.page.columns.get_show_content())
        self.page.chooser.emit('row-activated', row)
        settle(300)
        self.assertTrue(self.page.columns.get_show_content())
        self.assertEqual(self.page.name.get_text(), 'Night')
        self.page.name.set_text('Late night')
        self.page.columns.set_show_content(False)
        settle(300)
        self.assertTrue(self.page.discard_button.get_mapped())
        self.page.discard_button.emit('clicked')
        self.assertFalse(self.page.draft_bar.get_revealed())
        self.assertEqual(self.page.name.get_text(), 'Night')
        self.assertEqual(self.stored()['playlists'], self.original)

    def test_options_edit_only_their_fields_and_reopen(self):
        self.present(360, 580)
        self.page.chooser.emit('row-activated', self.page.chooser.get_row_at_index(0))
        settle(320)
        self.assertTrue(self.page.options_button.get_mapped())
        self.page.options_button.emit('clicked')
        settle(320)
        self.assertTrue(self.page.shuffle.get_mapped())
        self.page.enabled.set_active(False)
        self.assertEqual(self.page.items[0]['order'], 'future-order')
        self.page.shuffle.set_active(True)
        self.assertEqual(self.page.items[0]['order'], 'shuffle')
        self.page.options_dialog.close()
        settle(320)
        self.page.options_button.emit('clicked')
        settle(320)
        self.assertTrue(self.page.shuffle.get_mapped())
        self.assertFalse(self.page.enabled.get_active())
        self.assertTrue(self.page.shuffle.get_active())
        self.page.options_dialog.close()
        self.assertEqual(self.stored()['playlists'], self.original)

    def test_effect_picker_filters_and_pauses_offscreen_previews(self):
        self.present(360, 580)
        self.page.chooser.emit('row-activated', self.page.chooser.get_row_at_index(0))
        settle(320)
        add = self.page.effects_group.get_header_suffix()
        add.emit('clicked')
        settle(320)
        self.assertTrue(self.page.search.get_mapped())
        previews = {row.get_title(): preview for row, preview in self.page.preview_entries}
        self.assertTrue(previews['beams']._active)
        self.assertFalse(previews['wipe']._active)
        adjust = self.page.effect_scroller.get_vadjustment()
        adjust.set_value(adjust.get_upper() - adjust.get_page_size())
        settle()
        self.assertFalse(previews['beams']._active)
        self.assertTrue(previews['wipe']._active)
        self.page.search.set_text('xyz-no-match')
        settle(320)
        self.assertEqual(self.page.gallery_stack.get_visible_child_name(), 'empty')
        self.assertFalse(any(preview._active for preview in previews.values()))
        self.assertFalse(self.page.draft_bar.get_revealed())
        self.page.search.set_text('matrix')
        settle(320)
        row = self.page.effects_box.get_row_at_index(0)
        self.assertEqual(row.get_title(), 'matrix')
        row.activate()
        self.assertEqual(self.page.items[0]['effects'], self.original[0]['effects'] + ['matrix'])
        self.page.effects_dialog.close()
        settle(320)
        self.assertFalse(self.page.preview_entries)
        self.assertEqual(self.stored()['playlists'], self.original)

    def test_preview_opens_from_picker_without_editing(self):
        self.present()
        self.page.effects_group.get_header_suffix().emit('clicked')
        settle(320)
        row = self.page.effects_box.get_row_at_index(0)
        button = next(widget for widget in descendants(row) if isinstance(widget, Gtk.Button)
                      and widget.get_icon_name() == 'media-playback-start-symbolic')
        button.emit('clicked')
        settle(240)
        preview = self.page.live_preview_window
        self.assertTrue(preview.get_mapped())
        self.assertEqual(preview._last_play[0], row.get_title())
        if ctl.ttfx_binary.is_file():
            self.assertIsNotNone(preview._terminal)
            finished = _('{effect} · Finished').format(effect=row.get_title())
            self.assertTrue(preview._pid or preview.title_label.get_text() == finished)
        self.assertEqual(self.page.items, self.original)
        self.assertFalse(self.page.draft_bar.get_revealed())
        preview.close()
        settle()
        self.assertIsNone(self.page.live_preview_window)
        self.assertTrue(self.page.search.get_mapped())
        self.page.effects_dialog.close()

    def test_reorder_playlists_and_remove_one_occurrence(self):
        self.present()
        self.assertFalse(self.page.playlist_up.get_sensitive())
        self.page.playlist_down.emit('clicked')
        self.assertEqual([item['name'] for item in self.page.items], ['Night', 'Morning'])
        self.assertEqual(self.page.chooser.get_selected_row().get_index(), 1)
        self.assertEqual(self.page.name.get_text(), 'Morning')
        self.page.effect_remove.emit('clicked')
        self.assertEqual(self.page.items[1]['effects'], ['future-effect', 'beams', 'rain'])
        self.page.discard_button.emit('clicked')
        self.assertEqual(self.page.items, self.original)

    def test_generator_replaces_the_draft_not_the_saved_file(self):
        self.present(360, 580)
        self.page._show_generator()
        settle(320)
        self.assertTrue(self.page.pattern.get_mapped())
        generate = next(widget for widget in descendants(self.page.generator_dialog)
                        if isinstance(widget, Adw.ActionRow) and widget.get_title() == _('Generate'))
        generate.activate()
        settle(320)
        self.assertFalse(generate.get_mapped())
        self.assertNotEqual(self.page.items, self.original)
        self.assertTrue(self.page.draft_bar.get_revealed())
        self.assertEqual(self.stored()['playlists'], self.original)
        self.page.discard_button.emit('clicked')
        self.assertEqual(self.page.items, self.original)
