"""Main status and playback view embedded in the application window."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib

import ctl
from status_model import current_status
from dashboard_playback import run_dashboard_command
from monitor_labels import playback_title, connected_displays
from adwaita_ui import (
    make_group,
    action_row,
    adaptive_action_row,
    append_action,
    compact_status_labels,
    set_status_labels,
)
from app_menu import new_main_menu_button
from i18n import _, N_


class MainViewMixin:
    def _make_main_view(self):
        """Fill the Home page with runtime status and manual playback controls."""
        self._playback_busy = False
        self.main_menu_button = new_main_menu_button()
        page = self._page_boxes["home"]
        status_group = make_group(_("Screensaver status"))
        self.renderer_status = Gtk.Label(xalign=1, selectable=True)
        self.watcher_status = Gtk.Label(xalign=1, selectable=True)
        compact_status_labels(self.renderer_status, self.watcher_status)
        action_row(status_group, _("Renderer"), self.renderer_status,
                   _("The currently running full-screen animation or preview"))
        action_row(status_group, _("Idle watcher"), self.watcher_status,
                   _("Automatic activation service"))
        # Report saved auto-launch separately from watcher process status.
        application = self.get_application()
        self.automatic_row, _automatic_button = append_action(
            status_group, _("Automatic activation"), _("Configure"),
            lambda _button: application.open_preferences("general"),
            _("Starts on idle when enabled; independent of the manual controls below"))
        page.append(status_group)
        playback = make_group(
            _("Playback"),
            _("Manual controls; automatic activation is configured in Playback."))
        for title, label, command, subtitle in (
            (N_("Start on displays"), N_("Start Now"), "start",
             N_("Launch the fullscreen screensaver")),
            (N_("Try the effect sequence"), N_("Preview"), "preview-toggle",
             N_("Opens a resizable preview; click again to close it")),
        ):
            row, button = append_action(
                playback, _(title), _(label),
                lambda _button, c=command: self._run_command(_button, c),
                _(subtitle))
            if command == "start":
                self.start_row = row
                self.start_button = button
                button.add_css_class("suggested-action")
            if command == "preview-toggle":
                self.preview_button = button
        page.append(playback)
        interface = make_group(_("Interface"))
        adaptive_action_row(interface, _("Interface language"), self.language,
                            _("Applies after restarting ASCII Saver."))
        page.append(interface)
        self._refresh_status()
        self._status_timer = GLib.timeout_add_seconds(2, self._refresh_status)

    def _update_playback_row(self, count: int) -> None:
        if not hasattr(self, "start_row"):
            return
        self.start_row.set_title(playback_title(count))
        self.start_row.set_subtitle(
            _("{displays}. Launch the fullscreen screensaver.").format(
                displays=connected_displays(count)))

    def _refresh_status(self) -> bool:
        if self._closed:
            return GLib.SOURCE_REMOVE
        status = current_status()
        set_status_labels((self.renderer_status, self.watcher_status),
                          (status["renderer"], status["watcher"]))
        self.automatic_row.set_subtitle(status["automatic"])
        self.preview_button.set_label(
            _("Close Preview") if status["preview"] else _("Preview"))
        self.preview_button.set_sensitive(
            not self._playback_busy
            and (not status["saver_running"] or status["preview"]))
        self.start_button.set_sensitive(
            not self._playback_busy and not status["saver_running"])
        return GLib.SOURCE_CONTINUE

    def _run_command(self, _button, command: str) -> None:
        if self._closed or self._playback_busy:
            return
        self._playback_busy = True
        self.start_button.set_sensitive(False)
        self.preview_button.set_sensitive(False)

        def worker():
            message = run_dashboard_command(
                command, sys.executable, Path(__file__).with_name("ctl.py"),
                ctl.is_windowed_preview,
            )

            def update():
                self._playback_busy = False
                if not self._closed:
                    self.toast_overlay.add_toast(Adw.Toast.new(message[:180]))
                    self._refresh_status()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(update)

        threading.Thread(target=worker, daemon=True).start()
