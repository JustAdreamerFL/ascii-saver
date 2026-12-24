"""Non-modal, single-process ttfx effect preview used by the playlist editor.

The image/card itself selects the effect. The dedicated Play button launches
this separate window so the playlist editor never loses its scroll space.
"""
from __future__ import annotations

import os
import signal
from pathlib import Path
from platform_support import spawn_terminal

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, GLib, Gio, Pango, Adw, Gdk
from window_shortcuts import install_close_shortcuts

import ctl
from artwork_fit import artwork_cells, preview_window_size
from artwork_selection import resolve_preview_artwork
from helpers import load_config, preview_chrome_colors
from palette_engine import set_vte_palette, effect_color_arguments
from i18n import _


class EffectPreviewWindow(Adw.Window):
    def __init__(self, parent: Gtk.Window):
        super().__init__(title=_('ASCII Saver · Effect preview'), transient_for=parent)
        install_close_shortcuts(self, Gtk, Gdk)
        self.set_default_size(1100, 660)
        self.set_resizable(True)
        self._cancellable = None
        self._pid = None
        self._generation = 0
        self._terminal = None
        self._last_play = None
        self._current_artwork = None
        self._preview_padding = 32
        self._preview_fitted = False
        self._style_provider = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # Native header only: the titlebar already supplies a Close button.
        # Replay is kept *in* the preview so it is useful after an effect ends.
        self.title_label = Gtk.Label(label=_('Effect preview'), xalign=0)
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        replay = Gtk.Button(label=_('Replay'))
        replay.set_tooltip_text(_('Run the same effect again'))
        replay.set_sensitive(False)
        replay.add_css_class('preview-action')
        replay.connect('clicked', self._replay)
        self.replay_button = replay

        self.terminal_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.terminal_area.set_vexpand(True)
        root.append(self.terminal_area)
        header = Adw.HeaderBar()
        header.set_title_widget(self.title_label)
        header.pack_end(replay)
        self._preview_header = header
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(root)
        self.set_content(toolbar)
        self._install_preview_styles()
        self.connect('close-request', self._close_requested)

    def _install_preview_styles(self):
        """Match the native headerbar to the configured ttfx background."""
        background, foreground = preview_chrome_colors(load_config(ctl.config_file))
        self.add_css_class('ascii-preview')
        provider = Gtk.CssProvider()
        provider.load_from_data(f"""
        window.ascii-preview {{ background: {background}; }}
        window.ascii-preview headerbar {{
            background: {background}; color: {foreground};
            box-shadow: none; border: none;
        }}
        window.ascii-preview headerbar button {{
            color: {foreground};
        }}
        window.ascii-preview headerbar .preview-action {{
            color: {foreground};
            background-color: alpha({foreground}, 0.10);
        }}
        window.ascii-preview headerbar .preview-action:hover {{
            background-color: alpha({foreground}, 0.18);
        }}
        """.encode())
        display = self.get_display()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self._style_provider = provider

    def _stop(self):
        self._generation += 1
        if self._cancellable is not None:
            self._cancellable.cancel()
            self._cancellable = None
        if self._pid is not None:
            try:
                os.kill(self._pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            self._pid = None
        if self._terminal is not None:
            if self._terminal.get_parent() is self.terminal_area:
                self.terminal_area.remove(self._terminal)
            self._terminal = None

    def _close_requested(self, *_args):
        self._stop()
        if self._style_provider is not None:
            display = self.get_display()
            if display is not None:
                Gtk.StyleContext.remove_provider_for_display(display, self._style_provider)
            self._style_provider = None
        return False  # Destroy the window, no hidden PTY/renderer retained.

    def _fit_preview_window(self) -> None:
        """Size the window to the whole artwork plus terminal padding."""
        if (self._preview_fitted or self._terminal is None
                or self._current_artwork is None):
            return
        if not self.get_realized():
            self.realize()
        try:
            cells = artwork_cells(self._current_artwork.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, ValueError):
            return
        header_height = self._preview_header.measure(
            Gtk.Orientation.VERTICAL, -1).natural
        size = preview_window_size(
            cells,
            (self._terminal.get_char_width(), self._terminal.get_char_height()),
            self._preview_padding,
            header_height,
        )
        if size is None:
            return
        self._preview_fitted = True
        self.set_default_size(*size)
        self.set_size_request(*size)

    def _replay(self, _button=None):
        if self._last_play is not None:
            effect, font_name, palette_config, artwork = self._last_play
            self.play(effect, font_name, palette_config, artwork)

    def play(self, effect: str, font_name: str = 'Monospace 12',
             palette_config: dict | None = None, artwork_path=None):
        self._stop()
        self._last_play = (effect, font_name, palette_config, artwork_path)
        self.replay_button.set_sensitive(True)
        self.title_label.set_text(effect)
        try:
            try:
                gi.require_version('Vte', '3.91')
                from gi.repository import Vte
                terminal = Vte.Terminal()
                pty_flags = Vte.PtyFlags.DEFAULT
            except (ImportError, ValueError):
                # Windows has no VTE; the GTK surface paints the frames.
                from ansi_terminal import AnsiTerminal
                terminal = AnsiTerminal()
                pty_flags = None
            binary = ctl.ttfx_binary
            config = palette_config if palette_config is not None else load_config(ctl.config_file)
            # Match the renderer: a saved per-display artwork overrides the
            # default logo even when per-display palettes are disabled.
            artwork = Path(artwork_path) if artwork_path is not None else resolve_preview_artwork(
                config, ctl.config_dir, ctl.config_dir / 'logo.txt')
            if not (binary.is_file() and os.access(binary, os.X_OK)):
                raise FileNotFoundError(_('Rust renderer unavailable: {path}').format(path=binary))
            if not artwork.is_file():
                raise FileNotFoundError(_('Artwork unavailable: {path}').format(path=artwork))
            terminal.set_hexpand(True)
            terminal.set_vexpand(True)
            terminal.set_font(Pango.FontDescription.from_string(font_name))
            for setter in (terminal.set_margin_top, terminal.set_margin_bottom,
                           terminal.set_margin_start, terminal.set_margin_end):
                setter(self._preview_padding)
            set_vte_palette(terminal, config, Gdk)
            terminal.feed(b"\x1b[?25l")
            self._current_artwork = artwork
            self._terminal = terminal
            self.terminal_area.append(terminal)
            self._fit_preview_window()
            self.present()
            generation = self._generation
            cancellable = Gio.Cancellable()
            self._cancellable = cancellable

            def spawned(_terminal, pid, error, _data):
                if generation != self._generation:
                    if pid and pid > 0:
                        try:
                            if os.name == 'nt':
                                from platform_support import terminate_process
                                terminate_process(pid)
                            else:
                                os.kill(pid, signal.SIGTERM)
                        except (ProcessLookupError, PermissionError):
                            pass
                    return
                if error is not None:
                    self.title_label.set_text(_('Preview launch failed: {error}').format(error=error.message))
                else:
                    self._pid = pid

            def exited(_terminal, _status):
                if generation == self._generation:
                    self._pid = None
                    terminal.feed(b"\x1b[?25l")
                    self.title_label.set_text(_('{effect} · Finished').format(effect=effect))

            terminal.connect('child-exited', exited)
            spawn_terminal(terminal=terminal,
                pty_flags=pty_flags,
                working_directory=str(Path.home()),
                argv=[str(binary), '-i', str(artwork), '--frame-rate', '30',
                      '--no-eol', '--no-restore-cursor',
                      '--anchor-canvas', 'c', *effect_color_arguments(config), effect],
                envv=None, spawn_flags=GLib.SpawnFlags.DEFAULT,
                child_setup=None, timeout=-1,
                cancellable=cancellable, callback=spawned, user_data=None,
            )
        except (OSError, ValueError, GLib.Error) as exc:
            self._stop()
            self.title_label.set_text(_('Could not preview {effect}: {error}').format(effect=effect, error=exc))
            self.present()
