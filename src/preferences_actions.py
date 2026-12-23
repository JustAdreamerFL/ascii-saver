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
from gi.repository import Gtk, Adw, GLib, Gio
import ctl
from effect_profiles import read_records, profile
from performance_ui import PerformanceWindow
from i18n import _

class PreferenceActionsMixin:
    def _default_artwork_path(self) -> Path:
        return ctl.config_dir / "logo.txt"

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
        self.artwork_name.set_text(
            _("{file} · {lines} lines").format(file=path.name, lines=len(lines)) if lines else _("No artwork file"))

    def artwork_saved(self, path):
        if path.resolve() == self._default_artwork_path().resolve():
            self._refresh_artwork_preview()
        self._refresh_fit_warnings()

    def _write_default_artwork(self, text: str) -> None:
        from artwork_editor import present_open_artwork
        target = self._default_artwork_path()
        if present_open_artwork(target):
            raise OSError(_("Close the artwork editor before replacing this file."))
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, target)

    def _choose_default_artwork(self, _button=None) -> None:
        library = ctl.config_dir / "artworks"
        library.mkdir(parents=True, exist_ok=True)
        dialog = Gtk.FileDialog()
        dialog.set_title(_("Choose ASCII artwork"))
        dialog.set_initial_folder(Gio.File.new_for_path(str(library)))
        file_filter = Gtk.FileFilter()
        file_filter.set_name(_("Text artwork (*.txt)"))
        file_filter.add_pattern("*.txt")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        dialog.set_filters(filters)
        dialog.open(self, None, self._default_artwork_chosen)

    def _default_artwork_chosen(self, chooser, result) -> None:
        try:
            chosen = chooser.open_finish(result)
        except GLib.Error:
            return  # Dismissing the dialog is not an error.
        if chosen is None or not chosen.get_path():
            return
        source = Path(chosen.get_path())
        try:
            if not source.is_file() or not source.name.lower().endswith(".txt"):
                raise ValueError(_("Choose a regular .txt artwork file."))
            if source.stat().st_size > 2_000_000:
                raise ValueError(_("Artwork is too large (maximum 2 MB)."))
            text = source.read_text(encoding="utf-8")
            if "\x00" in text:
                raise ValueError(_("Artwork must not contain NUL bytes."))
            self._write_default_artwork(text)
        except (OSError, UnicodeError, ValueError) as error:
            self._set_notice(_("Cannot change artwork: {error}").format(error=error), error=True)
            return
        self._refresh_artwork_preview()
        self._refresh_fit_warnings()
        self._set_notice(_("Default artwork updated."))

    def _open_artwork_library(self, _button=None) -> None:
        from artwork_library_view import ArtworkLibraryWindow
        existing = getattr(self, "_artwork_library_window", None)
        if existing is not None:
            existing.present()
            return
        window = ArtworkLibraryWindow(self, ctl.config_dir)
        self._artwork_library_window = window
        window.connect("close-request", self._artwork_library_closed)
        window.present()

    def _artwork_library_closed(self, *_args):
        self._artwork_library_window = None
        # The library can edit the default artwork in place.
        self._refresh_artwork_preview()
        return False

    def _reset_default_artwork(self, _button=None) -> None:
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
        except (OSError, UnicodeError) as error:
            self._set_notice(_("Cannot restore artwork: {error}").format(error=error), error=True)
            return
        self._refresh_artwork_preview()
        self._refresh_fit_warnings()
        self._set_notice(_("Shipped artwork restored."))

    def _edit_default_artwork(self, _button=None) -> None:
        """Open a real Adwaita text editor, never a terminal editor in a pipe.

        Running `ctl.py edit` with captured stdout can turn Vim/Nano escape
        sequences into literal text in the preferences window. Keep the edit
        interaction inside GTK instead and reuse the monitor artwork editor.
        """
        from artwork_editor import ArtworkEditor, present_open_artwork

        path = ctl.config_dir / "logo.txt"
        if not path.is_file():
            self._set_notice(_("Artwork file not found."), error=True)
            return
        if present_open_artwork(path):
            return
        existing = getattr(self, "_default_artwork_editor", None)
        if existing is not None:
            existing.present()
            return
        def finished(message):
            # Report completion only when the editor actually closes.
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
