#!/usr/bin/env python3
"""GTK4 editor for ordered ttfx playlists. Saves only on explicit Save."""
import os
import sys
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk

import ctl
from animated_preview import AnimatedPreview
from adwaita_ui import center_string_dropdown
from auto_playlists import PATTERNS, generate
from edit_state import EditBaseline
from effect_metadata import effect_caption
from effect_preview_window import EffectPreviewWindow
from helpers import load_config
from i18n import _, N_
from measured_playlists import generate_from_measurements
from palette_engine import palette_color_for_round
from playlist_engine import DEFAULT_PLAYLISTS, EFFECTS, validate_preserving
from playlist_gallery_model import visible_effects


DURATION_KEYS = ('any', 'short', 'medium', 'long')
DURATION_LABELS = (N_('Any duration'), N_('Short'), N_('Medium'), N_('Long'))
INTENSITY_KEYS = ('any', 'gentle', 'moderate', 'energetic')
INTENSITY_LABELS = (N_('Any intensity'), N_('Gentle'), N_('Moderate'), N_('Energetic'))


def _icon_button(icon, label, callback, *args):
    button = Gtk.Button(icon_name=icon, tooltip_text=label, valign=Gtk.Align.CENTER)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    button.connect('clicked', callback, *args)
    return button


def _remove_rows(box):
    while row := box.get_row_at_index(0):
        box.remove(row)


class PlaylistEditor(Adw.BreakpointBin):
    """Ordered-playlist editor embedded as a page of the main window."""

    def __init__(self, host):
        super().__init__(width_request=320, height_request=320)
        self.host = host
        raw = load_config(ctl.config_file)
        self.thumbnail_foreground = palette_color_for_round(raw, None, 0)
        self.thumbnail_background = raw.get('background', '#000000')
        # Read the file as written so future effects and fields survive editing.
        raw_playlists = ctl.load_raw_config().get('playlists')
        source = raw_playlists if isinstance(raw_playlists, list) and raw_playlists else raw.get('playlists')
        self.items = [dict(p, effects=list(p['effects'])) for p in (source or DEFAULT_PLAYLISTS)]
        self._playlist_baseline = EditBaseline(self.items)
        self.current = 0
        self.loading = False
        self._closed = False
        self._filter_update_suspended = False
        self._notice = None
        self.live_preview_window = None
        self.preview_entries = []

        self.columns = Adw.NavigationSplitView(vexpand=True, show_content=False,
                                                min_sidebar_width=190, max_sidebar_width=250)
        self.columns.set_sidebar(self._build_sidebar())
        self.columns.set_content(self._build_detail())
        self.options_dialog = self._build_options()
        self.effects_dialog = self._build_effect_picker()
        self.generator_dialog = self._build_generator()

        self.draft_bar = Gtk.ActionBar(revealed=False)
        self.draft_bar.pack_start(Gtk.Label(label=_('Unsaved Changes'), css_classes=['dim-label']))
        self.save_button = Gtk.Button(label=_('Save'), tooltip_text=_('Save Playlists (Ctrl+S)'),
                                      css_classes=['suggested-action'])
        self.save_button.connect('clicked', self.save)
        self.draft_bar.pack_end(self.save_button)
        self.discard_button = Gtk.Button(label=_('Discard'))
        self.discard_button.connect('clicked', self.discard)
        self.draft_bar.pack_end(self.discard_button)
        toolbar = Adw.ToolbarView(content=self.columns)
        toolbar.add_bottom_bar(self.draft_bar)
        self.toast_overlay = Adw.ToastOverlay(child=toolbar)
        self.set_child(self.toast_overlay)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 620sp'))
        narrow.add_setter(self.columns, 'collapsed', True)
        self.add_breakpoint(narrow)
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string('<Control>s'),
                                          Gtk.CallbackAction.new(self._shortcut_save)))
        self.add_controller(keys)
        self.populate()
        self._mark_playlist_dirty()

    def _build_sidebar(self):
        self.chooser = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                   css_classes=['navigation-sidebar'])
        self.chooser.connect('row-selected', self.select)
        self.chooser.connect('row-activated', self._open_playlist)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.chooser)
        header = Adw.HeaderBar()
        self.playlist_add = _icon_button('list-add-symbolic', _('Add Playlist'), self.add)
        header.pack_start(self.playlist_add)
        generate_button = _icon_button('document-new-symbolic', _('Generate Playlists…'),
                                       self._show_generator)
        header.pack_end(generate_button)
        actions = Gtk.ActionBar()
        self.playlist_up = _icon_button('go-up-symbolic', _('Move Playlist Up'), lambda *_: self.move(-1))
        self.playlist_down = _icon_button('go-down-symbolic', _('Move Playlist Down'), lambda *_: self.move(1))
        self.playlist_remove = _icon_button('user-trash-symbolic', _('Remove Playlist'), self.remove)
        actions.pack_start(self.playlist_up)
        actions.pack_start(self.playlist_down)
        actions.pack_end(self.playlist_remove)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(header)
        toolbar.add_bottom_bar(actions)
        return Adw.NavigationPage(child=toolbar, title=_('Playlists'))

    def _build_detail(self):
        self.name = Adw.EntryRow(title=_('Playlist Name'))
        self.name.connect('changed', self.modify)
        details = Adw.PreferencesGroup()
        details.add(self.name)

        self.effect_order = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                        css_classes=['boxed-list'])
        self.effect_order.connect('row-selected', self._update_effect_actions)
        self.effect_order.set_placeholder(Gtk.Label(label=_('No Effects'), css_classes=['dim-label'],
                                                    margin_top=16, margin_bottom=16))
        add = Gtk.Button(label=_('Add Effects…'))
        add.connect('clicked', self._show_effect_picker)
        effects = Adw.PreferencesGroup(title=_('Effects'), header_suffix=add)
        effects.add(self.effect_order)
        self.effects_group = effects
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=18,
                       margin_bottom=18, margin_start=12, margin_end=12)
        body.append(details)
        body.append(effects)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    child=Adw.Clamp(maximum_size=640, child=body))

        header = Adw.HeaderBar()
        self.options_button = _icon_button('emblem-system-symbolic', _('Playlist Options'),
                                           self._show_options)
        header.pack_end(self.options_button)
        effects_actions = Gtk.ActionBar()
        self.effect_up = _icon_button('go-up-symbolic', _('Move Effect Up'), self._move_effect, -1)
        self.effect_down = _icon_button('go-down-symbolic', _('Move Effect Down'), self._move_effect, 1)
        self.effect_remove = _icon_button('list-remove-symbolic', _('Remove Effect'), self._remove_effect)
        effects_actions.pack_start(self.effect_up)
        effects_actions.pack_start(self.effect_down)
        effects_actions.pack_end(self.effect_remove)
        toolbar = Adw.ToolbarView(content=scroll)
        toolbar.add_top_bar(header)
        toolbar.add_bottom_bar(effects_actions)
        return Adw.NavigationPage(child=toolbar, title=_('Edit Playlist'))

    def _build_options(self):
        # An options dialog keeps the frequent name and sequence edits visible.
        page = Adw.PreferencesPage()
        details = Adw.PreferencesGroup()
        self.enabled = Adw.SwitchRow(title=_('Enabled'))
        self.enabled.connect('notify::active', self.modify)
        details.add(self.enabled)
        self.shuffle = Adw.SwitchRow(title=_('Shuffle Effects'), subtitle=_('Otherwise use the listed order'))
        self.shuffle.connect('notify::active', self.modify)
        details.add(self.shuffle)
        page.add(details)
        return self._dialog(_('Playlist Options'), page, width=420)

    @staticmethod
    def _dialog(title, child, width, height=-1):
        toolbar = Adw.ToolbarView(content=child)
        toolbar.add_top_bar(Adw.HeaderBar())
        return Adw.Dialog(title=title, content_width=width, content_height=height, child=toolbar)

    def _build_generator(self):
        page = Adw.PreferencesPage()
        form = Adw.PreferencesGroup(description=_('Generating replaces the current draft. Save to use the new playlists.'))
        self.pattern = Adw.ComboRow(title=_('Energy Pattern'),
                                    model=Gtk.StringList.new([_(pattern) for pattern in PATTERNS]))
        self.pattern.set_use_markup(False)
        self.duration_pref = Adw.ComboRow(title=_('Preferred Duration'),
                                          model=Gtk.StringList.new([_(label) for label in DURATION_LABELS]))
        self.stage_size = Adw.SpinRow.new_with_range(1, 12, 1)
        self.stage_size.set_title(_('Effects per Stage'))
        self.stage_size.set_value(4)
        for row in (self.pattern, self.duration_pref, self.stage_size):
            form.add(row)
        page.add(form)
        methods = Adw.PreferencesGroup()
        for title, subtitle, callback in (
                (_('Generate'), _('Use suggested effect durations'), self.generate_playlists),
                (_('Generate from Measurements'), _('Use durations from effects you have run'),
                 self.generate_measured_playlists)):
            row = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic', css_classes=['dim-label']))
            row.connect('activated', callback)
            methods.add(row)
        page.add(methods)
        self._generator_toasts = Adw.ToastOverlay(child=page)
        return self._dialog(_('Generate Playlists'), self._generator_toasts, width=490)

    def _build_effect_picker(self):
        self.search = Gtk.SearchEntry(hexpand=True, placeholder_text=_('Search Effects'))
        self.search.connect('search-changed', self.refresh_effects)
        filters = Gtk.Box(spacing=6, homogeneous=True)
        self.duration = Gtk.DropDown.new_from_strings([_(label) for label in DURATION_LABELS])
        self.intensity = Gtk.DropDown.new_from_strings([_(label) for label in INTENSITY_LABELS])
        for dropdown, label in ((self.duration, _('Duration')), (self.intensity, _('Intensity'))):
            center_string_dropdown(dropdown)
            dropdown.update_property([Gtk.AccessibleProperty.LABEL], [label])
            dropdown.connect('notify::selected', self.refresh_effects)
            filters.append(dropdown)
        tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12,
                        margin_end=12, margin_top=12, margin_bottom=12)
        tools.append(self.search)
        tools.append(filters)
        self.effects_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'],
                                        margin_start=12, margin_end=12, margin_bottom=12)
        self.effect_scroller = Gtk.ScrolledWindow(child=self.effects_box, hscrollbar_policy=Gtk.PolicyType.NEVER)
        adjustment = self.effect_scroller.get_vadjustment()
        adjustment.connect('value-changed', self._sync_effect_previews)
        adjustment.connect('changed', self._queue_effect_sync)
        self.effect_scroller.connect('map', self._queue_effect_sync)
        self.effect_scroller.connect('unmap', self._sync_effect_previews)
        self.gallery_stack = Gtk.Stack(vexpand=True)
        self.gallery_stack.add_named(self.effect_scroller, 'gallery')
        empty = Adw.StatusPage(icon_name='system-search-symbolic', title=_('No Matching Effects'),
                               css_classes=['compact'])
        clear = Gtk.Button(label=_('Clear Filters'), halign=Gtk.Align.CENTER)
        clear.connect('clicked', self._clear_effect_filters)
        empty.set_child(clear)
        self.gallery_stack.add_named(empty, 'empty')
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.append(tools)
        body.append(self.gallery_stack)
        dialog = Adw.Dialog(title=_('Add Effects'), content_width=570, content_height=500)
        done = Gtk.Button(label=_('Done'))
        done.connect('clicked', lambda *_args: dialog.close())
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        header.pack_end(done)
        toolbar = Adw.ToolbarView(content=body)
        toolbar.add_top_bar(header)
        dialog.set_child(toolbar)
        dialog.connect('closed', self._close_effect_picker)
        return dialog

    def _show_options(self, *_):
        self.options_dialog.present(self)

    def _show_generator(self, *_):
        self.generator_dialog.present(self)

    def _show_effect_picker(self, *_):
        self.refresh_effects()
        self.effects_dialog.present(self)
        self.search.grab_focus()

    def _close_effect_picker(self, *_):
        self._release_previews()
        _remove_rows(self.effects_box)

    def cleanup(self):
        """Release previews and child windows when the main window closes."""
        self._closed = True
        if self.live_preview_window is not None:
            self.live_preview_window.close()
            self.live_preview_window = None
        self._release_previews()

    def _release_previews(self):
        for _tile, preview in self.preview_entries:
            preview.release()
        self.preview_entries.clear()

    def _toast(self, title):
        self._dismiss_notice()
        self._notice = Adw.Toast.new(title)
        self._notice.connect('dismissed', self._notice_dismissed)
        self.toast_overlay.add_toast(self._notice)

    def _notice_dismissed(self, toast):
        if toast == self._notice:
            self._notice = None

    def _dismiss_notice(self):
        if self._notice is not None:
            self._notice.dismiss()

    def _shortcut_save(self, *_):
        if not self.get_mapped() or not self._playlist_baseline.changed(self.items):
            return False
        self.save()
        return True

    def _mark_playlist_dirty(self):
        dirty = self._playlist_baseline.changed(self.items)
        if dirty:
            self._dismiss_notice()
        self.draft_bar.set_revealed(dirty)

    def discard(self, *_args):
        self.items = self._playlist_baseline.restore()
        self.populate()
        self._mark_playlist_dirty()
        self._toast(_('Playlist changes discarded.'))

    def _generate(self, generator):
        pattern = list(PATTERNS)[self.pattern.get_selected()]
        duration = DURATION_KEYS[self.duration_pref.get_selected()]
        try:
            items = generator(pattern, duration, round(self.stage_size.get_value()))
        except ValueError as error:
            self._generator_toasts.add_toast(Adw.Toast.new(str(error)))
            return
        self.items = items
        self.current = 0
        self.populate()
        self._mark_playlist_dirty()
        self.generator_dialog.close()
        self._toast(_('Playlists generated.'))

    def generate_playlists(self, _button):
        self._generate(generate)

    def generate_measured_playlists(self, _button):
        cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'ascii-saver'
        self._generate(lambda *args: generate_from_measurements(cache, *args))

    def populate(self, *, update_detail=True):
        self.loading = True
        _remove_rows(self.chooser)
        for _item in self.items:
            self.chooser.append(Adw.ActionRow(use_markup=False, title_lines=1, subtitle_lines=1,
                                              activatable=True))
        self.current = min(self.current, len(self.items) - 1)
        for index in range(len(self.items)):
            self._update_playlist_row(index)
        self.chooser.select_row(self.chooser.get_row_at_index(self.current))
        self.loading = False
        self._update_playlist_actions()
        if update_detail:
            self.show_current()

    def _update_playlist_row(self, index):
        item = self.items[index]
        row = self.chooser.get_row_at_index(index)
        row.set_title(item['name'] or _('Untitled Playlist'))
        row.set_subtitle('' if item.get('enabled', True) else _('Disabled'))

    def _update_playlist_actions(self):
        self.playlist_add.set_sensitive(len(self.items) < 100)
        self.playlist_up.set_sensitive(self.current > 0)
        self.playlist_down.set_sensitive(self.current + 1 < len(self.items))
        self.playlist_remove.set_sensitive(len(self.items) > 1)

    def select(self, _box, row):
        if self.loading or row is None:
            return
        self.current = row.get_index()
        self._update_playlist_actions()
        self.show_current()

    def _open_playlist(self, _box, row):
        self.chooser.select_row(row)
        self.columns.set_show_content(True)

    def show_current(self):
        self.loading = True
        item = self.items[self.current]
        self.name.set_text(item['name'])
        self.enabled.set_active(item.get('enabled', True))
        self.shuffle.set_active(item.get('order') == 'shuffle')
        self.loading = False
        self._update_effect_description()
        self._show_effect_order(0)

    def _update_effect_description(self):
        shuffled = self.items[self.current].get('order') == 'shuffle'
        self.effects_group.set_description(_('Plays in random order') if shuffled else _('Plays from top to bottom'))

    def modify(self, widget, *_args):
        if self.loading:
            return
        item = self.items[self.current]
        # Only the changed control writes a field. Renaming or toggling Enabled
        # must not silently replace an order value written by a newer version.
        if widget is self.name:
            item['name'] = self.name.get_text()
        elif widget is self.enabled:
            item['enabled'] = self.enabled.get_active()
        elif widget is self.shuffle:
            item['order'] = 'shuffle' if self.shuffle.get_active() else 'sequential'
            self._update_effect_description()
        self._update_playlist_row(self.current)
        self._mark_playlist_dirty()

    def _show_effect_order(self, selected):
        _remove_rows(self.effect_order)
        effects = self.items[self.current]['effects']
        for index, effect in enumerate(effects, start=1):
            row = Adw.ActionRow(title=effect, use_markup=False, title_lines=1, activatable=False)
            position = Gtk.Label(label=str(index), width_chars=2, xalign=1, css_classes=['dim-label'])
            row.add_prefix(position)
            if effect in EFFECTS:
                row.add_suffix(self._preview_button(effect))
            else:
                row.set_subtitle(_('Unavailable in this version'))
            self.effect_order.append(row)
        self.effect_order.select_row(self.effect_order.get_row_at_index(min(selected, len(effects) - 1)))
        self._update_effect_actions()

    def _update_effect_actions(self, *_args):
        row = self.effect_order.get_selected_row()
        index = row.get_index() if row is not None else -1
        self.effect_up.set_sensitive(index > 0)
        self.effect_down.set_sensitive(0 <= index < len(self.items[self.current]['effects']) - 1)
        self.effect_remove.set_sensitive(index >= 0)

    def _move_effect(self, button, delta):
        row = self.effect_order.get_selected_row()
        if row is None:
            return
        effects = self.items[self.current]['effects']
        index = row.get_index()
        target = index + delta
        if 0 <= target < len(effects):
            effects.insert(target, effects.pop(index))
            self._show_effect_order(target)
            if not button.get_sensitive():
                self.effect_order.get_selected_row().grab_focus()
            self._mark_playlist_dirty()

    def _remove_effect(self, *_):
        row = self.effect_order.get_selected_row()
        if row is not None:
            index = row.get_index()
            self.items[self.current]['effects'].pop(index)
            self._show_effect_order(index)
            self._mark_playlist_dirty()

    def _queue_effect_sync(self, *_args):
        if not self._closed:
            GLib.idle_add(self._sync_effect_previews)

    def _sync_effect_previews(self, *_args):
        if self._closed:
            return GLib.SOURCE_REMOVE
        scroller = self.effect_scroller
        shown = scroller.get_mapped()
        height = scroller.get_height()
        preload_margin = 70
        for row, preview in self.preview_entries:
            inside = False
            if shown and row.get_mapped():
                success, bounds = row.compute_bounds(scroller)
                if success:
                    top = bounds.get_y()
                    inside = top < height + preload_margin and top + bounds.get_height() > -preload_margin
            preview.set_playing(inside)
        return GLib.SOURCE_REMOVE

    def _clear_effect_filters(self, _button=None):
        self._filter_update_suspended = True
        try:
            self.search.set_text('')
            self.duration.set_selected(0)
            self.intensity.set_selected(0)
        finally:
            self._filter_update_suspended = False
        self.refresh_effects()
        self.search.grab_focus()

    def refresh_effects(self, *_args):
        if self._filter_update_suspended or self._closed:
            return
        self._release_previews()
        _remove_rows(self.effects_box)
        effects = self.items[self.current]['effects']
        matches = visible_effects(EFFECTS, query=self.search.get_text(),
                                  duration=DURATION_KEYS[self.duration.get_selected()],
                                  intensity=INTENSITY_KEYS[self.intensity.get_selected()])
        for effect in matches:
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=effect in effects)
            check.update_property([Gtk.AccessibleProperty.LABEL],
                                  [_('Include {effect}').format(effect=effect)])
            check.connect('toggled', self.toggle_effect, effect)
            row = Adw.ActionRow(title=effect, subtitle=effect_caption(effect),
                                activatable=True, activatable_widget=check, title_lines=1, subtitle_lines=2,
                                tooltip_text=_('Suggested duration and intensity, not measured'))
            row.add_prefix(check)
            path = ctl.data_dir / 'effects' / f'{effect}.aspr'
            if path.is_file():
                preview = AnimatedPreview(path, width=56, height=28,
                                          foreground=self.thumbnail_foreground,
                                          background=self.thumbnail_background)
                self.preview_entries.append((row, preview))
                row.add_prefix(preview)
            row.add_suffix(self._preview_button(effect))
            self.effects_box.append(row)
        self.gallery_stack.set_visible_child_name('gallery' if matches else 'empty')
        self._queue_effect_sync()

    def _preview_button(self, effect):
        button = _icon_button('media-playback-start-symbolic', _('Preview {effect}').format(effect=effect),
                              self._play_effect, effect)
        button.add_css_class('flat')
        return button

    def _preview_window_closed(self, _window):
        self.live_preview_window = None
        return False

    def _play_effect(self, _button, effect):
        """Preview is an explicit, separate action from selecting an effect."""
        if self.live_preview_window is None:
            self.live_preview_window = EffectPreviewWindow(self.get_root())
            self.live_preview_window.connect('close-request', self._preview_window_closed)
        config = load_config(ctl.config_file)
        self.live_preview_window.play(effect, config.get('font', 'Monospace 12'))

    def toggle_effect(self, button, effect, _tile=None):
        effects = self.items[self.current]['effects']
        if button.get_active() and effect not in effects:
            effects.append(effect)
        elif not button.get_active():
            effects[:] = [item for item in effects if item != effect]
        self._show_effect_order(len(effects) - 1)
        self._mark_playlist_dirty()

    def add(self, *_):
        if len(self.items) >= 100:
            return
        self.items.append(dict(name=_('New Playlist'), enabled=True, order='sequential', effects=['beams']))
        self.current = len(self.items) - 1
        self.populate()
        self.columns.set_show_content(True)
        self.name.grab_focus()
        self.name.select_region(0, -1)
        self._mark_playlist_dirty()

    def remove(self, *_):
        if len(self.items) <= 1:
            return
        self.items.pop(self.current)
        self.populate()
        self._mark_playlist_dirty()

    def move(self, delta):
        target = self.current + delta
        if 0 <= target < len(self.items):
            self.items.insert(target, self.items.pop(self.current))
            self.current = target
            self.populate(update_detail=False)
            self._mark_playlist_dirty()

    def save(self, *_args):
        try:
            playlists = validate_preserving(self.items)
            ctl.update_config_values({'playlists': playlists})
        except (ValueError, OSError, SystemExit) as error:
            self._toast(_('Cannot save: {error}').format(error=error))
            return
        self.items = playlists
        self._playlist_baseline.commit(self.items)
        self.loading = True
        self.name.set_text(playlists[self.current]['name'])
        self.loading = False
        for index in range(len(playlists)):
            self._update_playlist_row(index)
        self._mark_playlist_dirty()
        self._toast(_('Playlists saved.'))
        # Refresh the raw JSON buffer without discarding other preference edits.
        if self.host is not None:
            self.host._reload_external_playlists()


if __name__ == '__main__':
    # Route the script entry point to the existing ASCII Saver application.
    from settings import SettingsApplication

    Adw.init()
    sys.exit(SettingsApplication().run([sys.argv[0], '--playlist-editor']))
