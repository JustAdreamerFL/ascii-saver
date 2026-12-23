"""Native, self-contained text editor for a selected ASCII artwork file."""
from __future__ import annotations
from pathlib import Path
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Pango, Gdk, Gio
from window_shortcuts import install_close_shortcuts, install_save_shortcut
from artwork_editor_io import read_artwork, save_artwork, editor_close_message
from artwork_retouch import paint_at, paint_selection, mirror_selection, flip_selection, validate_ink
from artwork_canvas_view import AsciiCanvas
from photo_project import reference_for_artwork
from i18n import _


def present_open_artwork(path):
    """All entry points must share one undo history for a given file."""
    target = path.resolve()
    for window in Gtk.Window.list_toplevels():
        if isinstance(window, ArtworkEditor) and window.get_visible() and window.path and window.path.resolve() == target:
            window.present()
            return True
    return False


class ArtworkEditor(Adw.Window):
    def __init__(self, parent, path: Path | None, on_finished=None, config_dir=None, *, on_created=None):
        name = path.name if path else _("Untitled")
        super().__init__(transient_for=parent, title=f"{_('Edit Artwork')} · {name}")
        self._on_created = on_created
        self.compact_title = Adw.WindowTitle(title=name)
        self.close_keys = install_close_shortcuts(self, Gtk, Gdk)
        self.set_default_size(850, 650)
        self.path = path
        # A preferences window can supply the exact XDG configuration root.
        # Legacy callers infer it from the current artwork location.
        self.config_dir = Path(config_dir) if config_dir is not None else (
            path.parent.parent if path.parent.name == "artworks" else path.parent)
        self.original_text = read_artwork(path) if path else ""
        if parent is not None:
            self.set_application(parent.get_application())
        self._on_finished = on_finished
        self._saved_count = 0
        self._discarded_edits = False
        self._close_confirmed = False
        self._close_dialog_open = False
        self._reported_close = False
        self._canvas_commit_in_progress = False
        self._templates_window = None
        self._photo_window = None
        self._library_window = None
        # The built-in editor must not silently discard edits on Escape,
        # Cancel, or the window-manager Close action.
        self.connect("close-request", self._close_requested)
        self.editor_pages = Adw.ViewStack()

        toolbar = Adw.ToolbarView()
        self.set_size_request(360, 360)
        compact = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        self._build_header(toolbar, compact)
        self._build_tools(toolbar, compact)
        self.add_breakpoint(compact)
        self._build_editor(toolbar)
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(toolbar)
        self.set_content(self.toasts)
        install_save_shortcut(self, Gtk, Gdk, self._save_shortcut)
        self._changed()
        self._sync_retouch_history()
        # A visual editor should open as a visual editor, not a hidden text area.
        # Oversized or non-cell-width artwork gracefully remains in Text mode.
        self.editor_pages.set_visible_child_name("canvas")
        self.editor_pages.connect("notify::visible-child", self._view_page_changed)
        self._view_page_changed()

    def _build_header(self, toolbar, compact):
        header = Adw.HeaderBar()
        self.retouch_undo = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=_("Undo"))
        self.retouch_redo = Gtk.Button(icon_name="edit-redo-symbolic", tooltip_text=_("Redo"))
        self.retouch_undo.connect("clicked", self._undo_edit)
        self.retouch_redo.connect("clicked", self._redo_edit)
        header.pack_start(self.retouch_undo)
        header.pack_start(self.retouch_redo)
        switcher = Adw.ViewSwitcher(stack=self.editor_pages)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        compact.add_setter(header, "title-widget", self.compact_title)
        self._saved_photo_reference = reference_for_artwork(self.config_dir, self.path) if self.path else None
        # Secondary actions live in one primary menu instead of crowding the
        # header with label-only buttons.
        menu = Gio.Menu()
        menu.append(_("Explore Styles"), "win.explore-styles")
        menu.append(_("Photo to ASCII"), "win.photo-to-ascii")
        if self._saved_photo_reference is not None:
            menu.append(_("Reopen Photo"), "win.reopen-photo")
        menu.append(_("My Artwork"), "win.my-artwork")
        actions = Gio.SimpleActionGroup()
        for name, callback in (("explore-styles", self._open_templates),
                               ("photo-to-ascii", self._open_photo),
                               ("reopen-photo", self._reopen_photo),
                               ("my-artwork", self._open_library)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            actions.add_action(action)
        self.insert_action_group("win", actions)
        menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        menu_button.set_tooltip_text(_("Main Menu"))
        save = Gtk.Button(label=_("Save"))
        save.add_css_class("suggested-action")
        save.set_tooltip_text(_("Save the artwork to its file"))
        save.connect("clicked", self._save)
        self.save_button = save
        header.pack_end(menu_button)
        header.pack_end(save)
        toolbar.add_top_bar(header)

        small_switcher = Adw.ViewSwitcher(stack=self.editor_pages, visible=False)
        small_switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        compact.add_setter(small_switcher, "visible", True)
        toolbar.add_top_bar(small_switcher)

    def _build_tools(self, toolbar, compact):
        tools = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=4, margin_bottom=8)
        compact.add_setter(tools, "orientation", Gtk.Orientation.VERTICAL)
        toolbar.add_top_bar(tools)
        primary = Gtk.Box(spacing=6)
        tools.append(primary)
        brush_title = Gtk.Label(label=_("Brush"))
        primary.append(brush_title)
        compact.add_setter(brush_title, "visible", False)
        brush = Gtk.Box(css_classes=["linked"])
        self.canvas_ink = Gtk.Entry(text="@", max_length=1, width_chars=2, max_width_chars=2,
                                    xalign=0.5, overwrite_mode=True)
        self.ink_entry = self.canvas_ink
        self.canvas_ink.add_css_class("monospace")
        self.canvas_ink.set_tooltip_text(_("One printable character"))
        self.canvas_ink.connect("activate", lambda *_: self._restore_editing_focus())
        ink_keys = Gtk.EventControllerKey()
        ink_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ink_keys.connect("key-pressed", self._type_ink)
        self.canvas_ink.add_controller(ink_keys)
        brush.append(self.canvas_ink)
        palette = Gtk.MenuButton(tooltip_text=_("Brush"))
        palette.set_popover(self._brush_palette())
        brush.append(palette)
        primary.append(brush)
        self.canvas_erase = Gtk.ToggleButton(label=_("Erase"))
        self.canvas_erase.set_tooltip_text(_("Replace painted characters with spaces while dragging"))
        self.canvas_erase.connect("clicked", lambda *_: self._restore_editing_focus())
        self.canvas_ink.connect("changed", self._ink_changed)
        primary.append(self.canvas_erase)
        self.canvas_select = Gtk.ToggleButton(label=_("Select & Move"))
        self.canvas_select.set_tooltip_text(_("Drag to select, then drag inside the selection to move it."))
        self.canvas_select.connect("toggled", self._select_mode)
        self.canvas_erase.connect("toggled", self._erase_mode)
        primary.append(self.canvas_select)
        self.paint = Gtk.Button(label=_("Paint"))
        self.paint.connect("clicked", self._paint_ink)
        primary.append(self.paint)
        self.erase = Gtk.Button(label=_("Erase"))
        self.erase.connect("clicked", self._erase_ink)
        primary.append(self.erase)

        self.text_controls = Gtk.Box(spacing=6, hexpand=True, halign=Gtk.Align.END)
        self.mirror = Gtk.Button(label=_("Mirror Selection"))
        self.mirror.connect("clicked", lambda *_: self._transform_selection(mirror_selection))
        self.flip = Gtk.Button(label=_("Flip Selection"))
        self.flip.connect("clicked", lambda *_: self._transform_selection(flip_selection))
        self.text_controls.append(self.mirror)
        self.text_controls.append(self.flip)
        tools.append(self.text_controls)

        self.canvas_controls = Gtk.Box(spacing=10, hexpand=True, halign=Gtk.Align.END)
        for group in (self.canvas_controls, self.text_controls):
            compact.add_setter(group, "halign", Gtk.Align.START)
        tools.append(self.canvas_controls)
        self._canvas_zoom_levels = (75, 100, 125, 150, 200)
        self.canvas_zoom = Gtk.DropDown.new_from_strings(
            [f"{amount}%" for amount in self._canvas_zoom_levels])
        self.canvas_zoom.set_selected(1)
        self.canvas_zoom.set_tooltip_text(_("Zoom"))
        self.canvas_zoom.connect("notify::selected", self._canvas_zoom_changed)
        self.canvas_controls.append(self.canvas_zoom)
        self.canvas_grid = Gtk.CheckButton(label=_("Grid"))
        self.canvas_grid.set_active(True)
        self.canvas_grid.connect("toggled", self._canvas_grid_toggled)
        self.canvas_controls.append(self.canvas_grid)
        self.canvas_workspace = Gtk.MenuButton(label=_("Work area"))
        self.canvas_workspace.set_popover(self._workspace_popover())
        self.canvas_controls.append(self.canvas_workspace)

        status = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6,
                         css_classes=["caption", "dim-label"])
        self.filename = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=26,
                                  tooltip_text=str(self.path) if self.path else None)
        status.append(self.filename)
        compact.add_setter(self.filename, "visible", False)
        self.canvas_hint = Gtk.Label(xalign=1, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.canvas_hint.set_wrap(True)
        self.canvas_hint.set_lines(2)
        status.append(self.canvas_hint)
        toolbar.add_bottom_bar(status)

    def _select_mode(self, button):
        if button.get_active():
            self.canvas_erase.set_active(False)
        self.canvas_view.set_selecting(button.get_active())

    def _erase_mode(self, button):
        if button.get_active():
            self.canvas_select.set_active(False)

    def _brush_palette(self):
        popover = Gtk.Popover()
        grid = Gtk.Grid(row_spacing=4, column_spacing=4, margin_top=8, margin_bottom=8,
                        margin_start=8, margin_end=8, column_homogeneous=True)
        for row, symbols in enumerate(("@#*+=-", ".:/\\|_", "░▒▓█▀▄", "╭─╮┌┬┐", "╰│╯└┴┘")):
            for col, char in enumerate(symbols):
                button = Gtk.Button(label=char, css_classes=["monospace", "flat"])
                button.set_tooltip_text(_("Use {glyph} as ink").format(glyph=char))
                button.connect("clicked", self._choose_ink, popover)
                grid.attach(button, col, row, 1, 1)
        popover.set_child(grid)
        return popover

    def _choose_ink(self, button, popover):
        self.canvas_select.set_active(False)
        self.canvas_ink.set_text(button.get_label())
        self.canvas_erase.set_active(False)
        popover.popdown()
        self._restore_editing_focus()

    def _type_ink(self, _controller, keyval, _code, state):
        # A one-cell brush always replaces the previous glyph, even at the end.
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK):
            return False
        glyph = chr(Gdk.keyval_to_unicode(keyval))
        if not glyph.isprintable():
            return False
        self.canvas_ink.set_text(glyph)
        self.canvas_ink.select_region(0, -1)
        return True

    def _ink_changed(self, entry):
        try:
            validate_ink(entry.get_text())
        except ValueError:
            entry.add_css_class("error")
            self.paint.set_sensitive(False)
        else:
            entry.remove_css_class("error")
            self.canvas_erase.set_active(False)
            self.canvas_select.set_active(False)
            self.paint.set_sensitive(True)

    def _workspace_popover(self):
        workspace_popover = Gtk.Popover()
        workspace_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for margin in ("top", "bottom", "start", "end"):
            getattr(workspace_panel, f"set_margin_{margin}")(12)
        workspace_panel.append(Gtk.Label(label=_("Drawing work area"), xalign=0))
        workspace_panel.append(Gtk.Label(
            label=_("Unpainted cells are not saved. Existing art is never cropped."),
            xalign=0, wrap=True))
        self.canvas_columns = Gtk.SpinButton.new_with_range(48, 200, 1)
        self.canvas_rows = Gtk.SpinButton.new_with_range(18, 100, 1)
        for title, spin in ((_("Columns"), self.canvas_columns), (_("Rows"), self.canvas_rows)):
            size_row = Gtk.Box(spacing=8)
            size_row.append(Gtk.Label(label=title, xalign=0, hexpand=True))
            size_row.append(spin)
            workspace_panel.append(size_row)
        size_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        apply_workspace = Gtk.Button(label=_("Apply size"))
        apply_workspace.add_css_class("suggested-action")
        apply_workspace.connect("clicked", self._canvas_workspace_apply)
        size_buttons.append(apply_workspace)
        fit_workspace = Gtk.Button(label=_("Fit to artwork"))
        fit_workspace.connect("clicked", self._canvas_workspace_fit)
        size_buttons.append(fit_workspace)
        workspace_panel.append(size_buttons)
        workspace_popover.set_child(workspace_panel)
        return workspace_popover

    def _build_editor(self, toolbar):
        self.editor = Gtk.TextView(monospace=True, left_margin=18, right_margin=18,
                                   top_margin=18, bottom_margin=18)
        self.editor.set_wrap_mode(Gtk.WrapMode.NONE)
        buffer = self.editor.get_buffer()
        buffer.set_text(self.original_text)
        # GTK native undo groups brush actions without making a new file write.
        buffer.set_enable_undo(True)
        buffer.set_max_undo_levels(80)
        buffer.connect("notify::has-selection", self._selection_changed)
        self._selection_changed(buffer)
        buffer.connect("changed", self._changed)
        buffer.connect("notify::can-undo", self._sync_retouch_history)
        buffer.connect("notify::can-redo", self._sync_retouch_history)
        scroller = Gtk.ScrolledWindow(hexpand=True, vexpand=True)
        scroller.set_child(self.editor)
        self.canvas_view = AsciiCanvas(
            buffer,
            get_ink=self.canvas_ink.get_text,
            is_erasing=self.canvas_erase.get_active,
            on_commit=self._commit_canvas_stroke,
            on_error=self._canvas_error,
            on_undo=self._undo_edit,
            on_redo=self._redo_edit,
            on_position=self._canvas_position_changed,
        )
        self.editor_pages.add_titled(scroller, "text", _("Text"))
        self.editor_pages.add_titled(self.canvas_view, "canvas", _("Canvas"))
        self.editor_pages.set_visible_child_name("text")
        toolbar.set_content(self.editor_pages)
        buffer.connect("changed", self._canvas_text_changed)

    def _selection_changed(self, buffer, *_unused):
        selected = buffer.get_has_selection()
        self.mirror.set_sensitive(selected)
        self.flip.set_sensitive(selected)

    def _canvas_position_changed(self, cell):
        if self.canvas_select.get_active():
            rect = self.canvas_view.selection
            hint = (_("{w} × {h} · Drag or use arrows to move · Esc cancels").format(w=rect[2], h=rect[3])
                    if rect else _("Drag or use Shift + arrows to select"))
            self.canvas_hint.set_text(hint)
            self.canvas_hint.set_tooltip_text(hint)
            return
        help_text = _("Arrows move · Space paints · Delete erases")
        if cell is None:
            self.canvas_hint.set_text(help_text)
        else:
            col, row = cell
            self.canvas_hint.set_text(
                _("Cell {column}, {row} · {help}").format(
                    column=col + 1, row=row + 1, help=help_text))
        self.canvas_hint.set_tooltip_text(self.canvas_hint.get_text())

    def _canvas_zoom_changed(self, _dropdown, _parameter):
        if hasattr(self, "canvas_view"):
            self.canvas_view.set_zoom(
                self._canvas_zoom_levels[self.canvas_zoom.get_selected()])

    def _canvas_grid_toggled(self, _button):
        if hasattr(self, "canvas_view"):
            self.canvas_view.set_grid_visible(self.canvas_grid.get_active())

    def _canvas_workspace_apply(self, *_unused):
        if not hasattr(self, "canvas_view"):
            return
        try:
            self.canvas_view.set_workspace(
                self.canvas_columns.get_value_as_int(), self.canvas_rows.get_value_as_int())
        except ValueError as error:
            self._canvas_error(str(error))
            return
        # The actual drawing area cannot be smaller than existing artwork.
        self._sync_canvas_dimensions()
        self.canvas_workspace.get_popover().popdown()

    def _canvas_workspace_fit(self, *_unused):
        self.canvas_view.fit_workspace()
        self._sync_canvas_dimensions()
        self.canvas_workspace.get_popover().popdown()

    def _sync_canvas_dimensions(self):
        shape = self.canvas_view.shape
        if shape is not None:
            self.canvas_columns.set_value(shape.cols)
            self.canvas_rows.set_value(shape.rows)

    def _view_page_changed(self, *_unused):
        drawing = self.editor_pages.get_visible_child_name() == "canvas"
        if drawing and not self.canvas_view.refresh():
            self.editor_pages.set_visible_child_name("text")
            return
        self.canvas_select.set_visible(drawing)
        self.canvas_erase.set_visible(drawing)
        self.paint.set_visible(not drawing)
        self.erase.set_visible(not drawing)
        self.canvas_hint.set_visible(drawing)
        self.canvas_controls.set_visible(drawing)
        self.text_controls.set_visible(not drawing)
        if drawing:
            self._sync_canvas_dimensions()
            self._canvas_position_changed(None)
            self.canvas_view.canvas.grab_focus()
        else:
            self.canvas_select.set_active(False)
            self.canvas_view.cancel_stroke()
            self._canvas_position_changed(None)
            self.editor.grab_focus()

    def _canvas_error(self, message):
        self.toasts.add_toast(Adw.Toast.new(message))

    def _canvas_text_changed(self, *_unused):
        # Gtk.TextBuffer emits changed on both delete and insert. Do not draw
        # the incomplete buffer in the middle of a grouped canvas edit.
        if self._canvas_commit_in_progress:
            return
        if self.editor_pages.get_visible_child_name() == "canvas":
            if not self.canvas_view.refresh():
                self.editor_pages.set_visible_child_name("text")
            else:
                self._sync_canvas_dimensions()

    def _commit_canvas_stroke(self, updated):
        """Commit only the changed text span as one native GTK Undo step.

        This preserves unrelated text marks and prevents a transient empty
        buffer from resetting Canvas navigation during multi-cell painting.
        """
        buf = self.editor.get_buffer()
        original = self._text()
        if updated == original:
            return
        prefix = 0
        while (prefix < len(original) and prefix < len(updated)
               and original[prefix] == updated[prefix]):
            prefix += 1
        suffix = 0
        while (suffix < len(original) - prefix and suffix < len(updated) - prefix
               and original[len(original) - 1 - suffix] == updated[len(updated) - 1 - suffix]):
            suffix += 1
        old_end = len(original) - suffix
        new_end = len(updated) - suffix
        self._canvas_commit_in_progress = True
        buf.begin_user_action()
        try:
            if old_end > prefix:
                buf.delete(buf.get_iter_at_offset(prefix), buf.get_iter_at_offset(old_end))
            if new_end > prefix:
                buf.insert(buf.get_iter_at_offset(prefix), updated[prefix:new_end])
        finally:
            buf.end_user_action()
            self._canvas_commit_in_progress = False
        self._canvas_text_changed()

    def _sync_retouch_history(self, *_unused):
        buf = self.editor.get_buffer()
        self.retouch_undo.set_sensitive(buf.get_can_undo())
        self.retouch_redo.set_sensitive(buf.get_can_redo())

    def _undo_edit(self, *_unused):
        buf = self.editor.get_buffer()
        if buf.get_can_undo():
            self.canvas_view.cancel_stroke()
            self.canvas_view.clear_selection()
            buf.undo()
        self._restore_editing_focus()

    def _redo_edit(self, *_unused):
        buf = self.editor.get_buffer()
        if buf.get_can_redo():
            self.canvas_view.cancel_stroke()
            self.canvas_view.clear_selection()
            buf.redo()
        self._restore_editing_focus()

    def _restore_editing_focus(self):
        if self.editor_pages.get_visible_child_name() == "canvas":
            self.canvas_view.canvas.grab_focus()
        else:
            self.editor.grab_focus()

    def _paint_ink(self, *_unused):
        self._paint_cell(erase=False)

    def _erase_ink(self, *_unused):
        self._paint_cell(erase=True)

    def _paint_cell(self, *, erase: bool):
        buf = self.editor.get_buffer()
        if buf.get_has_selection():
            start, end = buf.get_selection_bounds()
            original = buf.get_text(start, end, False)
            try:
                updated = paint_selection(original, self.ink_entry.get_text(), erase=erase)
            except ValueError as error:
                self.toasts.add_toast(Adw.Toast.new(str(error)))
                return
            if updated != original:
                start_offset = start.get_offset()
                buf.begin_user_action()
                try:
                    buf.delete(start, end)
                    buf.insert(buf.get_iter_at_offset(start_offset), updated)
                finally:
                    buf.end_user_action()
                buf.select_range(buf.get_iter_at_offset(start_offset + len(updated)),
                                 buf.get_iter_at_offset(start_offset))
            self.editor.grab_focus()
            return
        offset = buf.get_iter_at_mark(buf.get_insert()).get_offset()
        try:
            glyph = ' ' if erase else validate_ink(self.ink_entry.get_text())
            old = self._text()
            updated, next_offset = paint_at(old, offset, glyph, erase=erase)
        except ValueError as error:
            self.toasts.add_toast(Adw.Toast.new(str(error)))
            return
        if updated == old:
            self.editor.grab_focus()
            return
        # Single-cell changes rather than set_text(): every click is undoable.
        buf.begin_user_action()
        try:
            if offset < len(old) and old[offset] not in '\r\n':
                buf.delete(buf.get_iter_at_offset(offset), buf.get_iter_at_offset(offset + 1))
            buf.insert(buf.get_iter_at_offset(offset), glyph)
        finally:
            buf.end_user_action()
        buf.place_cursor(buf.get_iter_at_offset(next_offset))
        self.editor.grab_focus()

    def _transform_selection(self, operation):
        buf = self.editor.get_buffer()
        if not buf.get_has_selection():
            self.toasts.add_toast(Adw.Toast.new(_("Select artwork text first.")))
            return
        start, end = buf.get_selection_bounds()
        original = buf.get_text(start, end, False)
        try:
            transformed = operation(original)
        except ValueError as error:
            self.toasts.add_toast(Adw.Toast.new(str(error)))
            return
        if transformed == original:
            return
        start_offset = start.get_offset()
        buf.begin_user_action()
        try:
            buf.delete(start, end)
            buf.insert(buf.get_iter_at_offset(start_offset), transformed)
        finally:
            buf.end_user_action()
        buf.select_range(buf.get_iter_at_offset(start_offset + len(transformed)),
                         buf.get_iter_at_offset(start_offset))
        self.editor.grab_focus()

    def _open_library(self, *_unused):
        from artwork_library_view import ArtworkLibraryWindow
        parent = self.get_transient_for()
        if hasattr(parent, "_open_artwork_library"):
            reference = self.path.resolve().relative_to(self.config_dir.resolve()).as_posix() if self.path else None
            library = getattr(parent, "artwork_page", None)
            target = library._target if library and library._selected_reference == reference else None
            parent._open_artwork_library(target=target, reference=reference)
            return
        if self._library_window is not None:
            self._library_window.present()
            return
        window = ArtworkLibraryWindow(self, self.config_dir)
        # Sibling windows can be raised independently when reopening this file.
        window.set_transient_for(self.get_transient_for())
        self._library_window = window
        window.connect("close-request", self._library_closed)
        window.present()

    def _library_closed(self, *_unused):
        self._library_window = None
        return False

    def _open_photo(self, *_unused):
        from photo_ascii_view import PhotoAsciiWindow
        if self._photo_window is not None:
            self._photo_window.present()
            return
        window = PhotoAsciiWindow(self, self.config_dir, self._use_photo, on_saved=self._photo_saved)
        self._photo_window = window
        window.connect("close-request", self._photo_closed)
        window.present()

    def _reopen_photo(self, *_unused):
        # An existing conversion window may contain unsaved adjustments; do
        # not silently reset them when this button is clicked twice.
        if self._photo_window is not None:
            self._photo_window.present()
            return
        from photo_ascii_view import PhotoAsciiWindow
        window = PhotoAsciiWindow(self, self.config_dir, self._use_photo,
                                  saved_reference=self._saved_photo_reference, on_saved=self._photo_saved)
        self._photo_window = window
        window.connect("close-request", self._photo_closed)
        window.present()

    def _photo_saved(self, reference):
        # Save Copy creates a separate project, never a new version of this buffer.
        parent = self.get_transient_for()
        if hasattr(parent, "_open_artwork_library"):
            library = getattr(parent, "artwork_page", None)
            target = library._target if library else None
            parent._open_artwork_library(target=target, reference=reference)
            parent.artwork_page.toasts.add_toast(
                Adw.Toast.new(_("Saved in My Artwork. Choose a display and press Apply.")))
        else:
            self._open_library()
            self._library_window.page._show_added(reference)

    def _photo_closed(self, *_unused):
        self._photo_window = None
        return False

    def _use_photo(self, artwork: str, window):
        # Conversion is never an implicit write. Respect unsaved edits exactly
        # as the template picker does.
        from types import SimpleNamespace
        template = SimpleNamespace(artwork=artwork)
        if self._text() != self.original_text:
            self._confirm_photo_replace(template, window)
            return
        self._replace_with_template(template, window)

    def _confirm_photo_replace(self, template, window):
        self._confirm(
            _("Replace unsaved edits?"),
            _("The converted photo will replace your current text. "
              "The original image and artwork file remain unchanged until Save."),
            "replace", _("Use Converted Photo"),
            lambda _dialog, response: (self._replace_with_template(template, window)
                                       if response == "replace" else None), parent=window)

    def _open_templates(self, *_unused):
        from artwork_templates_view import ArtworkTemplatesWindow
        if self._templates_window is not None:
            self._templates_window.present()
            return
        picker = ArtworkTemplatesWindow(self, self._use_template)
        self._templates_window = picker
        picker.connect("close-request", self._templates_closed)
        picker.present()

    def _templates_closed(self, *_unused):
        self._templates_window = None
        return False

    def _use_template(self, template, picker):
        # Replacing a dirty buffer must not silently destroy work; template
        # insertion is local until the existing Save button writes to disk.
        if self._text() != self.original_text:
            self._confirm_template_replace(template, picker)
            return
        self._replace_with_template(template, picker)

    def _replace_with_template(self, template, picker):
        self.canvas_view.cancel_stroke()
        self.canvas_view.clear_selection()
        self._commit_canvas_stroke(template.artwork)
        picker.close()
        self._restore_editing_focus()

    def _confirm_template_replace(self, template, picker):
        self._confirm(
            _("Replace unsaved edits?"),
            _("The chosen template will replace the current text. "
              "Your file stays unchanged until Save."),
            "replace", _("Use Template"),
            lambda _dialog, response: (self._replace_with_template(template, picker)
                                       if response == "replace" else None), parent=picker)

    def _text(self):
        buf = self.editor.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def _changed(self, *_unused):
        dirty = self._text() != self.original_text
        self.save_button.set_sensitive(dirty)
        self.filename.set_text(("● " if dirty else "") + self.compact_title.get_title())

    def cancel_active_stroke(self):
        return self.canvas_view.escape()

    def _save_shortcut(self):
        if self.get_visible_dialog() is None and self.save_button.get_sensitive():
            self._save()

    def _save_new(self, dialog, response):
        if response != "save":
            return
        from artwork_library import save_generated_artwork
        content = self._text()
        try:
            ref = save_generated_artwork(self.config_dir, self.new_name.get_text().strip(), content)
        except (ValueError, OSError) as error:
            self.toasts.add_toast(Adw.Toast.new(_("Could not save artwork: {error}").format(error=error)))
            return
        self.path = self.config_dir / ref
        self.compact_title.set_title(self.path.name)
        self.set_title(f"{_('Edit Artwork')} · {self.path.name}")
        self.filename.set_tooltip_text(str(self.path))
        if self._on_created:
            self._on_created(ref)
            self._on_created = None
        self._saved(content)

    def _save(self, *_unused):
        content = self._text()
        if self.path is None:
            if not content.strip():
                self.toasts.add_toast(Adw.Toast.new(_("Draw or type something before saving.")))
                return
            dialog = Adw.AlertDialog.new(_("Save Artwork"), _("Save a new file in My Artwork."))
            self.new_name = Gtk.Entry(placeholder_text=_("Artwork name"), activates_default=True)
            dialog.set_extra_child(self.new_name)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("save", _("Save"))
            dialog.set_close_response("cancel")
            dialog.set_default_response("save")
            dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_response_enabled("save", False)
            self.new_name.connect("changed", lambda e: dialog.set_response_enabled("save", bool(e.get_text().strip())))
            dialog.connect("response", self._save_new)
            dialog.present(self)
            self.new_name.grab_focus()
            return
        try:
            save_artwork(self.path, content)
        except OSError as error:
            self.toasts.add_toast(Adw.Toast.new(
                _("Could not save artwork: {error}").format(error=error)))
            return
        self._saved(content)

    def _saved(self, content):
        self.original_text = content
        self._saved_count += 1
        self._changed()
        toast = Adw.Toast.new(_("Artwork saved."))
        if hasattr(self.get_transient_for(), "_open_artwork_library"):
            toast.set_button_label(_("Apply to…"))
            toast.connect("button-clicked", self._open_library)
        self.toasts.add_toast(toast)
        for window in Gtk.Window.list_toplevels():
            if window.get_visible() and hasattr(window, "artwork_saved"):
                window.artwork_saved(self.path)

    def _close_requested(self, *_unused):
        if self._text() != self.original_text and not self._close_confirmed:
            if not self._close_dialog_open:
                self._confirm_discard()
            return True
        if not self._reported_close:
            if hasattr(self, "_templates_window") and self._templates_window is not None:
                self._templates_window.close()
            if hasattr(self, "_photo_window") and self._photo_window is not None:
                self._photo_window.close()
            self._reported_close = True
            message = editor_close_message(self._saved_count, self._discarded_edits)
            if self._on_finished is not None:
                self._on_finished(message)
        return False

    def _confirm(self, heading, detail, response_id, response_label, on_response, *, parent=None):
        """Show one destructive confirmation; older libadwaita has no AlertDialog."""
        if hasattr(Adw, "AlertDialog"):
            dialog = Adw.AlertDialog.new(heading, detail)
            modern = True
        else:
            dialog = Adw.MessageDialog.new(parent or self, heading, detail)
            modern = False
        dialog.add_response("keep", _("Keep editing"))
        dialog.add_response(response_id, response_label)
        dialog.set_default_response("keep")
        dialog.set_close_response("keep")
        dialog.set_response_appearance(response_id, Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", on_response)
        if modern:
            dialog.present(parent or self)
        else:
            dialog.present()

    def _confirm_discard(self):
        self._close_dialog_open = True
        self._confirm(
            _("Discard unsaved edits?"),
            _("Changes that were not saved to the artwork file will be lost."),
            "discard", _("Discard"), self._discard_response)

    def _discard_response(self, _dialog, response):
        self._close_dialog_open = False
        if response == "discard":
            self._discarded_edits = True
            self._close_confirmed = True
            self.close()
