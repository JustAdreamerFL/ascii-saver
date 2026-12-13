#!/usr/bin/env python3
"""Launch-free settings widget construction check for an actual GTK4 desktop.

Run from the extracted source on the target CachyOS desktop:
    python scripts/smoke-adwaita-ui.py

Requires a graphical session, gtk4, libadwaita and PyGObject. It does not
write preferences or launch the fullscreen renderer. Useful for catching
missing GI methods/property mismatches not testable in an offline container.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Gio, Adw

from settings import SettingsWindow
from adwaita_ui import LockablePreferencesGroup
from component_versions import collect_versions
from artwork_editor import ArtworkEditor
from artwork_library_view import ArtworkLibraryWindow
from artwork_online_view import OnlineArtworkWindow
from artwork_templates_view import ArtworkTemplatesWindow
from diagnostics_view import DiagnosticsWindow
from effect_preview_window import EffectPreviewWindow
from performance_ui import PerformanceWindow
from photo_ascii_view import PhotoAsciiWindow
from playlist_editor import Editor as PlaylistEditor


def main():
    Adw.init()
    app = Adw.Application(
        application_id="com.github.justadreamerfl.asciisaver.UISmoke",
        flags=Gio.ApplicationFlags.NON_UNIQUE,
    )
    app.register(None)
    app.window = None
    window = SettingsWindow(app)
    try:
        assert isinstance(window, Adw.ApplicationWindow)
        for name in ("home", "general", "appearance", "displays", "animations", "preview", "tools"):
            page = window._page_boxes[name]
            assert isinstance(page, Adw.PreferencesPage)
            window.sections.set_visible_child_name(name)
            assert window.sections.get_visible_child_name() == name
        assert isinstance(window.gallery_window, Adw.Window)
        assert window.main_menu_button.get_menu_model() is not None
        for field in ("enabled", "respect_inhibitors", "ignore_fullscreen", "per_monitor", "cycle_palette", "playlist_mode"):
            assert isinstance(getattr(window, field), Adw.SwitchRow), field
        assert isinstance(window.section_groups["general"], LockablePreferencesGroup)
        delay_lock = window.section_groups["general"].control_locks[window.delay]
        assert isinstance(delay_lock, Gtk.ToggleButton)
        assert delay_lock.get_active()
        assert delay_lock.get_icon_name() == "changes-prevent-symbolic"
        assert not window.delay.is_sensitive()
        assert window.enabled.is_sensitive()
        delay_lock.set_active(False)
        assert window.delay.is_sensitive()
        assert delay_lock.get_icon_name() == "changes-allow-symbolic"
        assert not window.frame_rate.is_sensitive()
        delay_lock.set_active(True)
        assert not window.delay.is_sensitive()
        assert not window.speed.is_sensitive()
        assert not window.palette_steps.is_sensitive()
        assert all(not spin.is_sensitive() for spin in window.monitor_spins.values())
        assert isinstance(window.toast_overlay, Adw.ToastOverlay)
        assert isinstance(window.updates_expander, Adw.ExpanderRow)
        assert isinstance(window.update_auto_row, Adw.SwitchRow)
        assert isinstance(window.update_row, Adw.ActionRow)
        assert isinstance(window.update_button, Gtk.Button)
        assert isinstance(window.install_button, Gtk.Button)
        assert window.update_managed_row.get_subtitle() or window.update_row.get_title()
        window.sections.set_visible_child_name("tools")
        assert isinstance(window.unsaved_banner, Gtk.Revealer)
        assert isinstance(collect_versions(), dict)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artworks = root / "artworks"
            artworks.mkdir()
            artwork = artworks / "smoke.txt"
            artwork.write_text("@#*\n", encoding="utf-8")
            for _ in range(2):
                editor = ArtworkEditor(window, artwork, config_dir=root)
                try:
                    assert isinstance(editor, Adw.Window)
                    assert editor.get_title() == "Edit Artwork · smoke.txt"
                finally:
                    editor.close()
            photo = PhotoAsciiWindow(window, root, lambda _text: None)
            try:
                assert isinstance(photo, Adw.Window)
                assert photo.get_title() == "Photo to ASCII"
            finally:
                photo.close()
        diagnostics = DiagnosticsWindow(window)
        try:
            assert isinstance(diagnostics, Adw.Window)
        finally:
            diagnostics.close()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            library = ArtworkLibraryWindow(window, root)
            try:
                assert isinstance(library, Adw.Window)
                assert library.get_title() == "My Artwork"
            finally:
                library.close()
            online = OnlineArtworkWindow(window, root, lambda _text: None)
            try:
                assert isinstance(online, Adw.Window)
                assert online.get_title() == "Explore Online Artwork"
            finally:
                online.close()
            templates = ArtworkTemplatesWindow(window, lambda _text: None)
            try:
                assert isinstance(templates, Adw.Window)
                assert templates.get_title() == "Explore ASCII styles"
            finally:
                templates.close()
            preview = EffectPreviewWindow(window)
            try:
                assert isinstance(preview, Adw.Window)
                assert preview.get_title() == "ASCII Saver · Effect preview"
            finally:
                preview.close()
            performance_file = root / "performance.jsonl"
            performance_file.write_text("", encoding="utf-8")
            performance = PerformanceWindow(performance_file)
            try:
                assert isinstance(performance, Adw.Window)
            finally:
                performance.close()
        playlists = PlaylistEditor(app)
        try:
            assert isinstance(playlists, Adw.ApplicationWindow)
            assert playlists.get_title() == "ASCII Saver · Playlists"
        finally:
            playlists.close()
        print("PASS: all major GTK windows, main view and component status constructed")
    finally:
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
