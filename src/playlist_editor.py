"""Playlist commands for the Effect Library. No separate editor or effect picker."""
import json
import os
from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk, Pango

from auto_playlists import PATTERNS, generate
from i18n import _, N_
from measured_playlists import generate_from_measurements
from playlist_engine import DEFAULT_PLAYLISTS, validate_preserving


DURATION_KEYS = ('any', 'short', 'medium', 'long')
DURATION_LABELS = (N_('Any duration'), N_('Short'), N_('Medium'), N_('Long'))


def _icon_button(icon, label, callback, *args):
    button = Gtk.Button(icon_name=icon, tooltip_text=label, valign=Gtk.Align.CENTER)
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    button.connect('clicked', callback, *args)
    return button


class LibraryPlaylists:
    def __init__(self, host):
        self.host = host
        self.items = []
        self.checks = {}
        self.thumbnails = {}
        self.loading = True
        self.selector = Gtk.DropDown(hexpand=True)
        self.selector.update_property([Gtk.AccessibleProperty.LABEL], [_('Edit effects for')])
        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', lambda _f, item: item.set_child(Gtk.Label(
            xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=24)))
        factory.connect('bind', lambda _f, item: item.get_child().set_text(item.get_item().get_string()))
        self.selector.set_factory(factory)
        self.selector.connect('notify::selected', self._select)
        self.add = _icon_button('list-add-symbolic', _('Add Playlist'), self._add)
        self.manage = Gtk.MenuButton(icon_name='emblem-system-symbolic', tooltip_text=_('Playlist Options'))
        self.order = _icon_button('view-list-ordered-symbolic', _('Effect order'), self._order)
        self.solo = Gtk.Button(tooltip_text=_('Play only this playlist'))
        self.solo.connect('clicked', self._solo)
        self.random = Gtk.Button(tooltip_text=_('Play at random'))
        self.playback_labels = []
        for button, icon in ((self.solo, 'media-playback-start-symbolic'),
                             (self.random, 'media-playlist-shuffle-symbolic')):
            text = button.get_tooltip_text()
            button.update_property([Gtk.AccessibleProperty.LABEL], [text])
            content = Gtk.Box(spacing=6)
            content.append(Gtk.Image(icon_name=icon))
            label = Gtk.Label(label=text)
            content.append(label)
            button.set_child(content)
            self.playback_labels.append(label)
        self.random.connect('clicked', lambda *_: host.playlist_mode.set_active(False))
        self.bar = Gtk.Box(spacing=6, margin_start=16, margin_end=16, margin_top=8)
        self.bar.append(Gtk.Label(label=_('Playlist'), css_classes=['heading']))
        for widget in (self.selector, self.add, self.order, self.manage):
            self.bar.append(widget)
        self.status = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                css_classes=['caption', 'dim-label'])
        self.playbar = Gtk.Box(spacing=6, margin_start=16, margin_end=16, margin_top=4)
        for widget in (self.status, self.solo, self.random):
            self.playbar.append(widget)
        self._options()
        host.playlist_mode.connect('notify::active', self._update_status)
        self.generator_dialog = self._build_generator()

    def _options(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=254)
        self.popover = Gtk.Popover(child=box)
        self.manage.set_popover(self.popover)
        mode = self.host.playlist_mode
        mode.set_title(_('Play playlists'))
        switches = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        switches.append(mode)
        box.append(switches)
        self.options = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        self.name = Adw.EntryRow(title=_('Playlist Name'))
        self.enabled = Adw.SwitchRow(title=_('Include in playback'))
        self.shuffle = Adw.SwitchRow(title=_('Shuffle Effects'))
        for widget in (self.name, self.enabled, self.shuffle):
            self.options.append(widget)
            widget.connect('changed' if widget is self.name else 'notify::active', self._modify)
        box.append(self.options)
        self.actions = Gtk.Box(spacing=6, homogeneous=True)
        self.up = _icon_button('go-up-symbolic', _('Move Playlist Up'), self._move, -1)
        self.down = _icon_button('go-down-symbolic', _('Move Playlist Down'), self._move, 1)
        self.remove = _icon_button('user-trash-symbolic', _('Remove Playlist'), self._remove)
        for widget in (self.up, self.down, self.remove):
            self.actions.append(widget)
        box.append(self.actions)
        generate_button = Gtk.Button(label=_('Generate Playlists…'))
        generate_button.connect('clicked', lambda *_: (self.popover.popdown(), self.generator_dialog.present(self.host)))
        box.append(generate_button)

    @property
    def index(self):
        return self.selector.get_selected() - 1

    @property
    def current(self):
        return self.items[self.index] if 0 <= self.index < len(self.items) else None

    def load(self, raw, *, initial=False):
        try:
            self.items = validate_preserving(raw or DEFAULT_PLAYLISTS)
        except (ValueError, TypeError):
            self.items = validate_preserving(DEFAULT_PLAYLISTS)
        selected = self.index
        if initial:
            selected = -1
            if self.host.playlist_mode.get_active():
                selected = next((i for i, item in enumerate(self.items) if item['enabled']), -1)
        self._rebuild(min(selected, len(self.items) - 1))

    def _rebuild(self, index):
        self.loading = True
        self.selector.set_model(Gtk.StringList.new([_('Random playback')] + [
            p['name'] or _('Untitled Playlist') for p in self.items]))
        self.selector.set_selected(index + 1)
        self.loading = False
        self._select()

    def _select(self, *_args):
        if self.loading:
            return
        self.loading = True
        item = self.current
        self.add.set_sensitive(len(self.items) < 100)
        self.up.set_sensitive(self.index > 0)
        self.down.set_sensitive(self.index < len(self.items) - 1)
        self.remove.set_sensitive(len(self.items) > 1)
        for widget in (self.order, self.options, self.actions):
            widget.set_visible(item is not None)
        if item:
            self.name.set_text(item['name'])
            self.enabled.set_active(item['enabled'])
            self.shuffle.set_active(item['order'] == 'shuffle')
        for effect, check in self.checks.items():
            self.host.effect_switches[effect].set_visible(item is None)
            check.set_visible(item is not None)
            check.set_active(bool(item and effect in item['effects']))
            label = (_('Include {effect} in this playlist') if item else
                     _('Enable {effect} for random playback')).format(effect=effect)
            thumb = self.thumbnails[effect]
            thumb.set_tooltip_text(label)
            thumb.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self.loading = False
        self._update_status()

    def _update_status(self, *_args):
        if self.loading:
            return
        names = [p['name'] for p in self.items if p['enabled']]
        active = self.host.playlist_mode.get_active()
        text = _('Playback: random') if not active else _('Playback: {names}').format(
            names=', '.join(names) or _('No playlists enabled'))
        self.status.set_text(text)
        self.status.set_tooltip_text(text)
        self.solo.set_visible(self.current is not None)
        self.solo.set_sensitive(not (active and len(names) == 1 and self.current and self.current['enabled']))
        self.random.set_visible(self.current is None and active)

    def _changed(self):
        self.host.playlists_text.get_buffer().set_text(json.dumps(self.items, indent=2))
        self._update_status()

    def _modify(self, widget, *_args):
        if self.loading or not self.current:
            return
        if widget is self.name:
            self.current['name'] = self.name.get_text()
            self.loading = True
            i = self.index + 1
            self.selector.get_model().splice(i, 1, [self.current['name'] or _('Untitled Playlist')])
            self.selector.set_selected(i)
            self.loading = False
        elif widget is self.enabled:
            self.current['enabled'] = self.enabled.get_active()
        else:
            self.current['order'] = 'shuffle' if self.shuffle.get_active() else 'sequential'
        self._changed()

    def card(self, effect, thumbnail):
        self.thumbnails[effect] = thumbnail
        check = Gtk.CheckButton(label=_('In playlist'), hexpand=True, visible=False)
        check.update_property([Gtk.AccessibleProperty.LABEL], [_('Include {effect} in this playlist').format(effect=effect)])
        check.connect('toggled', self._toggle, effect)
        self.checks[effect] = check
        return check

    def _toggle(self, check, effect):
        if self.loading or not self.current:
            return
        sequence = self.current['effects']
        if check.get_active():
            if effect not in sequence:
                sequence.append(effect)
        else:
            sequence[:] = [name for name in sequence if name != effect]
        self._changed()

    def _solo(self, *_args):
        for i, entry in enumerate(self.items):
            entry['enabled'] = i == self.index
        self.host.playlist_mode.set_active(True)
        self._select()
        self._changed()

    def _add(self, *_args):
        if len(self.items) >= 100:
            return
        self.items.append(dict(name=_('New Playlist'), enabled=True, order='sequential', effects=[]))
        self._rebuild(len(self.items) - 1)
        self._changed()
        self.manage.popup()
        self.name.grab_focus()
        self.name.select_region(0, -1)

    def _remove(self, *_args):
        if len(self.items) > 1 and self.current:
            index = self.index
            self.items.pop(index)
            self._rebuild(min(index, len(self.items) - 1))
            self._changed()

    def _move(self, _button, delta):
        index = self.index + delta
        if self.current and 0 <= index < len(self.items):
            self.items.insert(index, self.items.pop(self.index))
            self._rebuild(index)
            self._changed()

    def move_effect(self, index, delta):
        sequence = self.current['effects']
        if delta == 0:
            sequence.pop(index)
        elif 0 <= index + delta < len(sequence):
            sequence.insert(index + delta, sequence.pop(index))
        self._select()
        self._changed()

    def _order(self, *_args):
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'],
                           margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        rows.set_placeholder(Gtk.Label(label=_('Select effects in the grid first.'), wrap=True,
                                       margin_top=16, margin_bottom=16))
        def move(_button, i, delta):
            self.move_effect(i, delta)
            refresh()
        def refresh():
            while row := rows.get_row_at_index(0):
                rows.remove(row)
            sequence = self.current['effects']
            for i, effect in enumerate(sequence):
                row = Adw.ActionRow(title=f'{i + 1}. {effect}', use_markup=False, title_lines=1)
                for icon, label, step, sensitive in (
                        ('go-up-symbolic', _('Move Effect Up'), -1, i > 0),
                        ('go-down-symbolic', _('Move Effect Down'), 1, i + 1 < len(sequence)),
                        ('list-remove-symbolic', _('Remove Effect'), 0, True)):
                    button = _icon_button(icon, label, move, i, step)
                    button.set_sensitive(sensitive)
                    button.add_css_class('flat')
                    row.add_suffix(button)
                rows.append(row)
        refresh()
        scroll = Gtk.ScrolledWindow(child=rows, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._dialog(_('Effect order'), scroll, 440, 460).present(self.host)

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

    def _generate(self, generator):
        pattern = list(PATTERNS)[self.pattern.get_selected()]
        duration = DURATION_KEYS[self.duration_pref.get_selected()]
        try:
            items = generator(pattern, duration, round(self.stage_size.get_value()))
        except ValueError as error:
            self._generator_toasts.add_toast(Adw.Toast.new(str(error)))
            return
        self.items = items
        self._rebuild(0)
        self._changed()
        self.generator_dialog.close()


    def generate_playlists(self, _button):
        self._generate(generate)

    def generate_measured_playlists(self, _button):
        cache = Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'ascii-saver'
        self._generate(lambda *args: generate_from_measurements(cache, *args))