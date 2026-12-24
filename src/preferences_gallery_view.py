"""Effect Library view construction (separate from preview lifecycle)."""
from __future__ import annotations

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango

import ctl
from animated_preview import AnimatedPreview
from artwork_preview_cache import ArtworkPacks
from adwaita_ui import center_string_dropdown
from effect_catalog import EFFECTS
from helpers import load_config
from i18n import _
from palette_engine import palette_color_for_round
from playlist_engine import group


class GalleryViewMixin:
    def _make_gallery_cards(self):
        from playlist_editor import LibraryPlaylists
        self.playlists = LibraryPlaylists(self)
        self.effect_switches = {}
        self._effect_preview_generation = 0
        self._effect_preview_terminal = None
        self._effect_preview_cancellable = None
        self._effect_preview_pid = None
        self._effect_preview_window = None

        effect_grid = Gtk.FlowBox()
        effect_grid.set_selection_mode(Gtk.SelectionMode.NONE)
        effect_grid.set_min_children_per_line(1)
        effect_grid.set_max_children_per_line(3)
        effect_grid.set_homogeneous(True)
        effect_grid.set_column_spacing(8)
        effect_grid.set_row_spacing(8)
        effect_grid.set_valign(Gtk.Align.START)
        effect_grid.set_focusable(False)
        self.library_grid = effect_grid
        self.effect_cells = {}
        self.effect_previews = {}
        self._library_matching = frozenset(EFFECTS)
        self._library_preview_sync_id = None
        effect_grid.set_filter_func(lambda child: child.effect_name in self._library_matching)

        self._library_duration_labels = {"short": _("Short"), "medium": _("Medium"), "long": _("Long")}
        self._library_intensity_labels = {
            "gentle": _("Gentle"), "moderate": _("Moderate"), "energetic": _("Energetic")}
        self._pack_queue = ArtworkPacks(ctl.ttfx_binary, self._pack_ready)
        self._preview_key = None
        self._preview_displays = ()
        self._art_monitors = {}
        self._updating_displays = False
        self._poster_stacks = {}
        palette_config = load_config(ctl.config_file)
        thumbnail_color = palette_color_for_round(palette_config, None, 0)
        thumbnail_background = palette_config.get("background", "#000000")
        for name in EFFECTS:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"])
            poster = self._make_gallery_poster(name, thumbnail_color, thumbnail_background)
            thumbnail_button = Gtk.Button(child=poster, css_classes=["flat"], focusable=False,
                                          tooltip_text=_("Include in random playback"))
            card.append(thumbnail_button)

            details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                              margin_start=10, margin_end=10, margin_top=6, margin_bottom=6)
            title = Gtk.Label(label=name, xalign=0, css_classes=["heading"],
                              single_line_mode=True, ellipsize=Pango.EllipsizeMode.END)
            details.append(title)
            metadata = group(name)
            duration = self._library_duration_labels[metadata["duration"]]
            intensity = self._library_intensity_labels[metadata["intensity"]]
            details.append(Gtk.Label(label=f"{duration} · {intensity}", xalign=0,
                                     tooltip_text=_("Suggested duration and intensity, not measured"),
                                     css_classes=["caption", "dim-label"], single_line_mode=True,
                                     ellipsize=Pango.EllipsizeMode.END))

            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, margin_top=4)
            check = Gtk.CheckButton(label=_("Enabled"), hexpand=True)
            check.update_property([Gtk.AccessibleProperty.LABEL],
                                  [_("Enable {effect} for random playback").format(effect=name)])
            check.set_tooltip_text(_("Include in random playback"))
            thumbnail_button.effect_name = name
            thumbnail_button.connect("clicked", self._toggle_gallery_thumbnail, check)
            thumbnail_button.update_property([Gtk.AccessibleProperty.LABEL],
                [_("Enable {effect} for random playback").format(effect=name)])
            actions.append(check)
            actions.append(self.playlists.card(name, thumbnail_button))
            preview = Gtk.Button(label=_("Preview"), css_classes=["flat"])
            preview.set_tooltip_text(_("Preview with your artwork"))
            preview.update_property([Gtk.AccessibleProperty.LABEL],
                                    [_("Preview {effect} with your artwork").format(effect=name)])
            preview.connect("clicked", self._preview_effect, name)
            actions.append(preview)
            details.append(actions)
            card.append(details)

            cell = Gtk.FlowBoxChild(child=card, focusable=False)
            cell.effect_name = name
            effect_grid.insert(cell, -1)
            self.effect_switches[name] = check
            self.effect_cells[name] = card

    def _toggle_gallery_thumbnail(self, _button, check):
        if not check.get_visible():
            check = self.playlists.checks[_button.effect_name]
        check.set_active(not check.get_active())

    def _make_gallery_poster(self, name, foreground, background):
        image = AnimatedPreview(None, width=128, height=76, foreground=foreground, background=background)
        self.effect_previews[name] = image
        stack = Gtk.Stack()
        self._poster_stacks[name] = stack
        stack.add_named(Gtk.Label(label=_("Preparing preview…"), css_classes=["dim-label", "caption"]), "waiting")
        stack.add_named(image, "preview")
        stack.add_named(Gtk.Label(label=_("Preview unavailable"), css_classes=["dim-label", "caption"]), "missing")
        return stack

    def _make_library_toolbar(self):
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                          margin_start=16, margin_end=16, margin_top=12, margin_bottom=4)
        self.library_search = Gtk.SearchEntry(hexpand=True, width_chars=8)
        self.library_search.set_placeholder_text(_("Search effects"))
        self.library_search.connect("search-changed", self._filter_effect_library)
        self.library_search.connect("stop-search", lambda entry: entry.set_text(""))
        toolbar.append(self.library_search)

        self.library_filter_button = Gtk.MenuButton(label=_("Filters"))
        filters = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=184)
        self.library_duration = Gtk.DropDown.new_from_strings(
            [_("Any duration"), *self._library_duration_labels.values()])
        self.library_intensity = Gtk.DropDown.new_from_strings(
            [_("Any intensity"), *self._library_intensity_labels.values()])
        for label, dropdown in ((_("Duration"), self.library_duration),
                                (_("Intensity"), self.library_intensity)):
            heading = Gtk.Label(label=label, xalign=0, css_classes=["heading"])
            center_string_dropdown(dropdown)
            dropdown.update_property([Gtk.AccessibleProperty.LABEL], [label])
            dropdown.connect("notify::selected", self._filter_effect_library)
            filters.append(heading)
            filters.append(dropdown)
        self.library_reset_filters = Gtk.Button(label=_("Reset Filters"), css_classes=["flat"])
        self.library_reset_filters.connect("clicked", self._reset_library_categories)
        filters.append(self.library_reset_filters)
        self.library_filter_button.set_popover(Gtk.Popover(child=filters))
        toolbar.append(self.library_filter_button)

        presentation = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text=_("Preview options"))
        presentation.update_property([Gtk.AccessibleProperty.LABEL], [_("Preview options")])
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        options.append(Gtk.Label(label=_("Preview location"), xalign=0, css_classes=["heading"]))
        self.library_preview_mode = Gtk.DropDown.new_from_strings([
            _("Separate window"), _("Below effects"),
        ])
        self.library_preview_mode.update_property([Gtk.AccessibleProperty.LABEL], [_("Preview location")])
        self.library_preview_mode.connect("notify::selected", self._preview_mode_changed_from_library)
        self.effect_preview_mode.connect("notify::selected", self._preview_mode_changed_from_settings)
        options.append(self.library_preview_mode)
        self._last_preview_effect = None
        self.replay_preview_button = Gtk.Button(label=_("Replay Last Preview"), sensitive=False)
        popover = Gtk.Popover(child=options)
        self.replay_preview_button.connect("clicked", lambda button: (
            popover.popdown(), self._reopen_effect_preview(button)))
        options.append(self.replay_preview_button)
        presentation.set_popover(popover)
        toolbar.append(presentation)
        return toolbar

    def _make_library_live_preview(self):
        self.preview_title = Gtk.Label(xalign=0, hexpand=True, css_classes=["heading"],
                                       single_line_mode=True, ellipsize=Pango.EllipsizeMode.END)
        preview_controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        preview_controls.append(self.preview_title)
        close_label = _("Close Preview")
        stop_preview = Gtk.Button(icon_name="window-close-symbolic", tooltip_text=close_label,
                                  css_classes=["flat"])
        stop_preview.update_property([Gtk.AccessibleProperty.LABEL], [close_label])
        stop_preview.connect("clicked", self._stop_effect_preview)
        preview_controls.append(stop_preview)
        self.preview_area = Gtk.ScrolledWindow(min_content_height=240, max_content_height=280, valign=Gtk.Align.CENTER)
        self.preview_area.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        for adjustment in (self.preview_area.get_hadjustment(), self.preview_area.get_vadjustment()):
            adjustment.connect("changed", lambda adj: adj.set_value(
                max(adj.get_lower(), (adj.get_upper() - adj.get_page_size()) / 2)))
        self.live_preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                    margin_start=12, margin_end=12, margin_top=4, margin_bottom=8)
        self.live_preview.append(preview_controls)
        self.live_preview.append(self.preview_area)
        self.live_preview_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_UP, child=self.live_preview)
        return self.live_preview_revealer

    def _make_library_actions(self):
        actions = Gtk.ActionBar()
        actions.pack_start(Gtk.Label(label=_("Unsaved changes"), xalign=0,
                                     single_line_mode=True, ellipsize=Pango.EllipsizeMode.END))
        save_library = Gtk.Button(label=_("Save"), tooltip_text=_("Save Library (Ctrl+S)"),
                                  css_classes=["suggested-action"])
        save_library.connect("clicked", self._save_library_changes)
        actions.pack_end(save_library)
        discard_library = Gtk.Button(label=_("Discard"))
        discard_library.connect("clicked", self._discard_library_changes)
        actions.pack_end(discard_library)
        self.library_unsaved_banner = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_UP, child=actions)
        return self.library_unsaved_banner

    def _make_library_page(self):
        effect_grid = self.library_grid
        effect_grid.set_margin_top(4)
        effect_grid.set_margin_bottom(10)
        effect_grid.set_margin_start(12)
        effect_grid.set_margin_end(12)

        toolbar = self._make_library_toolbar()
        self.library_count = Gtk.Label(xalign=0, margin_start=16, margin_end=16,
                                       margin_top=2, margin_bottom=2, css_classes=["dim-label", "caption"])
        library_header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.preview_display = Gtk.DropDown()
        self.preview_display.update_property([Gtk.AccessibleProperty.LABEL], [_('Preview display')])
        self.preview_display.connect('notify::selected', self._change_preview_display)
        self.preview_display.set_factory(self.playlists.selector.get_factory())
        self.playlists.playbar.prepend(self.preview_display)
        library_header.append(self.playlists.bar)
        library_header.append(self.playlists.playbar)
        library_header.append(toolbar)
        library_header.append(self.library_count)
        header_clamp = Adw.Clamp(maximum_size=900, tightening_threshold=900, child=library_header)

        gallery_scroll = Gtk.ScrolledWindow(vexpand=True)
        gallery_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        gallery_scroll.set_child(Adw.Clamp(maximum_size=900, tightening_threshold=900, child=effect_grid))
        self.gallery_scroll = gallery_scroll
        gallery_scroll.get_vadjustment().connect("value-changed", self._queue_gallery_sync)
        gallery_scroll.get_vadjustment().connect("changed", self._queue_gallery_sync)
        gallery_scroll.connect("map", self._queue_gallery_sync)

        self.gallery_stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.gallery_stack.add_named(gallery_scroll, "gallery")
        empty_page = Adw.StatusPage(icon_name="edit-find-symbolic", title=_("No Matching Effects"),
                                    css_classes=["compact"])
        clear_filters = Gtk.Button(label=_("Clear Search and Filters"), halign=Gtk.Align.CENTER)
        clear_filters.connect("clicked", self._clear_library_filters)
        empty_page.set_child(clear_filters)
        self.gallery_stack.add_named(empty_page, "empty")

        gallery_shell = Adw.ToolbarView()
        gallery_shell.add_top_bar(header_clamp)
        gallery_shell.set_content(self.gallery_stack)
        gallery_shell.add_bottom_bar(self._make_library_live_preview())
        gallery_shell.add_bottom_bar(self._make_library_actions())
        self.library_toast_overlay = Adw.ToastOverlay(child=gallery_shell)
        self.library_page = Adw.BreakpointBin(child=self.library_toast_overlay,
                                              width_request=300, height_request=250)
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 520sp"))
        compact.add_setter(self.preview_area, "min-content-height", 96)
        for label in self.playlists.playback_labels:
            compact.add_setter(label, 'visible', False)
        self.library_page.add_breakpoint(compact)

        shortcuts = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        shortcuts.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>f"),
            Gtk.CallbackAction.new(lambda *_: self.library_search.grab_focus())))
        shortcuts.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>s"),
            Gtk.CallbackAction.new(lambda *_: self._activate_library_save())))
        self.library_page.add_controller(shortcuts)
        self.sections.add_titled(self.library_page, "library", _("Effect Library"))
        self.sections.connect("notify::visible-child-name", self._library_visibility_changed)
        self._filter_effect_library()