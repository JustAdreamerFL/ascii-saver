"""Accessible, offline Artwork Studio library with responsive text previews.

Existing assets open in their own editor. Selecting or filtering never changes
an already-open editor buffer or writes to disk.
"""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Pango, Gdk, Gio, GLib, GObject
import ctl
from adwaita_ui import draw_fitted_artwork
from helpers import load_config
from artwork_selection import default_artwork_path, resolve_artwork_path
from window_shortcuts import install_close_shortcuts

from artwork_catalog import (ArtworkMetadata, LocalArtwork, filter_artworks, list_artworks,
                             save_metadata, _orient, _safe_preview)
from artwork_history import read_history
from artwork_library import save_generated_artwork, import_artwork_file
from i18n import _, N_


class ArtworkLibraryWindow(Adw.Window):
    """Standalone editor host. Settings embeds the very same page directly."""
    def __init__(self, parent, config_dir: Path):
        super().__init__(transient_for=parent, title=_("My Artwork"))
        install_close_shortcuts(self, Gtk, Gdk)
        self.set_default_size(930, 650)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        self.page = ArtworkPage(self, config_dir)
        toolbar.set_content(self.page)
        self.set_content(toolbar)
        self.connect("close-request", self.page._closing)

    def artwork_saved(self, path):
        self.page.artwork_saved(path)


class ArtworkPage(Adw.BreakpointBin):
    def __init__(self, host, config_dir: Path):
        super().__init__(hexpand=True, vexpand=True)
        self.set_size_request(320, 260)
        self.host = host
        self.config_dir = Path(config_dir)
        self.draft = None
        self._assets = []
        self._rows = {}
        self._opened_editors = {}
        self._template_picker = None
        self._photo_window = None
        self._online_picker = None
        self._selected_reference = None
        self._resetting_filters = False
        self._scroll_pending = False
        self._closed = False
        self._target = None
        self._targets = []
        self._config = {}
        self._displays = {}
        toolbar = Adw.ToolbarView()
        creation = Gtk.Box(spacing=6, margin_start=16, margin_end=16, margin_top=12, margin_bottom=4)
        primary, sources = Gtk.Box(spacing=6), Gtk.Box(spacing=6)
        creation.append(primary)
        creation.append(sources)
        self.create_buttons = []
        for box, label, tip, callback in (
                (primary, _("New"), _("Start with a blank canvas"), self._new_artwork),
                (primary, _("Photo to ASCII"), _("Choose Photo…"), self._add_photo),
                (sources, _("Templates"), _("From Template"), self._from_template),
                (sources, _("Import"), _("Import Text File…"), self._import_file),
                (sources, _("Online"), _("Browse Online"), self._browse_online)):
            button = Gtk.Button(label=label, tooltip_text=tip)
            button.connect("clicked", callback)
            self.create_buttons.append(button)
            box.append(button)
        self.new_button = self.create_buttons[0]
        more = Gtk.Popover()
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        more.set_child(options)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", popover=more, tooltip_text=_("Artwork options"))
        for label, callback in ((_("Refresh"), self._refresh),
                                (_("Restore default artwork…"), getattr(host, "_reset_default_artwork", None))):
            if callback:
                item = Gtk.Button(label=label, css_classes=["flat"])
                item.connect("clicked", lambda *_: more.popdown())
                item.connect("clicked", callback)
                options.append(item)
        if hasattr(host, "auto_fit_artwork"):
            fit = Gtk.CheckButton(label=_("Auto-fit artwork"))
            host.auto_fit_artwork.bind_property("active", fit, "active",
                                                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE)
            options.append(fit)
        toolbar.add_top_bar(creation)
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        compact.add_setter(creation, "orientation", Gtk.Orientation.VERTICAL)
        self.open_button = Gtk.Button(label=_("Edit"))
        self.open_button.connect("clicked", self._open_artwork)
        self.tags_button = Gtk.Button(icon_name="document-properties-symbolic", tooltip_text=_("Details"))
        self.tags_button.connect("clicked", self._edit_tags)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                        margin_start=16, margin_end=16, margin_top=12, margin_bottom=8)
        search_row = Gtk.Box(spacing=8)
        filters = Gtk.Popover()
        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                           margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        filters.set_child(controls)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search artwork'))
        self.search.set_hexpand(True)
        self.search.connect('search-changed', self._apply_filter)
        search_row.append(self.search)
        search_row.append(Gtk.MenuButton(icon_name='view-filter-symbolic', popover=filters,
                                         tooltip_text=_('Filters')))
        search_row.append(menu)
        self.history_filter = Gtk.DropDown.new_from_strings([_('All artwork'), _('Recently used')])
        self.history_filter.connect('notify::selected', self._apply_filter)
        controls.append(self.history_filter)
        self.kind = Gtk.DropDown.new_from_strings([_('All sources'), _('Text artwork'), _('Photo project')])
        self.kind.set_tooltip_text(_('Filter by source type'))
        self.kind.connect('notify::selected', self._apply_filter)
        controls.append(self.kind)
        self.orientation = Gtk.DropDown.new_from_strings([_('All shapes'), _('Landscape'), _('Square'), _('Portrait')])
        self.orientation.set_tooltip_text(_('Filter by character-cell proportions'))
        self.orientation.connect('notify::selected', self._apply_filter)
        controls.append(self.orientation)
        clear_filters = Gtk.Button(label=_('Clear Filters'))
        clear_filters.set_tooltip_text(_('Show every saved artwork'))
        clear_filters.connect('clicked', self._clear_filters)
        controls.append(clear_filters)

        panels = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16, hexpand=True, vexpand=True)
        frame.append(panels)
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=246, hexpand=False, vexpand=True)
        self.results = Gtk.Label(xalign=0, wrap=True)
        self.results.add_css_class('dim-label')
        listing.append(search_row)
        listing.append(self.results)
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class('boxed-list')
        self.listbox.connect('row-selected', self._selection_changed)
        scroll = Gtk.ScrolledWindow(hexpand=False, vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(125)
        scroll.set_child(self.listbox)
        self.list_scroll = scroll
        scroll.get_vadjustment().connect("changed", self._queue_reveal)
        listing.append(scroll)
        panels.append(listing)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True, vexpand=True)
        heading = Gtk.Box(spacing=6)
        self.title_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                     css_classes=["title-3"])
        heading.append(self.title_label)
        self.actual = Gtk.ToggleButton(label="1:1", tooltip_text=_("Actual size"))
        heading.append(self.actual)
        heading.append(self.tags_button)
        heading.append(self.open_button)
        info.append(heading)
        self.usage = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        info.append(self.usage)
        self.reopen_button = Gtk.Button(label=_("Reopen Photo"), halign=Gtk.Align.START, visible=False)
        self.reopen_button.set_tooltip_text(_("Adjust the photo and save a separate copy."))
        self.reopen_button.connect("clicked", self._reopen_photo)
        info.append(self.reopen_button)
        self.meta = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.meta.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.meta.add_css_class('dim-label')
        self.preview = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                    left_margin=12, right_margin=12,
                                    top_margin=12, bottom_margin=12)
        self.preview.set_wrap_mode(Gtk.WrapMode.NONE)
        preview_scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        preview_scroll.set_min_content_height(155)
        preview_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        preview_scroll.set_child(self.preview)
        self.fitted = Gtk.DrawingArea(hexpand=True, vexpand=True, css_classes=["view"])
        self.fitted.set_draw_func(self._draw_fitted)
        self.preview_stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.preview_stack.add_named(self.fitted, "fit")
        self.preview_stack.add_named(preview_scroll, "actual")
        self.actual.connect("toggled", lambda b: self.preview_stack.set_visible_child_name(
            "actual" if b.get_active() else "fit"))
        info.append(Gtk.Frame(child=self.preview_stack))
        self.details = Gtk.Expander(label=_("File details"), child=self.meta)
        info.append(self.details)
        panels.append(info)
        self._build_apply_bar(toolbar)

        # No clipped preview or inaccessible filters at narrow widths.
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 610sp'))
        for bp in (narrow, compact):
            bp.add_setter(panels, 'orientation', Gtk.Orientation.VERTICAL)
            bp.add_setter(self.apply_row, 'orientation', Gtk.Orientation.VERTICAL)
            bp.add_setter(self.actions, 'halign', Gtk.Align.END)
            bp.add_setter(scroll, 'max-content-height', 168)
            bp.add_setter(scroll, 'vexpand', False)
            bp.add_setter(listing, 'vexpand', False)
            bp.add_setter(listing, 'width-request', -1)
            self.add_breakpoint(bp)

        viewport = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        viewport.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        viewport.set_child(frame)
        toolbar.set_content(viewport)
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(toolbar)
        self.set_child(self.toasts)
        self.focus_target(None)

    def _draw_fitted(self, area, cr, width, height):
        draw_fitted_artwork(area, cr, width, height, self.preview.get_buffer().props.text)

    def _new_artwork(self, *_unused):
        from artwork_editor import ArtworkEditor
        if self.draft is None:
            self.draft = ArtworkEditor(self.host, None, config_dir=self.config_dir,
                                       on_created=self._draft_saved, on_finished=self._draft_closed)
        self.draft.present()

    def _draft_saved(self, reference):
        editor, self.draft = self.draft, None
        self._opened_editors[reference] = editor
        editor._on_finished = lambda _message: self._editor_closed(reference)
        self._show_added(reference)

    def _draft_closed(self, _message):
        self.draft = None

    def _build_apply_bar(self, toolbar):
        self.apply_row = Gtk.Box(spacing=10, margin_start=16, margin_end=16,
                                 margin_top=10, margin_bottom=12)
        target_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        line = Gtk.Box(spacing=8)
        self.target = Gtk.DropDown(hexpand=True)
        self.target.connect("notify::selected", self._target_changed)
        line.append(Gtk.Label(label=_("Apply _to"), use_underline=True, mnemonic_widget=self.target))
        line.append(self.target)
        target_box.append(line)
        self.current = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                 css_classes=["dim-label", "caption"])
        target_box.append(self.current)
        self.apply_row.append(target_box)
        self.actions = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        self.inherit_button = Gtk.Button(label=_("Use Default"))
        self.inherit_button.connect("clicked", lambda *_: self._request_apply(inherit=True))
        self.actions.append(self.inherit_button)
        self.apply_button = Gtk.Button(label=_("Apply"), css_classes=["suggested-action"])
        self.apply_button.connect("clicked", lambda *_: self._request_apply())
        self.actions.append(self.apply_button)
        self.apply_row.append(self.actions)
        toolbar.add_bottom_bar(self.apply_row)

    @staticmethod
    def _title(item):
        return _(item.title) if item.reference == "logo.txt" else item.title

    def _read_assignments(self):
        self._config = load_config(self.config_dir / "config.json")
        parent = self.host
        labels = getattr(parent, "monitor_labels", {})
        connected = getattr(parent, "_monitor_connected", set(labels))
        self._displays = {key: label for key, label in labels.items() if key in connected}
        base = self.config_dir.resolve()
        logo = base / "logo.txt"
        self._default = default_artwork_path(self._config, base, logo).relative_to(base).as_posix()
        self._active = {key: resolve_artwork_path(self._config, key, base, logo).relative_to(base).as_posix()
                        for key in self._displays}
        overrides = self._config.get("per_monitor") and any(
            self._config.get("monitor_artwork", {}).get(k) for k in self._displays)
        # None changes the default. The empty key also clears connected overrides.
        options = {None: _("Default artwork") if overrides else _("All displays")}
        if overrides:
            options[""] = _("All connected displays")
        if len(self._displays) > 1 or self._config.get("per_monitor"):
            options.update(self._displays)
        if self._target not in options:
            self._target = None
        self.target.set_sensitive(len(options) > 1)
        self._targets = []
        self.target.set_model(Gtk.StringList.new(list(options.values())))
        self._targets = list(options)
        self.target.set_selected(self._targets.index(self._target))

    def _target_changed(self, dropdown, *_unused):
        index = dropdown.get_selected()
        if index < len(self._targets):
            self._target = self._targets[index]
            self._update_apply()

    def _usage(self, ref):
        names = [name for key, name in self._displays.items() if self._active[key] == ref]
        if ref == self._default:
            if names and len(names) == len(self._displays):
                return _("Default for all displays")
            names.insert(0, _("Default artwork"))
        return _("In use: {displays}").format(displays=", ".join(names)) if names else ""

    def _update_apply(self):
        target = self._target
        current = self._active.get(target, self._default)
        assigned = self._config.get("monitor_artwork", {}).get(target)
        self.inherit_button.set_visible(bool(target and self._config.get("per_monitor") and assigned))
        ref = self._selected_reference
        applied = ref == current and target != ""
        self.apply_button.set_sensitive(bool(ref and not applied))
        self.apply_button.set_label(_("Applied") if applied else _("Apply"))
        if target == "":
            note = _("Replaces separate choices on connected displays.")
        elif target and not self._config.get("per_monitor"):
            note = _("Currently shared: {file}. Applying enables separate display settings.").format(
                file=Path(current).name)
        elif target is None and "" in self._targets:
            note = _("Current: {file}. Separate display choices stay in place.").format(file=Path(current).name)
        else:
            note = _("Current: {file}").format(file=Path(current).name)
        self.current.set_text(note)
        self.current.set_tooltip_text(note)

    def focus_target(self, target, reference=None):
        self._target = target
        self._reset_filters()
        self._refresh(select_reference=reference, focus_current=True)

    def _request_apply(self, *, inherit=False):
        target = self._target
        ref = self._default if inherit else self._selected_reference
        if not ref or self.host.get_visible_dialog() is not None:
            return
        enable = bool(target and not self._config.get("per_monitor"))
        if enable or target == "":
            heading = _("Enable separate display settings?") if enable else _("Use one artwork on all connected displays?")
            body = (_("This also enables saved frame rates, effects and artwork choices for other displays.")
                    if enable else _("Connected displays will follow the new default. Disconnected displays keep their choices."))
            dialog = Adw.AlertDialog.new(heading, body)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("apply", _("Apply"))
            dialog.set_close_response("cancel")
            dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect("response", lambda _d, response: self._commit_choice(
                target, ref, inherit, enable) if response == "apply" else None)
            dialog.present(self)
            return
        self._commit_choice(target, ref, inherit, enable)

    def _commit_choice(self, target, ref, inherit, enable):
        from artwork_catalog import _art_path, _managed_root
        from artwork_editor import ArtworkEditor
        if self._closed:
            return
        try:
            root = _managed_root(self.config_dir)
            if root != ctl.config_dir.resolve() or ctl.config_file.resolve() != root / "config.json":
                raise ValueError(_("Open My Artwork from settings to apply a selection."))
            if target and target not in self._displays:
                raise ValueError(_("The display was disconnected. Choose another display."))
            file = root / ref if ref == "logo.txt" else _art_path(root, ref)
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 2_000_000:
                raise ValueError(_("Artwork file not found."))
            text = file.read_text(encoding="utf-8")
            if not text.strip() or "\x00" in text:
                raise ValueError(_("Choose a nonempty UTF-8 text file up to 2 MB."))
            for editor in Gtk.Window.list_toplevels():
                if (isinstance(editor, ArtworkEditor) and editor.get_visible() and
                        editor.path and editor.path.resolve() == file and editor._text() != editor.original_text):
                    editor.present()
                    editor.toasts.add_toast(Adw.Toast.new(_("Save your edits before applying this artwork.")))
                    return
            raw = ctl.load_raw_config()
            changes = {}
            affected = set()
            if not target:
                changes["default_artwork"] = ref
            if target is not None:
                mapping = dict(raw.get("monitor_artwork", {}))
                affected = {target} if target else set(self._displays)
                for key in affected:
                    if inherit or not target:
                        mapping.pop(key, None)
                    else:
                        mapping[key] = ref
                changes["monitor_artwork"] = mapping
            if enable:
                changes["per_monitor"] = True
            ctl.update_config_values(changes)
        except (ValueError, TypeError, OSError, SystemExit) as error:
            self.toasts.add_toast(Adw.Toast.new(_("Could not apply artwork: {error}").format(error=error)))
            return
        parent = self.host
        if hasattr(parent, "_artwork_applied"):
            parent._artwork_applied(affected, enable)
        if inherit:
            self._show_added(ref)
        else:
            self._refresh(select_reference=ref)
        self.toasts.add_toast(Adw.Toast.new(_("Applied. The screensaver will use it next time it starts.")))

    def _import_file(self, *_unused):
        dialog = Gtk.FileDialog(title=_("Import Text File…"))
        filters = Gio.ListStore.new(Gtk.FileFilter)
        text_filter = Gtk.FileFilter()
        text_filter.set_name(_("Text artwork (*.txt)"))
        text_filter.add_suffix("txt")
        filters.append(text_filter)
        dialog.set_filters(filters)
        dialog.open(self.host, None, self._import_chosen)

    def _import_chosen(self, chooser, result):
        try:
            chosen = chooser.open_finish(result)
            if chosen and chosen.get_path() and not self._closed:
                self._import_path(Path(chosen.get_path()))
        except GLib.Error as error:
            if not error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                self.toasts.add_toast(Adw.Toast.new(str(error)))

    def _import_path(self, source):
        try:
            reference = import_artwork_file(source, self.config_dir)
        except (OSError, ValueError) as error:
            self.toasts.add_toast(Adw.Toast.new(_("Cannot import artwork: {error}").format(error=error)))
            return
        self._show_added(reference)

    def _show_added(self, reference):
        self._reset_filters()
        self._refresh(select_reference=reference)

    def _refresh(self, *_unused, select_reference=None, focus_current=False):
        self._read_assignments()
        if focus_current and select_reference is None:
            select_reference = self._active.get(self._target, self._default)
        try:
            self._assets, skipped = list_artworks(self.config_dir)
            self._recent_references = read_history(self.config_dir)
            # The screensaver's default logo is editable too, not just
            # copies in artworks/. Present it as a real local asset.
            logo = self.config_dir / 'logo.txt'
            if logo.is_file() and not logo.is_symlink() and logo.stat().st_size < 2_000_000:
                text = logo.read_text(encoding='utf-8')
                lines = text.splitlines()
                cols = max((len(line.expandtabs(4)) for line in lines), default=0)
                self._assets.insert(0, LocalArtwork(
                    'logo.txt', N_('Original artwork'), _safe_preview(text), cols,
                    len(lines), _orient(cols, len(lines)), N_('Text artwork'), ()))
        except (OSError, ValueError) as error:
            self._assets, skipped = [], 0
            self._recent_references = []
            self.toasts.add_toast(Adw.Toast.new(_('Could not read artwork library: {error}').format(error=error)))
        self._skipped = skipped
        if select_reference is not None:
            self._selected_reference = select_reference
        self._apply_filter()

    def _apply_filter(self, *_unused):
        if self._resetting_filters:
            return
        kind = ('All', 'Text artwork', 'Photo project')[self.kind.get_selected()]
        orientation = ('All', 'Landscape', 'Square', 'Portrait')[self.orientation.get_selected()]
        matches = filter_artworks(self._assets, self.search.get_text(), kind, orientation)
        if self.history_filter.get_selected() == 1:
            indexed = {item.reference: item for item in matches}
            matches = [indexed[ref] for ref in self._recent_references if ref in indexed]
        wanted_reference = self._selected_reference
        # Rebuild just this list. Nothing is changed in the artwork files.
        self.listbox.unselect_all()
        while (child := self.listbox.get_first_child()) is not None:
            self.listbox.remove(child)
        self._rows = {}
        for item in matches:
            row = Gtk.ListBoxRow()
            contents = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            contents.set_margin_start(12)
            contents.set_margin_end(12)
            contents.set_margin_top(9)
            contents.set_margin_bottom(9)
            title = Gtk.Label(label=self._title(item), xalign=0, ellipsize=Pango.EllipsizeMode.END)
            title.add_css_class('heading')
            detail_text = _('{kind} · {orientation} · {columns}×{rows}').format(
                kind=_(item.kind), orientation=_(item.orientation),
                columns=item.columns, rows=item.rows)
            if item.tags:
                detail_text += _(' · {tags}').format(tags=', '.join(item.tags))
            if item.author:
                detail_text += _(' · {author}').format(author=item.author)
            detail = Gtk.Label(label=detail_text,
                               xalign=0, ellipsize=Pango.EllipsizeMode.END)
            detail.add_css_class('dim-label')
            contents.append(title)
            contents.append(detail)
            active = self._usage(item.reference)
            if active:
                contents.append(Gtk.Label(label=active, xalign=0, css_classes=["caption", "accent"],
                                          ellipsize=Pango.EllipsizeMode.END, tooltip_text=active))
            row.set_child(contents)
            # GTK may request selection synchronously while inserting rows.
            self._rows[row] = item
            self.listbox.append(row)
        message = _('{shown} of {total} saved artworks').format(
            shown=len(matches), total=len(self._assets))
        if self._skipped:
            message += _(' · {count} unreadable or unsafe files skipped').format(count=self._skipped)
        if not matches:
            message += _('. No matches. Clear search or change filters.')
        self.results.set_text(message)
        selected = next((row for row, asset in self._rows.items()
                         if asset.reference == wanted_reference), None)
        if selected is None and self._rows:
            selected = next(iter(self._rows))
        if selected is not None:
            self.listbox.select_row(selected)
            self._queue_reveal()
        else:
            self._selection_changed(self.listbox, None)

    def _queue_reveal(self, *_args):
        if not self._scroll_pending and not self._closed:
            self._scroll_pending = True
            self.listbox.add_tick_callback(self._reveal_selection)

    def _reveal_selection(self, *_args):
        def reveal():
            self._scroll_pending = False
            row = self.listbox.get_selected_row()
            if not self._closed and row is not None:
                valid, rect = row.compute_bounds(self.listbox)
                if valid:
                    top = rect.get_y()
                    self.list_scroll.get_vadjustment().clamp_page(top, top + rect.get_height())
            return GLib.SOURCE_REMOVE
        GLib.idle_add(reveal)
        return GLib.SOURCE_REMOVE

    def _reset_filters(self):
        self._resetting_filters = True
        self.search.set_text('')
        self.history_filter.set_selected(0)
        self.kind.set_selected(0)
        self.orientation.set_selected(0)
        self._resetting_filters = False

    def _clear_filters(self, *_unused):
        self._reset_filters()
        self._apply_filter()

    def _selection_changed(self, _listbox, row):
        asset = self._rows.get(row)
        self.open_button.set_sensitive(asset is not None)
        self.actual.set_sensitive(asset is not None)
        self.fitted.queue_draw()
        self.tags_button.set_sensitive(asset is not None and asset.reference != 'logo.txt')
        self._selected_reference = asset.reference if asset else None
        self.title_label.set_text(self._title(asset) if asset else _("No results"))
        self.details.set_visible(asset is not None)
        self.reopen_button.set_visible(asset is not None and asset.kind == "Photo project")
        self.usage.set_text((self._usage(asset.reference) or _("Not in use")) if asset else
                            _("Clear the search or filters to see your artwork."))
        self._update_apply()
        if asset is None:
            self.meta.set_text(_('Choose an artwork to see its preview.'))
            self.preview.get_buffer().set_text('')
            return
        meta_lines = [asset.reference,
                      _('{kind} · {orientation} · {columns} columns × {rows} lines').format(
                          kind=_(asset.kind), orientation=_(asset.orientation),
                          columns=asset.columns, rows=asset.rows),
                      ]
        if asset.tags:
            meta_lines.append(_('Tags: {tags}').format(tags=', '.join(asset.tags)))
        if asset.author:
            meta_lines.append(_('Author: {author}').format(author=asset.author))
        if asset.description:
            meta_lines.append(_('Description: {description}').format(description=asset.description))
        if asset.license:
            meta_lines.append(_('License: {license}').format(license=asset.license))
        if asset.source_url:
            meta_lines.append(_('Source: {url}').format(url=asset.source_url))
        self.meta.set_text('\n'.join(meta_lines))
        self.preview.get_buffer().set_text(asset.preview)
        self.preview.scroll_to_iter(self.preview.get_buffer().get_start_iter(), 0, True, 0, 0)

    def _open_artwork(self, *_unused):
        ref = self._selected_reference
        if ref is None:
            return
        existing = self._opened_editors.get(ref)
        if existing is not None:
            existing.present()
            return
        from artwork_editor import ArtworkEditor, present_open_artwork
        from artwork_catalog import _art_path, _managed_root
        try:
            path = (self.config_dir / 'logo.txt') if ref == 'logo.txt' else _art_path(_managed_root(self.config_dir), ref)
            if present_open_artwork(path):
                return
            # Parent the actual editor to the original editor window, not this
            # chooser, so closing the chooser never discards an open document.
            parent = self.host
            window = ArtworkEditor(parent, path, config_dir=self.config_dir,
                                   on_finished=lambda _message: self._editor_closed(ref))
        except (OSError, ValueError, UnicodeError) as error:
            self.toasts.add_toast(Adw.Toast.new(_('Could not open artwork: {error}').format(error=error)))
            self._refresh()
            return
        self._opened_editors[ref] = window
        window.present()

    def artwork_saved(self, path):
        if not self._closed and path.resolve().is_relative_to(self.config_dir.resolve()):
            self._refresh()

    def _editor_closed(self, reference):
        self._opened_editors.pop(reference, None)
        if not self._closed:
            self._refresh(select_reference=reference)

    def _add_photo(self, *_unused):
        self._show_photo(None)

    def _reopen_photo(self, *_unused):
        if self._selected_reference:
            self._show_photo(self._selected_reference)

    def _show_photo(self, reference):
        from photo_ascii_view import PhotoAsciiWindow
        if self._photo_window is not None:
            self._photo_window.present()
            return
        self._photo_window = PhotoAsciiWindow(self.host, self.config_dir, saved_reference=reference,
                                              on_saved=self._photo_saved)
        self._photo_window.connect("close-request", self._photo_closed)
        self._photo_window.present()

    def _photo_closed(self, *_unused):
        self._photo_window = None
        return False

    def _photo_saved(self, reference):
        if self._closed:
            return
        self._show_added(reference)
        self.host.present()
        self.toasts.add_toast(Adw.Toast.new(_("Saved in My Artwork. Choose a display and press Apply.")))

    def _closing(self, *_unused):
        self._closed = True
        for child in (self._photo_window, self._template_picker, self._online_picker):
            if child is not None:
                child.close()
        return False

    def _edit_tags(self, *_unused):
        """Edit tags and attribution together; original .txt stays untouched."""
        selected = next((a for a in self._assets if a.reference == self._selected_reference), None)
        if selected is None:
            return
        dialog = Adw.Window(transient_for=self.host, modal=True, destroy_with_parent=True, title=_('Artwork Details'))
        dialog.set_default_size(490, 460)
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_: dialog.close())
        header.pack_start(cancel)
        save = Gtk.Button(label=_('Save Details'))
        save.add_css_class('suggested-action')
        header.pack_end(save)
        toolbar.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        content.set_margin_start(16)
        content.set_margin_end(16)
        content.set_margin_top(12)
        content.set_margin_bottom(16)
        fields = {}
        for name, label, value in (
            ('tags', N_('Tags (comma separated)'), ', '.join(selected.tags)),
            ('author', N_('Creator (leave blank if unknown)'), selected.author),
            ('description', N_('Description'), selected.description),
            ('license', N_('License (only if confirmed)'), selected.license),
            ('source_url', N_('Source HTTPS link'), selected.source_url),
        ):
            content.append(Gtk.Label(label=_(label), xalign=0, wrap=True))
            entry = Gtk.Entry()
            entry.set_text(value)
            entry.set_hexpand(True)
            content.append(entry)
            fields[name] = entry
        feedback = Gtk.Label(xalign=0, wrap=True)
        feedback.add_css_class('dim-label')
        content.append(feedback)
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(content)
        toolbar.set_content(scroll)
        dialog.set_content(toolbar)

        def commit(*_unused):
            try:
                value = fields['tags'].get_text().strip()
                tags = tuple(tag.strip() for tag in value.split(',')) if value else ()
                save_metadata(self.config_dir, selected.reference, ArtworkMetadata(
                    tags, fields['author'].get_text(), fields['description'].get_text(),
                    fields['license'].get_text(), fields['source_url'].get_text()))
            except (ValueError, OSError) as error:
                feedback.set_text(_('Could not save artwork details: {error}').format(error=error))
                return
            dialog.close()
            self._refresh(select_reference=selected.reference)
            self.toasts.add_toast(Adw.Toast.new(_('Artwork details saved.')))

        save.connect('clicked', commit)
        dialog.present()

    def _browse_online(self, *_unused):
        if self._online_picker is not None:
            self._online_picker.present()
            return
        from artwork_online_view import OnlineArtworkWindow
        picker = OnlineArtworkWindow(self.host, self.config_dir, self._online_imported)
        self._online_picker = picker
        picker.connect('close-request', self._online_closed)
        picker.present()

    def _online_closed(self, *_unused):
        self._online_picker = None
        return False

    def _online_imported(self, reference):
        if not self._closed:
            self._show_added(reference)

    def _from_template(self, *_unused):
        from artwork_templates_view import ArtworkTemplatesWindow
        if self._template_picker is not None:
            self._template_picker.present()
            return
        picker = ArtworkTemplatesWindow(self.host, self._save_template_copy,
                                        action_label=N_('Save a Copy'))
        self._template_picker = picker
        picker.connect('close-request', self._template_closed)
        picker.present()

    def _template_closed(self, *_unused):
        self._template_picker = None
        return False

    def _save_template_copy(self, template, picker):
        try:
            reference = save_generated_artwork(self.config_dir, template.title, template.artwork)
        except (ValueError, OSError) as error:
            self.toasts.add_toast(Adw.Toast.new(_('Could not save template: {error}').format(error=error)))
            return
        picker.close()
        self._show_added(reference)
        self.toasts.add_toast(Adw.Toast.new(_('Template saved as a new artwork.')))
