"""Effect library lifecycle and preview process management."""
from __future__ import annotations
import os
import json
from playlist_engine import validate_preserving, Scheduler, DEFAULT_PLAYLISTS
import signal
from pathlib import Path
from platform_support import spawn_terminal
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, GLib, Gdk, Gio
import ctl
from palette_engine import set_vte_palette, effect_color_arguments
from artwork_selection import resolve_preview_artwork
from effect_library import select_effects
from effect_preview_window import EffectPreviewWindow
from effect_catalog import EFFECTS
from edit_state import merge_saved_fields
from i18n import _

class GalleryControllerMixin:

    def _library_snapshot(self):
        """Only settings actually editable in the Effect Library window."""
        excluded = tuple(sorted(name for name, check in self.effect_switches.items()
                                if not check.get_active()))
        mode = "window" if self.library_preview_mode.get_selected() == 0 else "inline"
        buf = self.playlists_text.get_buffer()
        return excluded, mode, self.playlist_mode.get_active(), buf.get_text(*buf.get_bounds(), False)

    def _mark_library_dirty(self, *_args):
        if self._loading_preferences or not hasattr(self, "_library_baseline"):
            return
        self.library_unsaved_banner.set_reveal_child(
            self._library_baseline.changed(self._library_snapshot()))

    def _activate_library_save(self):
        if not self.library_unsaved_banner.get_reveal_child():
            return False
        self._save_library_changes()
        return True

    def _save_library_changes(self, _button=None):
        """Save the shared library draft without committing other preferences."""
        snapshot = self._library_snapshot()
        excluded, mode, active, text = self._library_baseline.restore()
        updates = {}
        try:
            if snapshot[0] != excluded:
                # Retain exclusions this version cannot represent in the grid.
                raw_excluded = ctl.load_raw_config().get("exclude_effects")
                unknown = ([name for name in raw_excluded if name not in EFFECTS]
                           if isinstance(raw_excluded, list) else [])
                updates["exclude_effects"] = [*snapshot[0], *unknown]
            if snapshot[1] != mode:
                updates["effect_preview_mode"] = snapshot[1]
            if snapshot[2] != active:
                updates['playlist_mode'] = snapshot[2]
            if snapshot[3] != text:
                updates['playlists'] = validate_preserving(json.loads(snapshot[3]))
            if snapshot[2] and snapshot[2:] != (active, text):
                items = updates.get('playlists', json.loads(snapshot[3])) or DEFAULT_PLAYLISTS
                if not Scheduler(items).next():
                    raise ValueError(_('Enable a playlist with at least one available effect.'))
            if not updates:
                return
            ctl.update_config_values(updates)
        except (OSError, ValueError, SystemExit) as error:
            self.library_toast_overlay.add_toast(Adw.Toast.new(_("Could not save library: {error}").format(error=error)))
            return
        self._library_baseline.commit(snapshot)
        # Preference snapshot layout: preview mode at 4, effect switches at 7.
        baseline = list(merge_saved_fields(
            self._saved_snapshot, self._preference_snapshot(), (4, 7)))
        baseline[0] = (*baseline[0][:-1], snapshot[2])
        baseline[-1] = snapshot[3]
        self._saved_snapshot = tuple(baseline)
        self._mark_dirty()  # Preserve dirty state of unrelated settings.
        self._mark_library_dirty()
        self.library_toast_overlay.add_toast(Adw.Toast.new(_("Library changes saved.")))

    def _discard_library_changes(self, _button=None):
        excluded, mode, active, text = self._library_baseline.restore()
        self._loading_preferences = True
        try:
            for name, check in self.effect_switches.items():
                check.set_active(name not in excluded)
            self.library_preview_mode.set_selected(0 if mode == "window" else 1)
            self.playlist_mode.set_active(active)
            self.playlists_text.get_buffer().set_text(text)
            self.playlists.load(json.loads(text))
        finally:
            self._loading_preferences = False
        self._mark_dirty()
        self._mark_library_dirty()
        self.library_toast_overlay.add_toast(Adw.Toast.new(_("Library changes discarded.")))

    def _queue_gallery_sync(self, *_args):
        if self._library_preview_sync_id is None:
            self._library_preview_sync_id = GLib.idle_add(self._flush_gallery_sync)

    def _flush_gallery_sync(self):
        self._library_preview_sync_id = None
        return self._sync_gallery_previews()

    def _sync_gallery_previews(self, *_args):
        if self._closed:
            return GLib.SOURCE_REMOVE
        scroll = self.gallery_scroll
        adjustment = scroll.get_vadjustment()
        top, height = adjustment.get_value(), adjustment.get_page_size()
        mapped = scroll.get_mapped() and height > 0
        # GTK maps offscreen cards too. Allow a small pre-roll margin, and
        # never keep compressed frames open for the rest of the catalog.
        for name, preview in self.effect_previews.items():
            card = self.effect_cells[name]
            inside = False
            if mapped and card.get_mapped():
                # Grid coordinates are stable during adjustment changes.
                # Viewport-relative bounds can lag one frame behind a scroll.
                valid, bounds = card.compute_bounds(self.library_grid)
                if valid:
                    y = bounds.get_y()
                    inside = y < top + height + 70 and y + bounds.get_height() > top - 70
            preview.set_playing(inside)
        return GLib.SOURCE_REMOVE

    def _preview_mode_changed_from_library(self, *_args):
        # Both selectors edit the same preference. Ignore redundant GTK updates.
        selected = self.library_preview_mode.get_selected()
        if self.effect_preview_mode.get_selected() != selected:
            self.effect_preview_mode.set_selected(selected)

    def _preview_mode_changed_from_settings(self, *_args):
        selected = self.effect_preview_mode.get_selected()
        if self.library_preview_mode.get_selected() != selected:
            self.library_preview_mode.set_selected(selected)

    def _library_visibility_changed(self, stack, *_args):
        in_library = stack.get_visible_child_name() == "library"
        # The Library has its own narrower save scope. Do not show both bars.
        self.changes_tray.set_child_visible(not in_library)
        if in_library:
            self._library_entered()
        else:
            self._stop_effect_preview()
            # Releasing drops the tinted textures; showing the page rebuilds
            # them from the compressed preview packs.
            for preview in self.effect_previews.values():
                preview.release()
            self.live_preview_revealer.set_reveal_child(False)
            self._mark_dirty()

    def _library_entered(self):
        self._refresh_artwork_previews()
        for preview in self.effect_previews.values():
            preview.show_poster()
        self._mark_library_dirty()
        self._queue_gallery_sync()
        GLib.timeout_add(180, self._sync_gallery_previews)

    def _open_gallery(self, _button=None):
        if self.sections.get_visible_child_name() != "library":
            self.sections.set_visible_child_name("library")
        else:
            self._library_entered()

    def _filter_effect_library(self, *_args) -> None:
        if getattr(self, "_library_filter_suspended", False):
            return
        duration_index = self.library_duration.get_selected()
        intensity_index = self.library_intensity.get_selected()
        duration = ("all", *self._library_duration_labels)[duration_index]
        intensity = ("all", *self._library_intensity_labels)[intensity_index]
        query = self.library_search.get_text().strip()
        active_filters = bool(duration_index or intensity_index)
        self.library_filter_button.set_label(_("Filters Active") if active_filters else _("Filters"))
        self.library_reset_filters.set_sensitive(active_filters)
        matching = frozenset(select_effects(EFFECTS, query, duration, intensity))
        if matching != self._library_matching:
            # GTK keeps each card parented in catalog order, including its
            # current checkbox state and keyboard focus when still visible.
            self._library_matching = matching
            self.library_grid.invalidate_filter()
            self.gallery_scroll.get_vadjustment().set_value(0)
            self._queue_gallery_sync()
        self.gallery_stack.set_visible_child_name("gallery" if matching else "empty")
        self.library_count.set_visible(bool(matching and (query or active_filters)))
        self.library_count.set_text(
            _("{shown} of {total} effects").format(shown=len(matching), total=len(EFFECTS))
        )

    def _clear_library_filters(self, _button=None):
        """Restore the whole catalog without changing saved effect choices."""
        self._reset_library_categories(clear_search=True)
        self.library_search.grab_focus()

    def _reset_library_categories(self, _button=None, *, clear_search=False):
        self._library_filter_suspended = True
        try:
            if clear_search:
                self.library_search.set_text("")
            self.library_duration.set_selected(0)
            self.library_intensity.set_selected(0)
        finally:
            self._library_filter_suspended = False
        self._filter_effect_library()

    def _stop_effect_preview(self, _button=None) -> None:
        """Destroy the embedded VTE widget (and its PTY child) safely."""
        self._effect_preview_generation += 1
        if self._effect_preview_cancellable is not None:
            self._effect_preview_cancellable.cancel()
            self._effect_preview_cancellable = None
        pid = self._effect_preview_pid
        self._effect_preview_pid = None
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        terminal = self._effect_preview_terminal
        self._effect_preview_terminal = None
        if terminal is not None:
            try:
                terminal.feed_child(b"\x03")
            except (AttributeError, ValueError):
                pass
            if self.preview_area.get_child() is getattr(self, '_effect_preview_host', None):
                self.preview_area.set_child(None)
                self._effect_preview_host = None
        self.live_preview_revealer.set_reveal_child(False)

    def _effect_preview_window_closed(self, window, *_args):
        # The window's own close-request handler stops its VTE process.
        if self._effect_preview_window is window:
            self._effect_preview_window = None
        return False

    def _reopen_effect_preview(self, _button=None) -> None:
        if self._last_preview_effect:
            self._preview_effect(None, self._last_preview_effect)

    @staticmethod
    def _preview_monitor_id(window):
        display = Gdk.Display.get_default()
        surface = window.get_surface() if window is not None else None
        if display is None or surface is None:
            return None
        monitor = display.get_monitor_at_surface(surface)
        if monitor is None:
            return None
        return monitor.get_connector() or monitor.get_model() or None

    def _selected_display(self):
        keys = getattr(self, '_preview_displays', ())
        index = self.preview_display.get_selected() if keys else -1
        return keys[index] if 0 <= index < len(keys) else self._preview_monitor_id(self)

    def _request_artwork_previews(self, *_args):
        if self._closed or getattr(self, '_preview_refresh', None):
            return
        self._preview_refresh = GLib.timeout_add(100, self._flush_artwork_previews)

    def _watch_preview_files(self, paths):
        # Watch the directory so atomic replacements and restoring a missing
        # assignment work even when the editor uses a temporary filename.
        self._watched_artwork = {str(path.absolute()) for path in paths}
        folders = {path.parent for path in paths}
        for folder in set(self._art_monitors) - folders:
            self._art_monitors.pop(folder).cancel()
        for folder in folders - set(self._art_monitors):
            try:
                monitor = Gio.File.new_for_path(str(folder)).monitor_directory(Gio.FileMonitorFlags.NONE, None)
            except GLib.Error:
                continue
            monitor.connect('changed', self._art_file_changed)
            self._art_monitors[folder] = monitor

    def _art_file_changed(self, _monitor, file, other, _event):
        if any(f and f.get_path() in self._watched_artwork for f in (file, other)):
            self._request_artwork_previews()

    def _flush_artwork_previews(self):
        self._preview_refresh = None
        return self._refresh_artwork_previews()

    def _refresh_artwork_previews(self):
        if getattr(self, '_preview_refresh', None):
            GLib.source_remove(self._preview_refresh)
            self._preview_refresh = None
        if self._closed:
            return GLib.SOURCE_REMOVE
        previous = self._selected_display()
        keys = tuple(sorted(self._monitor_connected)) or (None,)
        config = self._preview_art_config()
        self._preview_sources = {key: resolve_preview_artwork(
            config, ctl.config_dir, ctl.config_dir / 'logo.txt', key) for key in keys}
        from artwork_library import valid_artwork_reference
        paths = set(self._preview_sources.values())
        refs = [config.get('default_artwork'), *config['monitor_artwork'].values()]
        for ref in refs:
            if valid_artwork_reference(ref):
                paths.add(ctl.config_dir / ref.strip())
        self._watch_preview_files(paths)
        self._preview_displays = keys
        self._updating_displays = True
        try:
            labels = [f"{self.monitor_labels.get(key, _('Display'))} · {path.name}"
                      for key, path in self._preview_sources.items()]
            self.preview_display.set_model(Gtk.StringList.new(labels))
            self.preview_display.set_selected(keys.index(previous) if previous in keys else 0)
        finally:
            self._updating_displays = False
        self._change_preview_display()
        return GLib.SOURCE_REMOVE

    def _change_preview_display(self, *_args):
        if self._updating_displays or self._closed:
            return
        display = self._selected_display()
        item = self.preview_display.get_selected_item()
        if item is None or display not in self._preview_sources:
            return
        self.preview_display.set_tooltip_text(item.get_string())
        self._refresh_gallery_palette()
        keys = self._pack_queue.request(self._preview_sources, display, EFFECTS)
        key = keys.get(display)
        if key != self._preview_key or key is None:
            self._preview_key = key
            self._stop_effect_preview()
            if self._effect_preview_window is not None:
                self._effect_preview_window.close()
            for name, preview in self.effect_previews.items():
                preview.set_source(None)
                self._poster_stacks[name].set_visible_child_name('waiting' if key else 'missing')
        self._queue_gallery_sync()

    def _pack_ready(self, key, effect, path):
        if self._closed or self._preview_key != key:
            return
        preview = self.effect_previews[effect]
        preview.set_source(path)
        self._poster_stacks[effect].set_visible_child_name('preview' if path else 'missing')
        self._queue_gallery_sync()

    def _preview_art_config(self):
        config = ctl.load_config()
        config['per_monitor'] = self.per_monitor.get_active()
        config['monitor_artwork'] = {name: entry.get_text().strip()
                                     for name, entry in self.monitor_artwork_entries.items()}
        return config

    def _preview_artwork_path(self, window):
        return resolve_preview_artwork(self._preview_art_config(), ctl.config_dir,
                                       ctl.config_dir / 'logo.txt', self._selected_display())

    def _preview_effect(self, _button, effect: str) -> None:
        """Play an effect in the chosen mode, independently of idle/screensaver."""
        self._last_preview_effect = effect
        self.replay_preview_button.set_sensitive(True)
        if self.effect_preview_mode.get_selected() == 0:
            self._stop_effect_preview()  # release an older inline renderer
            if self._effect_preview_window is None:
                self._effect_preview_window = EffectPreviewWindow(self)
                self._effect_preview_window.set_default_size(1100, 660)
                self._effect_preview_window.connect(
                    "close-request", self._effect_preview_window_closed)
            font = self.font.get_font_desc()
            self._effect_preview_window.play(
                effect, font.to_string() if font else "Monospace 12",
                palette_config=self._preview_palette_config(),
                artwork_path=self._preview_artwork_path(self))
            return
        # Inline mode remains pinned outside the scrolling gallery.
        if self._effect_preview_window is not None:
            self._effect_preview_window.close()
            self._effect_preview_window = None
        self._stop_effect_preview()
        try:
            try:
                gi.require_version("Vte", "3.91")
                from gi.repository import Vte
                terminal = Vte.Terminal()
                pty_flags = Vte.PtyFlags.DEFAULT
            except (ImportError, ValueError):
                # Windows has no VTE; the GTK surface paints the frames.
                from ansi_terminal import AnsiTerminal
                terminal = AnsiTerminal()
                pty_flags = None
            from gi.repository import Gio
            binary = ctl.ttfx_binary
            config = self._preview_palette_config()
            artwork = self._preview_artwork_path(self)
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise FileNotFoundError(_("Missing Rust ttfx: {path}").format(path=binary))
            if not artwork.is_file():
                raise FileNotFoundError(_("Missing artwork: {path}").format(path=artwork))
            terminal.set_hexpand(False)
            terminal.set_vexpand(False)
            terminal.set_halign(Gtk.Align.CENTER)
            terminal.set_size_request(640, 240)
            terminal.set_font(self.font.get_font_desc())
            set_vte_palette(terminal, config, Gdk)
            # VTE has an independent insertion cursor. Hide it before the
            # first frame, not just after the renderer finishes.
            terminal.feed(b"\x1b[?25l")
            # A full-width terminal aligns its text to the left even when the
            # terminal widget's halign is CENTER. Use a centred viewport child.
            host = Gtk.CenterBox(hexpand=True, vexpand=True)
            host.set_valign(Gtk.Align.CENTER)
            host.set_center_widget(terminal)
            self._effect_preview_host = host
            self.preview_area.set_child(host)
            self._effect_preview_terminal = terminal
            self.preview_title.set_text(_("Previewing {effect} with your artwork").format(effect=effect))
            self.live_preview_revealer.set_reveal_child(True)
            cancellable = Gio.Cancellable()
            self._effect_preview_cancellable = cancellable
            generation = self._effect_preview_generation

            def on_exited(_terminal, _status):
                if generation == self._effect_preview_generation:
                    self._effect_preview_pid = None
                    # The PTY has exited; keep its last painted frame visible
                    # without displaying the insertion caret.
                    terminal.feed(b"\x1b[?25l")
                    self.preview_title.set_text(_("Preview finished: {effect}").format(effect=effect))

            def spawned(_terminal, pid, error, _data):
                if generation != self._effect_preview_generation:
                    if pid and pid > 0:
                        try:
                            if os.name == "nt":
                                from platform_support import terminate_process
                                terminate_process(pid)
                            else:
                                os.kill(pid, signal.SIGTERM)
                        except (ProcessLookupError, PermissionError):
                            pass
                    return
                if error is not None:
                    self.preview_title.set_text(_("Could not launch {effect}: {error}").format(effect=effect, error=error.message))
                elif pid and pid > 0:
                    self._effect_preview_pid = pid

            terminal.connect("child-exited", on_exited)
            spawn_terminal(terminal=terminal, pty_flags=pty_flags, working_directory=str(Path.home()),
                           argv=[str(binary), "-i", str(artwork), "--frame-rate", "30",
                                 "--no-eol", "--no-restore-cursor", "--anchor-canvas", "c",
                                 *effect_color_arguments(config), effect],
                           envv=None, spawn_flags=GLib.SpawnFlags.DEFAULT, child_setup=None,
                           timeout=-1, cancellable=cancellable, callback=spawned, user_data=None)
        except Exception as error:
            self._stop_effect_preview()
            self.preview_title.set_text(_("Preview failed for {effect}: {error}").format(effect=effect, error=error))
            self.live_preview_revealer.set_reveal_child(True)