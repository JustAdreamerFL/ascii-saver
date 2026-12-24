#!/usr/bin/env python3
"""Unit tests for the GTK4 ANSI surface used on platforms without VTE.

Constructing a Gtk widget needs a display, so the whole module skips when
Gtk cannot initialize; run it under xvfb-run on a headless host.
"""

from __future__ import annotations
from _bootstrap import SRC  # noqa: F401

import unittest

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, GLib


def display_available() -> bool:
    try:
        return bool(Gtk.init_check())
    except Exception:  # noqa: BLE001 - missing display libraries vary by host
        return False


@unittest.skipUnless(display_available(), "needs a display (run under xvfb-run)")
class AnsiTerminalTests(unittest.TestCase):
    def setUp(self) -> None:
        from ansi_terminal import AnsiTerminal
        self.terminal = AnsiTerminal()

    def row_text(self, index: int) -> str:
        return "".join(cell[0] for cell in self.terminal._rows_data[index]).rstrip()

    def test_short_frame_reaches_gtk_without_waiting_for_a_full_pipe_buffer(self):
        from unittest.mock import Mock, patch
        pipe = Mock()
        pipe.read.side_effect = AssertionError("buffered read can stall small frames")
        pipe.read1.side_effect = [b"ASCII", b""]
        with patch.object(GLib, "idle_add") as dispatch:
            self.terminal._pump(pipe, True)
            dispatch.assert_called_once_with(self.terminal.feed, b"ASCII")

    def test_box_drawing_is_anchored_to_the_grid_not_the_space_advance(self):
        from ansi_terminal import ink_runs
        self.terminal.feed("  │  A界  │")
        row = self.terminal._rows_data[0]
        self.assertEqual(list(ink_runs(row, 0, len(row))),
                         [(2, 1, "│"), (5, 3, "A界"), (10, 1, "│")])

    def test_plain_text_lands_in_the_grid(self) -> None:
        self.terminal.feed(b"HELLO")
        self.assertEqual(self.row_text(0), "HELLO")

    def test_newline_carries_return(self) -> None:
        self.terminal.feed(b"AB\nCD")
        self.assertEqual(self.row_text(0), "AB")
        self.assertEqual(self.row_text(1), "CD")

    def test_sgr_color_is_interned_and_applied(self) -> None:
        self.terminal.feed(b"\x1b[38;2;255;0;128mX")
        style = self.terminal._rows_data[0][0][1]
        fg, _bg, _flags = self.terminal._styles[style]
        self.assertEqual(fg, (255, 0, 128))
        self.terminal.feed(b"\x1b[38;2;255;0;128mY")
        self.assertEqual(self.terminal._rows_data[0][1][1], style)

    def test_256_color_palette(self) -> None:
        from ansi_terminal import xterm_color
        self.assertEqual(xterm_color(196), (255, 0, 0))
        self.assertEqual(xterm_color(16), (0, 0, 0))
        self.assertEqual(xterm_color(231), (255, 255, 255))

    def test_save_restore_and_cursor_up_frame_cycle(self) -> None:
        # The non-tty ttfx stream: save, restore, save, move up, paint.
        self.terminal.feed(b"ONE\r\nTWO\r\n")
        self.terminal.feed(b"\x1b7\x1b8\x1b7\x1b[1A\x1b[38;2;0;255;0mXX\x1b[0m")
        # After one cursor-up from row 2, the paint lands on row 1.
        self.assertEqual(self.row_text(1), "XXO")

    def test_erase_line(self) -> None:
        self.terminal.feed(b"ABCDEF\x1b[1;3H\x1b[K")
        self.assertEqual(self.row_text(0), "AB")

    def test_erase_display(self) -> None:
        self.terminal.feed(b"AAA\r\nBBB\x1b[2J")
        self.assertEqual(self.row_text(0), "")
        self.assertEqual(self.row_text(1), "")

    def test_cursor_position_absolute(self) -> None:
        self.terminal.feed(b"\x1b[3;4HZ")
        self.assertEqual(self.terminal._rows_data[2][3][0], "Z")

    def test_autowrap_and_scroll(self) -> None:
        real_rows = self.terminal._rows
        self.terminal._rows = 2
        self.terminal._reset_grid()
        self.terminal.feed(b"1234567890" * 30)
        # Content scrolled; the last row holds the newest text.
        self.assertTrue(self.row_text(1).endswith("0"))
        self.terminal._rows = real_rows
        self.terminal._reset_grid()

    def test_wide_character_takes_two_cells(self) -> None:
        self.terminal.feed("漢".encode())
        self.assertEqual(self.terminal._rows_data[0][0][0], "漢")
        self.assertEqual(self.terminal._rows_data[0][1][0], "")

    def test_explicit_reset_clears_pen(self) -> None:
        self.terminal.feed(b"\x1b[31m\x1b[0mA")
        fg, _bg, flags = self.terminal._pen
        self.assertIsNone(fg)
        self.assertEqual(flags, 0)


@unittest.skipUnless(display_available(), "needs a display (run under xvfb-run)")
class SpawnTests(unittest.TestCase):
    def test_spawn_reads_output_and_reports_exit(self) -> None:
        from ansi_terminal import AnsiTerminal
        terminal = AnsiTerminal()
        seen = {}
        loop = GLib.MainLoop()

        def on_spawned(_terminal, pid, error, _data):
            seen["pid"] = pid
            seen["error"] = error

        def on_exit(_terminal, status):
            seen["status"] = status
            loop.quit()

        terminal.connect("child-exited", on_exit)
        terminal.spawn_async(
            working_directory=None,
            argv=["/bin/sh", "-c", "printf 'OK\\n'"],
            envv=None,
            spawn_flags=GLib.SpawnFlags.SEARCH_PATH,
            timeout=-1,
            callback=on_spawned,
            user_data=None,
        )
        GLib.timeout_add_seconds(10, loop.quit)
        loop.run()
        self.assertIsNone(seen.get("error"))
        self.assertGreater(seen.get("pid", -1), 0)
        self.assertIn("status", seen)
        text = "".join(cell[0] for cell in terminal._rows_data[0])
        self.assertTrue(text.startswith("OK"))


if __name__ == "__main__":
    unittest.main()
