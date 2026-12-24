"""Shared libadwaita preference-building primitives.

The settings UI deliberately uses Adw.PreferencesPage/PreferencesGroup and
ActionRow; Gtk widgets remain for specialized controls without an Adw equivalent
(e.g. font chooser, color chooser, terminal animation). This module does not
own configuration or renderer state.
"""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Adw, Pango, Gdk, PangoCairo
from i18n import _


def draw_fitted_artwork(area, cr, width, height, text):
    if not text or width <= 12 or height <= 12:
        return
    # Scale the complete shaped grid, not the image or individual lines.
    layout = area.create_pango_layout(text.rstrip("\n"))
    font = Pango.FontDescription.from_string("Monospace 14")
    layout.set_font_description(font)
    if "│" in text or "║" in text:
        # Some monospace faces add leading outside the box-drawing glyphs.
        # A terminal joins these cells. Overlap the antialiased edge by one pixel.
        sample = area.create_pango_layout("│" if "│" in text else "║")
        sample.set_font_description(font)
        ink, cell = sample.get_extents()
        if cell.height * 0.7 < ink.height <= cell.height:
            layout.set_spacing(ink.height - cell.height - Pango.SCALE)
    w, h = layout.get_pixel_size()
    scale = min((width - 12) / max(w, 1), (height - 12) / max(h, 1))
    cr.save()
    cr.translate((width - w * scale) / 2, (height - h * scale) / 2)
    cr.scale(scale, scale)
    Gdk.cairo_set_source_rgba(cr, area.get_color())
    PangoCairo.show_layout(cr, layout)
    cr.restore()

class SettingsPage(Adw.PreferencesPage):
    """A real libadwaita preferences page with a convenience append method.

    Non-group widgets are given a dedicated group so they receive the same
    readable max-width and adaptive margins as other preference content.
    """

    def append(self, widget):
        if isinstance(widget, Adw.PreferencesGroup):
            self.add(widget)
        else:
            group = Adw.PreferencesGroup()
            group.add(widget)
            self.add(group)


SCROLL_INPUT_TYPES = (Gtk.Scale, Gtk.SpinButton)


class LockablePreferencesGroup(Adw.PreferencesGroup):
    """Preferences group that gives each adjustable control its own padlock.

    Scales and spin buttons change on scroll. Every such control is paired
    with a small flat style padlock in its row. The padlock starts engaged, so
    scrolling past the control cannot alter it; the padlock itself stays
    sensitive so one click unlocks only that control.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.control_locks = {}

    @staticmethod
    def _scroll_controls(widget):
        """Return (control, row) pairs for scroll-sensitive descendants."""
        controls = []

        def visit(node):
            if isinstance(node, SCROLL_INPUT_TYPES):
                parent = node.get_parent()
                while parent is not None and not isinstance(parent, Adw.PreferencesRow):
                    parent = parent.get_parent()
                if parent is not None:
                    controls.append((node, parent))
            child = node.get_first_child()
            while child is not None:
                visit(child)
                child = child.get_next_sibling()

        visit(widget)
        return controls

    def _add_control_lock(self, control, row):
        if control in self.control_locks:
            return
        title = row.get_title() if hasattr(row, "get_title") else ""
        tooltip = (_("Lock {control} to prevent accidental changes").format(control=title) if title
                   else _("Lock this control to prevent accidental changes"))
        lock = Gtk.ToggleButton()
        lock.add_css_class("flat")
        lock.set_valign(Gtk.Align.CENTER)
        lock.set_icon_name("changes-prevent-symbolic")
        lock.set_tooltip_text(tooltip)
        lock.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
        lock.connect("toggled", self._control_lock_toggled, control)
        row.add_suffix(lock)
        control.set_sensitive(False)
        self.control_locks[control] = lock
        # Start locked, matching Riff's preference padlocks.
        lock.set_active(True)

    @staticmethod
    def _control_lock_toggled(button, control):
        locked = button.get_active()
        button.set_icon_name(
            "changes-prevent-symbolic" if locked
            else "changes-allow-symbolic")
        control.set_sensitive(not locked)

    def add(self, row):
        super().add(row)
        for control, control_row in self._scroll_controls(row):
            self._add_control_lock(control, control_row)


def make_lockable_group(title, description=None):
    group = LockablePreferencesGroup(title=title)
    if description:
        group.set_description(description)
    return group


def make_group(title, description=None):
    group = Adw.PreferencesGroup(title=title)
    if description:
        group.set_description(description)
    return group


def action_row(group, title, widget, subtitle=None):
    """Attach a control with a native boxed Adw.ActionRow.

    Existing Gtk control objects are kept intact: save, validation, defaults
    and dirty-state connections remain attached to the exact same object.
    """
    row = Adw.ActionRow(title=title)
    if subtitle:
        row.set_subtitle(subtitle)
    widget.set_valign(Gtk.Align.CENTER)
    # GTK Switch and CheckButton remain keyboard-accessible when their row is
    # activated; non-activatable controls still receive focus normally.
    if isinstance(widget, (Gtk.Switch, Gtk.CheckButton, Gtk.Button)):
        row.set_activatable_widget(widget)
    if isinstance(widget, Gtk.Scale):
        # A hard 220px minimum plus the label and reset action can prevent
        # Preferences from becoming narrow enough for compact navigation.
        # Let the slider grow on large windows but shrink on small ones.
        widget.set_size_request(110, -1)
        widget.set_hexpand(True)
    row.add_suffix(widget)
    group.add(row)
    return row


def append_action(group, title, button_title, callback, subtitle=None):
    button = Gtk.Button(label=button_title)
    button.connect("clicked", callback)
    row = action_row(group, title, button, subtitle)
    return row, button


def compact_status_labels(*labels):
    """Bound long service-state text to one line on narrow native ActionRows.

    Labels remain selectable and their owners expose the full text as a tooltip.
    """
    for indicator in labels:
        indicator.set_single_line_mode(True)
        indicator.set_max_width_chars(24)
        indicator.set_ellipsize(Pango.EllipsizeMode.END)


def set_status_labels(labels, values):
    """Preserve the complete status for selection and hover while showing compact text."""
    for label, value in zip(labels, values, strict=True):
        label.set_text(value)
        label.set_tooltip_text(value)


class AdaptiveControlRow(Adw.PreferencesRow):
    """Native preference row with a full-width control in compact layouts.

    Ordinary ActionRows keep suffixes next to text at every width, making
    font selectors, color swatches and numeric reset actions squeeze labels.
    This remains an Adw.PreferencesRow in the boxed list and reflows its
    label/control boxes only at the Preferences window's breakpoint.
    """

    def __init__(self, title: str, subtitle: str = ""):
        super().__init__(title=title)
        # Controls always get a separate line. A horizontal minimum-size
        # control can keep the window wider than its adaptive breakpoint,
        # causing clipped suffixes even though resize handlers exist.
        self.layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.layout.set_margin_top(12)
        self.layout.set_margin_bottom(12)
        self.layout.set_margin_start(14)
        self.layout.set_margin_end(14)
        captions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                           hexpand=True)
        self.title_label = Gtk.Label(label=title, xalign=0, wrap=True)
        self.title_label.add_css_class("heading")
        self.subtitle_label = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        self.subtitle_label.add_css_class("dim-label")
        self.subtitle_label.set_visible(bool(subtitle))
        captions.append(self.title_label)
        captions.append(self.subtitle_label)
        self.suffix_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.suffix_box.set_halign(Gtk.Align.FILL)
        self.suffix_box.set_hexpand(True)
        self.layout.append(captions)
        self.layout.append(self.suffix_box)
        self.layout.set_hexpand(True)
        self.set_child(self.layout)

    def add_suffix(self, widget):
        widget.set_valign(Gtk.Align.CENTER)
        self.suffix_box.append(widget)

    def set_subtitle(self, subtitle):
        self.subtitle_label.set_text(subtitle)
        self.subtitle_label.set_visible(bool(subtitle))

    def set_title(self, title):
        super().set_title(title)
        self.title_label.set_text(title)


def adaptive_action_row(group, title, widget, subtitle=None):
    row = AdaptiveControlRow(title, subtitle or "")
    if isinstance(widget, Gtk.Scale):
        widget.set_size_request(110, -1)
        widget.set_hexpand(True)
    row.add_suffix(widget)
    group.add(row)
    return row


def adaptive_append_action(group, title, button_title, callback, subtitle=None):
    """Navigation/action buttons below text, rather than clipped row suffixes."""
    button = Gtk.Button(label=button_title)
    button.connect("clicked", callback)
    row = adaptive_action_row(group, title, button, subtitle)
    return row, button


def center_string_dropdown(dropdown, minimum_width=155):
    """Fill each filter slot and center the visible and popup labels.

    GTK4 DropDown's standard string factory left-aligns both views, leaving
    excess space on wide filter rows. A list-item factory lets the selected
    label and every popup entry use the full allocated width. The model and
    selected indexes stay unchanged.
    """
    factory = Gtk.SignalListItemFactory()

    def setup(_factory, item):
        label = Gtk.Label(xalign=0.5, hexpand=True)
        label.set_halign(Gtk.Align.FILL)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        item.set_child(label)

    def bind(_factory, item):
        value = item.get_item()
        item.get_child().set_text(value.get_string() if isinstance(value, Gtk.StringObject) else '')

    factory.connect('setup', setup)
    factory.connect('bind', bind)
    dropdown.set_factory(factory)
    dropdown.set_list_factory(factory)
    dropdown.set_hexpand(True)
    dropdown.set_halign(Gtk.Align.FILL)
    dropdown.set_size_request(minimum_width, -1)
    return dropdown
