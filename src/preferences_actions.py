"""Nonblocking app actions and diagnostics windows."""
from __future__ import annotations
import os
import sys
import threading
import subprocess
from pathlib import Path
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib
import ctl
from effect_profiles import read_records, profile
from performance_ui import PerformanceWindow
from i18n import _

class PreferenceActionsMixin:
    def _default_artwork_path(self) -> Path:
        from artwork_selection import default_artwork_path
        return default_artwork_path(ctl.load_config(), ctl.config_dir, ctl.config_dir / "logo.txt")

    def _refresh_artwork_preview(self) -> None:
        """Show the file the renderer will actually read, not a cached copy."""
        if not hasattr(self, "artwork_preview"):
            return
        path = self._default_artwork_path()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            text = ""
        lines = text.splitlines()
        self.artwork_preview.set_text("\n".join(lines[:6]))
        if hasattr(self, "artwork_reset"):
            self.artwork_reset.set_tooltip_text(
                _("Use logo.txt again") if path != ctl.config_dir / "logo.txt" else _("Restore the shipped artwork"))
        self.artwork_name.set_text(
            _("{file} · {lines} lines").format(file=path.name, lines=len(lines)) if lines else _("No artwork file"))

    def artwork_saved(self, path):
        if path.resolve() == self._default_artwork_path().resolve():
            self._refresh_artwork_preview()
        self._refresh_fit_warnings()

    def _write_default_artwork(self, text: str) -> None:
        from artwork_editor import present_open_artwork
        target = ctl.config_dir / "logo.txt"
        if present_open_artwork(target):
            raise OSError(_("Close the artwork editor before replacing this file."))
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, target)

    def _open_artwork_library(self, _button=None, *, target=None, reference=None) -> None:
        from artwork_library_view import ArtworkLibraryWindow
        window = getattr(self, "_artwork_library_window", None)
        if window is None:
            window = ArtworkLibraryWindow(self, ctl.config_dir, target=target, reference=reference)
            self._artwork_library_window = window
            window.connect("close-request", self._artwork_library_closed)
        else:
            window.focus_target(target, reference)
        window.present()

    def _artwork_applied(self, connectors, enabled):
        """Synchronize only committed assignments, leaving other form edits dirty."""
        config = ctl.load_config()
        entries = getattr(self, "monitor_artwork_entries", {})
        was_loading = getattr(self, "_loading_preferences", False)
        self._loading_preferences = True
        try:
            if enabled:
                self.per_monitor.set_active(True)
            for key in connectors & entries.keys():
                entries[key].set_text(config.get("monitor_artwork", {}).get(key, ""))
        finally:
            self._loading_preferences = was_loading
        if hasattr(self, "_saved_snapshot"):
            baseline = list(self._saved_snapshot)
            if enabled:
                switches = list(baseline[0])
                switches[3] = True  # per_monitor in _preference_snapshot
                baseline[0] = tuple(switches)
            art = dict(baseline[-3])
            for key in connectors & entries.keys():
                art[key] = entries[key].get_text()
            baseline[-3] = tuple(sorted(art.items()))
            self._saved_snapshot = tuple(baseline)
            self._mark_dirty()
        self._refresh_artwork_preview()
        self._refresh_fit_warnings()

    def _artwork_library_closed(self, *_args):
        self._artwork_library_window = None
        # The library can edit the default artwork in place.
        self._refresh_artwork_preview()
        return False

    def _reset_default_artwork(self, _button=None) -> None:
        if self._default_artwork_path() != ctl.config_dir / "logo.txt" and (ctl.config_dir / "logo.txt").is_file():
            try:
                ctl.update_config_values({"default_artwork": "logo.txt"})
            except (OSError, SystemExit) as error:
                self._set_notice(_("Cannot change artwork: {error}").format(error=error), error=True)
                return
            self._artwork_applied(set(), False)
            if getattr(self, "_artwork_library_window", None):
                self._artwork_library_window._refresh(select_reference="logo.txt")
            return
        dialog = Adw.AlertDialog.new(_("Restore default artwork?"),
                                     _("This replaces the current artwork with the original file."))
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("restore", _("Restore"))
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", self._restore_artwork_response)
        dialog.present(self)

    def _restore_artwork_response(self, _dialog, response):
        if response != "restore":
            return
        packaged = os.environ.get("ASCII_SAVER_DEFAULT_ARTWORK")
        candidates = [Path(packaged)] if packaged else []
        candidates.append(ctl.data_dir / "logo.txt")
        candidates.append(Path(__file__).resolve().parent.parent / "config" / "logo.txt")
        source = next((candidate for candidate in candidates if candidate.is_file()), None)
        if source is None:
            self._set_notice(_("Shipped artwork not found."), error=True)
            return
        try:
            self._write_default_artwork(source.read_text(encoding="utf-8"))
            if ctl.load_config().get("default_artwork", "logo.txt") != "logo.txt":
                ctl.update_config_values({"default_artwork": "logo.txt"})
        except (OSError, UnicodeError, SystemExit) as error:
            self._set_notice(_("Cannot restore artwork: {error}").format(error=error), error=True)
            return
        self._refresh_artwork_preview()
        self._refresh_fit_warnings()
        if getattr(self, "_artwork_library_window", None):
            self._artwork_library_window._refresh(select_reference="logo.txt")
        self._set_notice(_("Shipped artwork restored."))

    def _edit_default_artwork(self, _button=None) -> None:
        """Open a real Adwaita text editor, never a terminal editor in a pipe.

        Running `ctl.py edit` with captured stdout can turn Vim/Nano escape
        sequences into literal text in the preferences window. Keep the edit
        interaction inside GTK instead and reuse the monitor artwork editor.
        """
        from artwork_editor import ArtworkEditor, present_open_artwork

        path = self._default_artwork_path()
        if not path.is_file():
            self._set_notice(_("Artwork file not found."), error=True)
            return
        if present_open_artwork(path):
            return
        existing = getattr(self, "_default_artwork_editor", None)
        if existing is not None and existing.path == path:
            existing.present()
            return
        def finished(message):
            # Report completion only when the editor actually closes.
            if self._default_artwork_editor is editor:
                self._default_artwork_editor = None
            self._refresh_artwork_preview()
            self._set_notice(message)

        try:
            editor = ArtworkEditor(self, path, on_finished=finished, config_dir=ctl.config_dir)
        except (OSError, UnicodeError) as error:
            self._set_notice(_("Cannot open artwork: {error}").format(error=error), error=True)
            return
        self._default_artwork_editor = editor
        editor.present()

    def _open_playlist_editor(self, _button):
        # A separate GApplication ID creates a separate Wayland application and
        # the generic taskbar entry reported on KDE. Keep this a real toplevel,
        # but use the same Gtk.Application as the dashboard and Preferences.
        self.get_application().open_playlist_editor()

    def _open_duration_profiles(self, _button):
        from measurements_ui import build_window
        existing = getattr(self, "duration_window", None)
        if existing is not None:
            existing.present()
            return
        cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "ascii-saver"
        rows = profile(read_records(cache), min_runs=1)
        window = build_window(self, rows, self.monitor_labels)
        self.duration_window = window
        window.connect("close-request", self._duration_closed)
        window.present()

    def _duration_closed(self, *_args):
        self.duration_window = None
        return False

    def _open_performance(self, _button):
        existing = getattr(self, "_performance_window", None)
        if existing is not None:
            existing.present()
            return
        cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
        window = PerformanceWindow(cache / "ascii-saver" / "performance.jsonl")
        window.set_transient_for(self)
        self._performance_window = window
        window.connect("close-request", self._performance_closed)
        window.present()

    def _performance_closed(self, *_args):
        self._performance_window = None
        return False

    def _set_notice(self, message: str, error: bool = False) -> None:
        # Avoid permanent success/error rows that fill Preferences with state.
        # Keep longer failures accessible instead of silently dropping them.
        text = message.strip() or (_("Action failed") if error else _("Done"))
        toast = Adw.Toast.new(text[:350])
        self.toast_overlay.add_toast(toast)

    def _open_diagnostics(self, _button=None):
        from diagnostics_view import DiagnosticsWindow
        existing = getattr(self, "_diagnostics_window", None)
        if existing is not None:
            existing.present()
            return
        window = DiagnosticsWindow(self)
        self._diagnostics_window = window
        window.connect("close-request", self._diagnostics_closed)
        window.present()

    def _diagnostics_closed(self, *_args):
        self._diagnostics_window = None
        return False

    def _resolve_watcher_conflicts(self, button=None) -> None:
        """Stop a foreign watcher and verify this installation's watcher starts."""
        if button is not None:
            button.set_sensitive(False)

        def worker():
            try:
                ok, message = ctl.resolve_watcher_conflicts()
            except (OSError, subprocess.SubprocessError) as error:
                ok, message = False, _("Could not resolve installation conflict: {error}").format(error=error)

            def finished():
                if button is not None:
                    button.set_sensitive(True)
                self._set_notice(message, error=not ok)
                self._refresh_activation_control()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(finished)

        threading.Thread(target=worker, daemon=True).start()

    def _on_command(self, _button: Gtk.Button, command: str) -> None:
        if command == "edit":
            self._edit_default_artwork(_button)
            return
        if command == "doctor":
            self._open_diagnostics(_button)
            return
        self._set_notice(_("Running {command}…").format(command=command))

        def worker() -> None:
            try:
                completed = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve().with_name("ctl.py")), command],
                    text=True,
                    capture_output=True,
                    check=False,
                    env=os.environ.copy(),
                )
            except OSError as error:
                GLib.idle_add(self._command_finished, str(error), True)
                return
            output = (completed.stdout or completed.stderr).strip()
            if not output:
                output = (
                    f"{command} completed" if completed.returncode == 0 else f"{command} failed"
                )
            GLib.idle_add(
                self._command_finished,
                output,
                completed.returncode != 0,
            )

        threading.Thread(target=worker, daemon=True).start()

    def _command_finished(self, output: str, failed: bool) -> bool:
        self._set_notice(output, error=failed)
        self._refresh_status()
        return GLib.SOURCE_REMOVE
