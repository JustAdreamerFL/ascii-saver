#!/usr/bin/env python3
"""GTK 4 control panel for ASCII Saver."""

from __future__ import annotations

import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gio, Gtk, Adw, Gdk

from monitor_labels import connected_displays
from application_actions import ApplicationActionsMixin
from app_identity import APP_ID as APP_ID, settings_application_id
from build_channel import development_build
from i18n import _

from preferences_state import PreferenceStateMixin
from preferences_gallery import GalleryControllerMixin
from preferences_gallery_view import GalleryViewMixin
from preferences_displays import DisplayControllerMixin
from preferences_actions import PreferenceActionsMixin
from preferences_pages import PageBuilderMixin
from preferences_controls import PreferenceControlsMixin
from preferences_shell import ShellBuilderMixin
from updates_ui import UpdatesUiMixin
from main_view import MainViewMixin
from window_shortcuts import install_close_shortcuts


class SettingsWindow(MainViewMixin, PreferenceStateMixin, GalleryControllerMixin, GalleryViewMixin, DisplayControllerMixin, PreferenceActionsMixin, PreferenceControlsMixin, PageBuilderMixin, ShellBuilderMixin, UpdatesUiMixin, Adw.ApplicationWindow):
    def __init__(self, application: Gtk.Application):
        development = development_build()
        super().__init__(
            application=application,
            title="ASCII Saver (Development)" if development else "ASCII Saver",
        )
        import ctl
        from artwork_selection import bundled_artwork, seed_artwork
        seed_artwork(ctl.config_dir, bundled_artwork(ctl.data_dir))
        self._development_build = development
        self._make_shell()
        if development:
            # libadwaita's standard development-build header treatment.
            self.add_css_class("devel")
        install_close_shortcuts(self, Gtk, Gdk)
        self._make_common_widgets()
        self._make_monitor_widgets()
        self._make_gallery_cards()
        self._layout_preferences()
        self._make_library_page()
        self._make_main_view()
        self._make_navigation()
        self._make_raw_playlist()
        self._load_preferences()
        self._connect_dirty_signals()
        self._loading_preferences = False
        self._mark_saved()
        self._monitor_model = None
        self._monitor_handler = None
        display = Gdk.Display.get_default()
        if display is not None:
            self._monitor_model = display.get_monitors()
            self._monitor_handler = self._monitor_model.connect(
                "items-changed", self._on_display_count_changed
            )
        self._on_display_count_changed()
        # Silent startup check. The result is recorded for the Tools page,
        # so an available update never interrupts the other pages.
        GLib.timeout_add(150, self._check_updates_in_background)

    def _on_display_count_changed(self, *_args):
        if self._closed:
            return
        n = self._monitor_model.get_n_items() if self._monitor_model else 0
        self.section_groups["displays"].set_description(
            _("{displays}. Configure each display independently if needed.").format(
                displays=connected_displays(n)))
        self._update_playback_row(n)
        self._sync_monitor_widgets()
        self._request_artwork_previews()
        self._refresh_fit_warnings()

    def show_section(self, name: str = "general") -> None:
        if self.sections.get_child_by_name(name) is not None:
            self.sections.set_visible_child_name(name)
        self.present()

    def _preferences_closing(self, *_args):
        # An open artwork editor owns its unsaved-edit confirmation. Closing
        # it here either finishes it (its callback clears the reference) or
        # opens that confirmation, in which case Preferences must stay open.
        artwork_editor = getattr(self, "_default_artwork_editor", None)
        if artwork_editor is not None:
            artwork_editor.close()
            if getattr(self, "_default_artwork_editor", None) is not None:
                artwork_editor.present()
                return True
        from artwork_editor import ArtworkEditor
        for editor in Gtk.Window.list_toplevels():
            if isinstance(editor, ArtworkEditor) and editor.get_transient_for() == self and editor.get_visible():
                editor.close()
                if editor.get_visible():
                    editor.present()
                    return True
        self.artwork_page._closing()
        self._closed = True
        self._pack_queue.close()
        for monitor in getattr(self, "_art_monitors", {}).values():
            monitor.cancel()
        if getattr(self, '_preview_refresh', None):
            GLib.source_remove(self._preview_refresh)
            self._preview_refresh = None
        if getattr(self, "_status_timer", None) is not None:
            GLib.source_remove(self._status_timer)
            self._status_timer = None
        if self._monitor_model is not None and self._monitor_handler is not None:
            self._monitor_model.disconnect(self._monitor_handler)
            self._monitor_handler = None
        if getattr(self, "_playlist_json_window", None) is not None:
            self._playlist_json_window.close()
            self._playlist_json_window = None
        # Read-only tool windows are transient to this window. Close them
        # explicitly instead of leaving orphans over a destroyed parent.
        for attribute in ("_diagnostics_window", "duration_window", "_performance_window"):
            tool_window = getattr(self, attribute, None)
            if tool_window is not None:
                tool_window.close()
                setattr(self, attribute, None)
        self._stop_effect_preview()
        if self._effect_preview_window is not None:
            self._effect_preview_window.close()
            self._effect_preview_window = None
        # GTK will destroy the previews with their parent; don't retain any
        # decoded preview textures or subprocesses in the old window.
        for preview in self.effect_previews.values():
            preview.release()
        self._apply_update_on_close()
        self.get_application().window = None
        return False

class SettingsApplication(ApplicationActionsMixin, Adw.Application):
    def __init__(self):
        super().__init__(application_id=settings_application_id(), flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self._install_menu_actions()

    def _ensure_window(self):
        if self.window is None:
            self.window = SettingsWindow(self)
        return self.window

    def do_activate(self) -> None:
        self._ensure_window().present()

    def do_command_line(self, command_line):
        args = set(command_line.get_arguments()[1:])
        if "--preferences" in args:
            self.open_preferences("general")
        elif "--playlist-editor" in args:
            self.open_preferences("library")
        else:
            self.activate()
        return 0

    def open_preferences(self, name="general", *, open_library=False, open_playlist=False):
        window = self._ensure_window()
        window.show_section("library" if name == "playlist" else name)
        if open_library:
            window._open_gallery()
        if open_playlist:
            window._open_playlist_editor(None)


def main() -> int:
    Adw.init()
    import ctl
    from helpers import load_config
    from i18n import load_language
    load_language(load_config(ctl.config_file).get("language"))
    return SettingsApplication().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())