"""Adaptive single-window shell shared by the Home and preference views."""
from __future__ import annotations
import sys
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
from adwaita_ui import SettingsPage
from build_channel import development_build
from i18n import _, N_

# One ordered page list shared by the view stack, the sidebar and the compact
# selector. The Effect Library and Artwork are pages of this window,
# not separate toplevels, so they are listed here like every other section.
# N_ marks each title for extraction; _() translates it when the window is built.
PAGES = (
    ("home", N_("Home"), "go-home-symbolic"),
    ("general", N_("Playback"), "preferences-system-symbolic"),
    ("appearance", N_("Appearance"), "applications-graphics-symbolic"),
    ("artwork", N_("Artwork"), "image-x-generic-symbolic"),
    ("displays", N_("Displays"), "video-display-symbolic"),
    ("animations", N_("Animations"), "media-playlist-shuffle-symbolic"),
    ("library", N_("Effect Library"), "view-grid-symbolic"),
    ("tools", N_("Tools"), "applications-utilities-symbolic"),
)
# Pages built by the shell itself; the library and artwork pages fill their
# own content from their editors.
SHELL_PAGES = tuple(name for name, _title, _icon in PAGES if name not in ("library", "artwork"))

class ShellBuilderMixin:
    def _make_shell(self):
        if sys.platform == "win32":
            # GTK's width is in logical pixels, the sidebar threshold in scaled points.
            width = max(1180, round(Adw.length_unit_to_px(Adw.LengthUnit.SP, 960, self.get_settings())))
            self.set_default_size(width, 720)
        else:
            self.set_default_size(1050, 700)
        self.set_size_request(360, 320)
        self._loading_preferences = True
        self._pending_changes = False
        self._closed = False

        # Native libadwaita pages with a single compact selector.
        # Avoid forcing a minimum width on narrow/tiled desktops.
        self.sections = Adw.ViewStack()
        self.sections.set_hhomogeneous(False)
        self._page_boxes = {}
        for name, title, icon in PAGES:
            if name not in SHELL_PAGES:
                continue
            page = SettingsPage()
            page.set_title(_(title))
            page.set_icon_name(icon)
            page_info = self.sections.add_titled(page, name, _(title))
            page_info.set_icon_name(icon)
            self._page_boxes[name] = page

        # The Home page shows renderer/watchdog process state. Configuration
        # pages remain settings-only.

        # Save / Discard live outside page scroll and appear only when dirty.
        self.unsaved_banner = Gtk.Revealer()
        banner_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        banner_row.add_css_class("unsaved-banner")
        banner_row.set_halign(Gtk.Align.END)
        banner_row.set_margin_start(12)
        banner_row.set_margin_end(12)
        banner_row.set_margin_top(8)
        banner_row.set_margin_bottom(8)
        # This action bar should never require a long descriptive label.
        # Hide the legacy label so Save/Discard fit even at 360sp.
        self.banner_label = Gtk.Label(label=_("Unsaved changes"), xalign=0, hexpand=False)
        self.banner_label.set_visible(False)
        self.banner_discard = Gtk.Button(label=_("Discard"))
        self.banner_discard.connect("clicked", self._discard_changes)
        banner_save = Gtk.Button(label=_("Save"))
        banner_save.add_css_class("suggested-action")
        banner_save.connect("clicked", self._on_save)
        banner_row.append(self.banner_discard)
        banner_row.append(banner_save)
        self.unsaved_banner.set_child(banner_row)
        # Only one bar, hidden when clean. No permanent saved-state placeholder.
        self.unsaved_banner.set_reveal_child(False)
        self.unsaved_banner.set_visible(False)
        self.changes_tray = self.unsaved_banner

    def _make_navigation(self):
        """Single category selector, independent of the window minimum width.

        Several header tabs and an icon-based view switcher can force a
        minimum width greater than the available monitor space. That prevents
        the narrow breakpoint from ever activating and clips settings
        horizontally. Prefer one keyboard-accessible selector with the
        current page name.
        """
        names = tuple(name for name, _title, _icon in PAGES)
        titles = tuple(_(title) for _name, title, _icon in PAGES)
        self.compact_categories = Gtk.DropDown.new_from_strings(list(titles))
        self.compact_categories.set_tooltip_text(_("Choose preferences section"))
        self.compact_categories.set_size_request(150, -1)
        self._categories_sync = False

        def select_section(dropdown, *_args):
            if self._categories_sync:
                return
            index = dropdown.get_selected()
            if 0 <= index < len(names):
                self.sections.set_visible_child_name(names[index])

        def reflect_section(stack, *_args):
            selected = stack.get_visible_child_name()
            if selected in names:
                self._categories_sync = True
                try:
                    self.compact_categories.set_selected(names.index(selected))
                    self.navigation_list.select_row(self.navigation_rows[names.index(selected)])
                finally:
                    self._categories_sync = False

        self.compact_categories.connect("notify::selected", select_section)
        # Desktop sidebar and compact selector share the same ViewStack.
        self.wide_sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.wide_sidebar.set_size_request(180, -1)
        self.wide_sidebar.set_margin_top(18)
        self.wide_sidebar.set_margin_start(12)
        self.wide_sidebar.set_margin_end(8)
        self.wide_sidebar_revealer = Gtk.Revealer()
        self.wide_sidebar_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_RIGHT)
        self.wide_sidebar_revealer.set_transition_duration(220)
        self.wide_sidebar_revealer.set_reveal_child(False)
        self.wide_sidebar_revealer.set_child(self.wide_sidebar)
        self.navigation_list = Gtk.ListBox()
        self.navigation_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.navigation_list.add_css_class("navigation-sidebar")
        self.navigation_rows = []
        for label in titles:
            row = Gtk.ListBoxRow()
            row.set_child(Gtk.Label(label=label, xalign=0, margin_start=12,
                                    margin_end=12, margin_top=9, margin_bottom=9))
            self.navigation_list.append(row)
            self.navigation_rows.append(row)
        self.navigation_list.connect("row-selected", lambda _list, row: (
            self.sections.set_visible_child_name(names[row.get_index()])
            if row is not None and not self._categories_sync else None))
        nav_scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        nav_scroll.set_child(self.navigation_list)
        self.wide_sidebar.append(nav_scroll)
        self.nav_layout = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.nav_layout.append(self.wide_sidebar_revealer)
        self.nav_layout.append(self.sections)
        self.sections.set_hexpand(True)
        self.navigation_list.select_row(self.navigation_rows[0])
        self.header_title = Gtk.Label(
            label="ASCII Saver (Development)" if development_build() else "ASCII Saver",
            css_classes=["title"])
        self.header_stack = Gtk.Stack()
        self.header_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.header_stack.set_transition_duration(220)
        self.header_stack.add_named(self.compact_categories, "compact")
        self.header_stack.add_named(self.header_title, "wide")
        self.header_stack.set_visible_child_name("compact")
        wide = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("min-width: 900sp"))

        def release_focus_for_layout_swap(*_args):
            # The breakpoint hides the focused compact selector. GTK then
            # relocates focus into the newly mapped navigation ListBox, whose
            # selection follows focus and would switch the visible page during
            # a resize. Drop focus before that relocation happens.
            self.set_focus(None)

        pending_map_handler = [None]

        def animate_layout(reveal):
            # Adw.Breakpoint applies setters while its content is temporarily
            # unmapped, which makes Gtk.Revealer and Gtk.Stack swap instantly.
            # Start the transition after libadwaita maps the new state again.
            target = "wide" if reveal else "compact"

            def set_state(*_args):
                handler = pending_map_handler[0]
                pending_map_handler[0] = None
                if handler is not None:
                    self.wide_sidebar_revealer.disconnect(handler)
                self.wide_sidebar_revealer.set_reveal_child(reveal)
                self.header_stack.set_visible_child_name(target)

            def start_after_map(*_args):
                GLib.idle_add(set_state)
                return GLib.SOURCE_REMOVE

            if pending_map_handler[0] is not None:
                self.wide_sidebar_revealer.disconnect(pending_map_handler[0])
                pending_map_handler[0] = None

            if self.wide_sidebar_revealer.get_mapped():
                GLib.idle_add(set_state)
            else:
                pending_map_handler[0] = self.wide_sidebar_revealer.connect(
                    "map", start_after_map)

        wide.connect("apply", release_focus_for_layout_swap)
        wide.connect("unapply", release_focus_for_layout_swap)
        wide.connect("apply", lambda *_args: animate_layout(True))
        wide.connect("unapply", lambda *_args: animate_layout(False))
        self.add_breakpoint(wide)
        self.sections.connect("notify::visible-child-name", reflect_section)
        self.notice = Gtk.Label()  # Messages appear as toasts, not permanent rows.

        header = Adw.HeaderBar()
        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.append(self.header_stack)
        header.set_title_widget(title_box)
        # The primary menu belongs to the one application window, not a
        # separate dashboard window.
        header.pack_end(self.main_menu_button)
        toolbar_view = Adw.ToolbarView()
        toolbar_view.add_top_bar(header)
        import ctl
        from release_notes import install_banner
        install_banner(self, toolbar_view, ctl.config_dir)
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.nav_layout)
        toolbar_view.set_content(self.toast_overlay)
        toolbar_view.add_bottom_bar(self.changes_tray)
        self.set_content(toolbar_view)
        # The fixed minimum is small enough for a tiled desktop, and does not
        # include a hidden wide tab widget in the size requisition.
        self.connect("close-request", self._preferences_closing)