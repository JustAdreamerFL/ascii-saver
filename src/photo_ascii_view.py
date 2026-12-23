"""GTK Artwork Studio photo importer with responsive live source / ASCII view.

The source photo is never edited or moved. User must explicitly choose Use in
Editor (dirty-buffer confirmation handled by ArtworkEditor) or Save Copy.
"""
from __future__ import annotations

from pathlib import Path

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gtk, Adw, Gio, GLib, Gdk, GdkPixbuf, Pango, PangoCairo
from window_shortcuts import install_close_shortcuts

from photo_ascii import (AVAILABLE_RAMPS, CUSTOM_RAMP_NAME, DEFAULT_CUSTOM_RAMP,
                         PhotoSettings, photo_to_ascii, validate_custom_ramp)
from photo_presets import list_presets, save_preset, delete_preset
from photo_project import (SOURCE_EXTENSIONS, load_photo_project,
                           save_photo_project)
from i18n import _


class PhotoAsciiWindow(Adw.Window):
    def __init__(self, parent, config_dir: Path, on_use=None, saved_reference: str | None = None, *, on_saved=None):
        super().__init__(transient_for=parent, title=_('Photo to ASCII'))
        install_close_shortcuts(self, Gtk, Gdk)
        self.set_default_size(1040, 760)
        self.set_size_request(360, 470)
        self.config_dir = Path(config_dir)
        self._on_use = on_use
        self._pixbuf = None
        self._source_bytes = None
        self._source_extension = None
        self._loading_project = False
        self._artwork = ''
        self._refresh_id = None

        self._closed = False
        self._syncing_look = False
        self._look_key = None
        self._on_saved = on_saved
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)
        self.open_button = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=_("Open Photo"),
                                      visible=False)
        self.open_button.connect("clicked", self._choose_image)
        header.pack_start(self.open_button)
        self.use_button = Gtk.Button(label=_("Use in Editor"), visible=False)
        self.use_button.set_tooltip_text(_("Insert the text into the editor without saving a photo project."))
        self.use_button.set_sensitive(False)
        self.use_button.connect("clicked", self._use_in_editor)
        header.pack_end(self.use_button)
        self.toasts = Adw.ToastOverlay(child=toolbar)
        self.set_content(self.toasts)
        self.pages = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        toolbar.set_content(self.pages)
        start = Adw.StatusPage(icon_name="image-x-generic-symbolic", title=_("Open Photo"),
                               description=_("Drop a PNG, JPEG, WebP or BMP here, up to 25 MB."))
        choose = Gtk.Button(label=_("Choose Photo…"), halign=Gtk.Align.CENTER,
                            css_classes=["suggested-action", "pill"])
        choose.connect("clicked", self._choose_image)
        start.set_child(choose)
        self.pages.add_named(start, "empty")
        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", self._drop_file)
        self.add_controller(drop)

        compare = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12,
                          margin_start=12, margin_end=12, margin_top=8, margin_bottom=6)
        self.pages.add_named(compare, "workspace")
        view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, vexpand=True)
        compare.append(view)
        bar = Gtk.Box(spacing=6)
        mode = Gtk.Box(css_classes=["linked"])
        self.ascii_toggle = Gtk.ToggleButton(label="ASCII", active=True)
        self.source_toggle = Gtk.ToggleButton(label=_("Original"), group=self.ascii_toggle)
        mode.append(self.ascii_toggle)
        mode.append(self.source_toggle)
        bar.append(mode)
        self.filename = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                  css_classes=["dim-label", "caption"])
        bar.append(self.filename)
        self.zoom = Gtk.ToggleButton(label="1:1", tooltip_text=_("Actual size"))
        bar.append(self.zoom)
        view.append(bar)
        self.views = Gtk.Stack(hexpand=True, vexpand=True)
        view.append(self.views)
        self.photo = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.views.add_named(self.photo, "photo")
        self.fit_preview = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.fit_preview.set_draw_func(self._draw_preview)
        self.fit_preview.update_property([Gtk.AccessibleProperty.LABEL], [_("Live ASCII preview")])
        self.views.add_named(self.fit_preview, "fit")
        self.preview = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                    left_margin=10, right_margin=10, top_margin=10, bottom_margin=10)
        self.preview.set_wrap_mode(Gtk.WrapMode.NONE)
        self.views.add_named(Gtk.ScrolledWindow(child=self.preview), "actual")
        self.views.set_visible_child_name("fit")
        self.source_toggle.connect("toggled", self._switch_view)
        self.zoom.connect("toggled", self._switch_view)
        self.status = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                css_classes=["dim-label", "caption"], lines=3,
                                ellipsize=Pango.EllipsizeMode.END)
        view.append(self.status)
        self.controls = Gtk.ScrolledWindow(vexpand=True, width_request=376,
                                          hscrollbar_policy=Gtk.PolicyType.NEVER)
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_start=4, margin_end=8, margin_top=4, margin_bottom=10)
        self.controls.set_child(main)
        compare.append(self.controls)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 770sp'))
        narrow.add_setter(compare, 'orientation', Gtk.Orientation.VERTICAL)
        narrow.add_setter(self.controls, 'width-request', -1)
        narrow.add_setter(self.controls, 'hexpand', True)
        narrow.add_setter(self.filename, 'visible', False)
        narrow.add_setter(view, 'vexpand', False)
        narrow.add_setter(self.views, 'height-request', 140)
        narrow.add_setter(self.views, 'vexpand', False)
        self.add_breakpoint(narrow)
        looks = Adw.PreferencesGroup()
        main.append(looks)
        self.look = Adw.ComboRow(title=_("Look"))
        looks.add(self.look)
        self.reset = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=_("Reset conversion settings"),
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
        self.reset.connect("clicked", self._reset_settings)
        self.look.add_suffix(self.reset)
        self.personal_presets = Adw.ExpanderRow(title=_('My conversion presets'),
                                               subtitle=_('Save and reuse your favorite settings'))
        self.personal_presets.set_expanded(False)
        self.preset_name = Adw.EntryRow(title=_('New preset name'))
        self.personal_presets.add_row(self.preset_name)
        save_row = Adw.ActionRow(title=_('Save current settings'),
                                 subtitle=_('Save a new personal look, without changing the photo or artwork'))
        self.save_preset_button = Gtk.Button(label=_('Save Preset'), valign=Gtk.Align.CENTER)
        self.save_preset_button.set_sensitive(False)
        self.save_preset_button.connect('clicked', self._save_custom_preset)
        save_row.add_suffix(self.save_preset_button)
        self.personal_presets.add_row(save_row)
        self.delete_row = Adw.ActionRow(title=_('Remove selected preset'))
        self.delete_preset_button = Gtk.Button(label=_('Remove'), valign=Gtk.Align.CENTER)
        self.delete_preset_button.add_css_class('destructive-action')
        self.delete_preset_button.set_sensitive(False)
        self.delete_preset_button.connect('clicked', self._confirm_delete_preset)
        self.delete_row.add_suffix(self.delete_preset_button)
        self.personal_presets.add_row(self.delete_row)
        self.preset_name.connect('notify::text', self._preset_name_changed)
        self.look.connect('notify::selected', self._selected_preset_changed)

        basic = Adw.PreferencesGroup()
        main.append(basic)
        self.columns = Adw.SpinRow.new_with_range(16, 120, 2)
        self.columns.set_title(_('Width (characters)'))
        self.columns.set_digits(0)
        self.columns.set_value(70)
        basic.add(self.columns)
        self.rows = Adw.SpinRow.new_with_range(8, 60, 1)
        self.rows.set_title(_('Height (lines)'))
        self.rows.set_digits(0)
        self.rows.set_value(28)
        basic.add(self.rows)
        self.fit = Adw.ComboRow(title=_('Framing'))
        fit_model = Gtk.StringList.new([_('Crop to fill'), _('Fit entire photo')])
        self.fit.set_model(fit_model)
        basic.add(self.fit)
        self.ramp = Adw.ComboRow(title=_('ASCII style'))
        self.ramp.set_model(Gtk.StringList.new([_(ramp) for ramp in AVAILABLE_RAMPS]))
        basic.add(self.ramp)
        self.brightness = Adw.SpinRow.new_with_range(-100, 100, 5)
        self.brightness.set_title(_('Brightness'))
        self.brightness.set_digits(0)
        self.brightness.set_value(0)
        basic.add(self.brightness)
        self.contrast = Adw.SpinRow.new_with_range(0, 200, 5)
        self.contrast.set_title(_('Contrast'))
        self.contrast.set_digits(0)
        self.contrast.set_value(100)
        basic.add(self.contrast)
        self.invert = Adw.SwitchRow(title=_('Invert light and dark'))
        basic.add(self.invert)

        # Secondary controls remain undisclosed until needed. This is a
        # built-in editor, not a specialist image-processing dashboard.
        self.advanced = Adw.ExpanderRow(title=_('Advanced image tools'),
                                        subtitle=_('Gamma, detail, custom characters and finishing'))
        self.advanced.set_expanded(False)
        basic.add(self.advanced)
        self.gamma = Adw.SpinRow.new_with_range(0.5, 2.5, 0.1)
        self.gamma.set_title(_('Gamma'))
        self.gamma.set_subtitle(_('1.0 is neutral; higher values brighten midtones'))
        self.gamma.set_digits(1)
        self.gamma.set_value(1.0)
        self.advanced.add_row(self.gamma)
        self.edge = Adw.SpinRow.new_with_range(0, 100, 10)
        self.edge.set_title(_('Edge definition'))
        self.edge.set_subtitle(_('Emphasize local detail without changing the photo'))
        self.edge.set_digits(0)
        self.advanced.add_row(self.edge)
        self.blur = Adw.SpinRow.new_with_range(0, 100, 10)
        self.blur.set_title(_('Softening blur'))
        self.blur.set_subtitle(_('Smooth fine noise before character sampling; 0 is neutral'))
        self.blur.set_digits(0)
        self.advanced.add_row(self.blur)
        self.sharpen = Adw.SwitchRow(title=_('Fine sharpening'),
                                     subtitle=_('Diagonal-aware local contrast, distinct from edge definition'))
        self.advanced.add_row(self.sharpen)
        self.dither = Adw.SwitchRow(title=_('Dithering'),
                                    subtitle=_('Mix different character densities to smooth gradients'))
        self.advanced.add_row(self.dither)
        self.posterize = Adw.ComboRow(title=_('Posterization'),
                                      subtitle=_('Limit tones for bold, graphic shapes'))
        self.posterize.set_model(Gtk.StringList.new(
            [_('Off')] + [_('{count} tones').format(count=n) for n in range(2, 9)]))
        self.advanced.add_row(self.posterize)
        self.alpha_background = Adw.ComboRow(title=_('Transparent pixels'),
                                             subtitle=_('Background for transparent PNG or WebP images'))
        self.alpha_background.set_model(Gtk.StringList.new([_('White'), _('Gray'), _('Black')]))
        self.alpha_background.set_sensitive(False)
        self.advanced.add_row(self.alpha_background)
        self.custom_ramp = Adw.EntryRow(title=_('Custom characters: dark to light'))
        self.custom_ramp.set_text(DEFAULT_CUSTOM_RAMP)
        self.custom_ramp.set_sensitive(False)
        self.advanced.add_row(self.custom_ramp)
        self.advanced.add_row(Adw.ActionRow(
            title=_('Character ramp guide'),
            subtitle=_('Type 2–63 different ASCII symbols, darkest first. A blank for highlights is added automatically.')))
        self.ramp.connect('notify::selected', self._ramp_selected)
        basic.add(self.personal_presets)
        reset_row = Adw.ActionRow(title=_('Restore advanced defaults'),
                                  subtitle=_('Neutral gamma, no edge boost, blur or fine sharpening, no dithering or posterization, default symbols, white background'))
        reset_button = Gtk.Button(label=_('Reset'), valign=Gtk.Align.CENTER)
        reset_button.connect('clicked', self._reset_advanced)
        reset_row.add_suffix(reset_button)
        self.advanced.add_row(reset_row)

        for widget, signal in ((self.columns, 'notify::value'),
                               (self.rows, 'notify::value'),
                               (self.brightness, 'notify::value'),
                               (self.contrast, 'notify::value'),
                               (self.fit, 'notify::selected'),
                               (self.ramp, 'notify::selected'),
                               (self.invert, 'notify::active'),
                               (self.gamma, 'notify::value'),
                               (self.edge, 'notify::value'),
                               (self.blur, 'notify::value'),
                               (self.sharpen, 'notify::active'),
                               (self.dither, 'notify::active'),
                               (self.posterize, 'notify::selected'),
                               (self.alpha_background, 'notify::selected'),
                               (self.custom_ramp, 'notify::text')):
            widget.connect(signal, self._schedule_refresh)

        self.footer = Gtk.Box(spacing=10, margin_top=6, margin_bottom=10,
                              margin_start=12, margin_end=12, visible=False)
        self.art_name = Adw.EntryRow(title=_("Artwork name"))
        self.art_name.connect("notify::text", self._update_export)
        names = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, hexpand=True, css_classes=["boxed-list"])
        names.append(self.art_name)
        self.footer.append(names)
        self.save_new_button = Gtk.Button(label=_("Save Copy"), valign=Gtk.Align.CENTER,
                                          css_classes=["suggested-action"], sensitive=False)
        self.save_new_button.set_tooltip_text(_("Save a new artwork, its source photo and settings in My Artwork."))
        self.save_new_button.connect("clicked", self._save_new)
        self.footer.append(self.save_new_button)
        toolbar.add_bottom_bar(self.footer)
        self._load_presets()
        self.connect('close-request', self._closing)
        if saved_reference is not None:
            self._open_saved_project(saved_reference)

    def _switch_view(self, *_unused):
        source = self.source_toggle.get_active()
        self.zoom.set_sensitive(not source)
        self.views.set_visible_child_name("photo" if source else "actual" if self.zoom.get_active() else "fit")

    def _draw_preview(self, area, cr, width, height):
        if not self._artwork or width <= 12 or height <= 12:
            return
        # Scale the complete shaped grid, not the image or individual lines.
        layout = area.create_pango_layout(self._artwork.rstrip("\n"))
        layout.set_font_description(Pango.FontDescription.from_string("Monospace 14"))
        w, h = layout.get_pixel_size()
        scale = min((width - 12) / max(w, 1), (height - 12) / max(h, 1))
        cr.save()
        cr.translate((width - w * scale) / 2, (height - h * scale) / 2)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_rgba(cr, area.get_color())
        PangoCairo.show_layout(cr, layout)
        cr.restore()

    def _update_export(self, *_unused):
        valid = bool(self._artwork.strip())
        self.save_new_button.set_sensitive(valid and bool(self.art_name.get_text().strip()))
        self.use_button.set_sensitive(valid and self._on_use is not None)

    def _reset_settings(self, *_unused):
        self._look_key = None
        self._apply_settings(PhotoSettings())

    def _sync_look(self):
        # Never apply the first preset as a side effect of rebuilding the list.
        settings = self._settings()
        # Equal values do not identify a preset. Prefer the explicit choice,
        # including a personal copy of a built-in or another saved look.
        matches = [i for i, item in enumerate(self._presets) if item.settings == settings]
        index = next((i for i in matches if self._presets[i].key == self._look_key),
                     matches[0] if matches else len(self._presets))
        self._syncing_look = True
        try:
            self.look.set_selected(index)
            self._selected_preset_changed()
        finally:
            self._syncing_look = False

    def _load_presets(self, select_key=None):
        try:
            self._presets, skipped = list_presets(self.config_dir)
        except (ValueError, OSError) as error:
            # A bad personal library must not disable the built-in looks.
            from photo_presets import BUILTIN_PRESETS
            self._presets, skipped = list(BUILTIN_PRESETS), 0
            self._show_error(_('Personal presets unavailable: {error}').format(error=error))
        names = [_(item.name) if item.builtin else item.name for item in self._presets]
        self._syncing_look = True
        try:
            self.look.set_model(Gtk.StringList.new(names + [_("Custom")]))
            chosen = next((i for i, item in enumerate(self._presets) if item.key == select_key), None)
            if chosen is not None:
                self.look.set_selected(chosen)
                self._selected_preset_changed()
            else:
                self._sync_look()
        finally:
            self._syncing_look = False
        if skipped:
            self.toasts.add_toast(Adw.Toast.new(_('Skipped {count} invalid preset file(s).').format(count=skipped)))

    def _selected_preset(self):
        position = self.look.get_selected()
        return self._presets[position] if 0 <= position < len(self._presets) else None

    def _selected_preset_changed(self, *_unused):
        preset = self._selected_preset()
        self._look_key = preset.key if preset else None
        self.delete_preset_button.set_sensitive(preset is not None and not preset.builtin)
        self.delete_row.set_subtitle(preset.name if preset and not preset.builtin else
                                     _('Only personal presets can be removed; built-in looks are permanent'))
        self.look.set_tooltip_text(_(preset.description) if preset and preset.builtin else None)
        if not self._syncing_look and preset is not None:
            self._apply_selected_preset()

    def _preset_name_changed(self, *_unused):
        self.save_preset_button.set_sensitive(bool(self.preset_name.get_text().strip()))

    def _apply_settings(self, settings):
        self.ascii_toggle.set_active(True)
        # Suppress intermediate renders while the controls are updated.
        self._loading_project = True
        try:
            self.columns.set_value(settings.columns)
            self.rows.set_value(settings.rows)
            self.fit.set_selected(0 if settings.fit == 'crop' else 1)
            self.custom_ramp.set_text(settings.custom_ramp)
            self.ramp.set_selected(AVAILABLE_RAMPS.index(settings.ramp))
            self.custom_ramp.set_sensitive(settings.ramp == CUSTOM_RAMP_NAME)
            self.brightness.set_value(settings.brightness)
            self.contrast.set_value(settings.contrast)
            self.invert.set_active(settings.invert)
            self.gamma.set_value(settings.gamma)
            self.edge.set_value(settings.edge)
            self.blur.set_value(settings.blur)
            self.sharpen.set_active(settings.sharpen)
            self.dither.set_active(settings.dither)
            self.posterize.set_selected(0 if settings.posterize == 0 else settings.posterize - 1)
            self.alpha_background.set_selected(('white', 'gray', 'black').index(settings.alpha_background))
        finally:
            self._loading_project = False
        # Render even when no pending debounce was scheduled.
        if self._refresh_id is not None:
            GLib.source_remove(self._refresh_id)
            self._refresh_id = None
        if settings.ramp == CUSTOM_RAMP_NAME:
            self.advanced.set_expanded(True)
        self._sync_look()
        self._refresh()

    def _ramp_selected(self, *_unused):
        selected = self.ramp.get_selected()
        is_custom = (0 <= selected < len(AVAILABLE_RAMPS) and
                     AVAILABLE_RAMPS[selected] == CUSTOM_RAMP_NAME)
        self.custom_ramp.set_sensitive(is_custom)
        if is_custom and not self._loading_project:
            self.advanced.set_expanded(True)

    def _apply_selected_preset(self, *_unused):
        preset = self._selected_preset()
        if preset is None:
            return
        self._apply_settings(preset.settings)

    def _save_custom_preset(self, *_unused):
        try:
            saved = save_preset(self.config_dir, self.preset_name.get_text(), self._settings())
        except (OSError, ValueError) as error:
            self._show_error(_('Could not save preset: {error}').format(error=error))
            return
        self._load_presets(select_key=saved.key)
        self.preset_name.set_text('')
        self.toasts.add_toast(Adw.Toast.new(_('Saved personal preset: {preset}').format(preset=saved.name)))

    def _confirm_delete_preset(self, *_unused):
        preset = self._selected_preset()
        if preset is None or preset.builtin:
            return
        title = _('Remove personal preset?')
        body = _('This removes “{preset}” from your presets. Current image settings and saved artwork are unchanged.').format(preset=preset.name)
        dialog = Adw.AlertDialog.new(title, body)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('remove', _('Remove'))
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.set_response_appearance('remove', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect('response', lambda _dialog, response: (
            self._remove_custom_preset(preset.key) if response == 'remove' else None))
        dialog.present(self)

    def _remove_custom_preset(self, key):
        try:
            delete_preset(self.config_dir, key)
        except (OSError, ValueError) as error:
            self._show_error(_('Could not remove preset: {error}').format(error=error))
            return
        self._load_presets()
        self.toasts.add_toast(Adw.Toast.new(_('Personal preset removed. Current artwork is unchanged.')))

    def _reset_advanced(self, *_unused):
        # Every changed control schedules the same coalesced preview update.
        self.gamma.set_value(1.0)
        self.edge.set_value(0)
        self.blur.set_value(0)
        self.sharpen.set_active(False)
        self.dither.set_active(False)
        self.posterize.set_selected(0)
        self.alpha_background.set_selected(0)
        self.custom_ramp.set_text(DEFAULT_CUSTOM_RAMP)

    def _choose_image(self, *_unused):
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Open Photo'))
        file_filter = Gtk.FileFilter()
        file_filter.set_name(_('Images (PNG, JPEG, WebP, BMP)'))
        for kind in ('image/png', 'image/jpeg', 'image/webp', 'image/bmp'):
            file_filter.add_mime_type(kind)
        model = Gio.ListStore.new(Gtk.FileFilter)
        model.append(file_filter)
        dialog.set_filters(model)
        dialog.open(self, None, self._image_chosen)

    def _image_chosen(self, dialog, result):
        try:
            chosen = dialog.open_finish(result)
        except GLib.Error as error:
            if (error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED) or
                    error.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED)):
                return
            self._show_error(_('Could not open the image: {error}').format(error=error.message))
            return
        if chosen is None or not chosen.get_path():
            self._show_error(_('Choose a local image file.'))
            return
        self._import_photo(Path(chosen.get_path()))

    def _drop_file(self, _drop, file, _x, _y):
        return bool(file.get_path() and self._import_photo(Path(file.get_path())))

    def _import_photo(self, path):
        if self._closed:
            return False
        try:
            self._load_source(path)
        except (OSError, ValueError, GLib.Error) as error:
            self._show_error(_('Could not open the image: {error}').format(error=error))
            return
        self.art_name.set_text(path.stem)
        self._refresh()
        return True

    def _load_source(self, path: Path):
        """Keep the original photo bytes in memory for an editable export."""
        if not path.is_file() or not 0 < path.stat().st_size <= 25_000_000:
            raise ValueError(_('Image must be a local file smaller than 25 MB.'))
        info = GdkPixbuf.Pixbuf.get_file_info(str(path))
        if info is None:
            raise ValueError(_('Not a supported image.'))
        image_format, full_width, full_height = info
        if full_width < 1 or full_height < 1 or full_width * full_height > 60_000_000:
            raise ValueError(_('Image dimensions are too large.'))
        formats = {'jpeg': '.jpg', 'png': '.png', 'webp': '.webp', 'bmp': '.bmp'}
        extension = formats.get(image_format.get_name().lower())
        if extension not in SOURCE_EXTENSIONS:
            raise ValueError(_('Only PNG, JPEG, WebP and BMP are supported.'))
        before = path.stat()
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 1200, 1200, True)
        data = path.read_bytes()
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(_('The photo changed while it was being opened. Retry the import.'))
        if pixbuf.get_n_channels() not in (3, 4):
            raise ValueError(_('Image must be RGB or RGBA.'))
        pixbuf = pixbuf.apply_embedded_orientation()
        if self._refresh_id is not None:
            GLib.source_remove(self._refresh_id)
            self._refresh_id = None
        self._source_bytes = data
        self._source_extension = extension
        self._pixbuf = pixbuf
        self.alpha_background.set_sensitive(pixbuf.get_has_alpha())
        self.photo.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        self.filename.set_text(path.name)
        self.filename.set_tooltip_text(path.name)
        self.pages.set_visible_child_name("workspace")
        self.footer.set_visible(True)
        self.open_button.set_visible(True)
        self.use_button.set_visible(self._on_use is not None)
        self.ascii_toggle.set_active(True)
        self.zoom.set_active(False)

    def _open_saved_project(self, reference: str):
        try:
            project = load_photo_project(self.config_dir, reference)
            self._load_source(project.source_path)
            self._apply_settings(project.settings)
            self.art_name.set_text(Path(reference).stem)
            self.filename.set_text(Path(reference).stem)
            self.filename.set_tooltip_text(reference)
            if project.text_modified:
                self.status.set_text(_('Manual text edits stay in the original artwork. This preview uses the photo only.'))
            else:
                self.status.set_text(_('Save Copy creates a new version and keeps this artwork.'))
        except (OSError, ValueError, GLib.Error) as error:
            self._show_error(_('Could not reopen photo project: {error}').format(error=error))

    def _settings(self):
        # An incomplete custom string must not block a standard ramp after
        # switching away. Store only a safe default while Custom is inactive.
        custom = self.custom_ramp.get_text()
        if AVAILABLE_RAMPS[self.ramp.get_selected()] != CUSTOM_RAMP_NAME:
            try:
                validate_custom_ramp(custom)
            except ValueError:
                custom = DEFAULT_CUSTOM_RAMP
        return PhotoSettings(columns=int(self.columns.get_value()),
                             rows=int(self.rows.get_value()),
                             fit='crop' if self.fit.get_selected() == 0 else 'fit',
                             brightness=int(self.brightness.get_value()),
                             contrast=int(self.contrast.get_value()),
                             invert=self.invert.get_active(),
                             ramp=AVAILABLE_RAMPS[self.ramp.get_selected()],
                             custom_ramp=custom,
                             gamma=round(self.gamma.get_value(), 1),
                             edge=int(self.edge.get_value()),
                             blur=int(self.blur.get_value()),
                             sharpen=self.sharpen.get_active(),
                             dither=self.dither.get_active(),
                             posterize=0 if self.posterize.get_selected() == 0 else self.posterize.get_selected() + 1,
                             alpha_background=('white', 'gray', 'black')[self.alpha_background.get_selected()])

    def _schedule_refresh(self, *_unused):
        if self._loading_project or self._pixbuf is None or self._refresh_id is not None:
            return
        self.ascii_toggle.set_active(True)
        self._refresh_id = GLib.timeout_add(80, self._refresh)

    def _refresh(self):
        self._refresh_id = None
        if self._pixbuf is None:
            return GLib.SOURCE_REMOVE
        buf = self._pixbuf
        try:
            artwork = photo_to_ascii(bytes(buf.get_pixels()), buf.get_width(), buf.get_height(),
                                     channels=buf.get_n_channels(),
                                     rowstride=buf.get_rowstride(), settings=self._settings())
        except (ValueError, IndexError) as error:
            self._artwork = ''
            self.fit_preview.queue_draw()
            self.preview.get_buffer().set_text('')
            self.use_button.set_sensitive(False)
            self.save_new_button.set_sensitive(False)
            # An unfinished character ramp is a normal editing state, not a
            # reason to flood the screen with an error toast on every keypress.
            self.status.set_text(_('Adjust your conversion settings: {error}').format(error=error))
            return GLib.SOURCE_REMOVE
        self._artwork = artwork
        self.fit_preview.queue_draw()
        self.preview.get_buffer().set_text(artwork)
        self._update_export()
        self._sync_look()
        if not artwork.strip():
            self.status.set_text(_("The result is blank. Lower the brightness or invert the image."))
            return GLib.SOURCE_REMOVE
        self.status.set_text(_('{columns} columns × {rows} lines · preview updated').format(
            columns=int(self.columns.get_value()), rows=int(self.rows.get_value())))
        return GLib.SOURCE_REMOVE

    def _ensure_latest_preview(self):
        # The user may click Export during the 80 ms debounce. Never export a
        # previous setting while the visible control already shows a new one.
        if self._refresh_id is not None:
            GLib.source_remove(self._refresh_id)
            self._refresh_id = None
            self._refresh()

    def _use_in_editor(self, *_unused):
        self._ensure_latest_preview()
        if self._artwork.strip() and self._on_use is not None:
            self._on_use(self._artwork, self)

    def _save_new(self, *_unused):
        self._ensure_latest_preview()
        if self._closed or not self._artwork.strip() or not self.art_name.get_text().strip() or self._source_bytes is None:
            return
        try:
            reference = save_photo_project(self.config_dir, self.art_name.get_text(),
                                           self._artwork, self._source_bytes,
                                           self._source_extension, self._settings())
        except (OSError, ValueError) as error:
            self._show_error(_('Could not save artwork: {error}').format(error=error))
            return
        if self._on_saved is not None:
            self._on_saved(reference)
            self.close()
            return
        self.status.set_text(_("Saved as {reference}").format(reference=reference))
        self.toasts.add_toast(Adw.Toast.new(_("Saved as {reference}").format(reference=reference)))

    def _show_error(self, message):
        self.status.set_text(message)
        self.toasts.add_toast(Adw.Toast.new(message))

    def _closing(self, *_unused):
        self._closed = True
        if self._refresh_id is not None:
            GLib.source_remove(self._refresh_id)
            self._refresh_id = None
        return False
