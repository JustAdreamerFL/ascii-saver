"""A small ANSI terminal surface for GTK4, used where VTE is unavailable.

VTE is Linux-only (it needs a Unix PTY), so the Windows build renders the
ttfx output stream itself. The surface keeps a cell grid, parses the subset
of ANSI that ttfx emits (SGR colors, cursor movement, erase, save/restore,
cursor visibility) and paints it with Pango.

It deliberately mirrors the small VTE API surface app.py uses, so the
renderer can swap widgets without a second code path:

    set_font, get_char_width, get_char_height, set_colors, feed, feed_child,
    spawn_async, "child-exited" signal
"""

from __future__ import annotations

import codecs
import os
import unicodedata

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import GLib, GObject, Gtk, Pango, PangoCairo  # noqa: E402

# SGR attribute bits.
BOLD = 1
DIM = 2
ITALIC = 4
UNDERLINE = 8
BLINK = 16
REVERSE = 32
HIDDEN = 64
STRIKE = 128

_BASE_COLORS = (
    (0, 0, 0), (205, 49, 49), (13, 188, 121), (229, 229, 16),
    (36, 114, 200), (188, 63, 188), (17, 168, 205), (229, 229, 229),
)
_BRIGHT_COLORS = (
    (102, 102, 102), (241, 76, 76), (35, 209, 139), (245, 245, 67),
    (59, 142, 234), (214, 112, 214), (41, 184, 219), (255, 255, 255),
)


def xterm_color(index: int) -> tuple[int, int, int]:
    """Resolve an xterm 256-color palette index."""
    index = max(0, min(255, index))
    if index < 8:
        return _BASE_COLORS[index]
    if index < 16:
        return _BRIGHT_COLORS[index - 8]
    if index < 232:
        value = index - 16
        levels = (0, 95, 135, 175, 215, 255)
        return (levels[value // 36], levels[(value // 6) % 6], levels[value % 6])
    gray = 8 + (index - 232) * 10
    return (gray, gray, gray)


def char_width(char: str) -> int:
    """Terminal cell width of one character."""
    if unicodedata.combining(char):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def ink_runs(row, start, end):
    """Position each visible run in terminal cells, including wide continuations."""
    while start < end:
        if row[start][0] == " ":
            start += 1
            continue
        stop = start + 1
        while stop < end and row[stop][0] != " ":
            stop += 1
        yield start, stop - start, "".join(cell[0] for cell in row[start:stop])
        start = stop


class AnsiTerminal(Gtk.DrawingArea):
    """A GTK4 terminal surface that renders ANSI text without VTE."""

    __gsignals__ = {
        "child-exited": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self) -> None:
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_can_focus(True)
        self.set_can_target(True)
        self.set_focusable(True)
        self.set_draw_func(self._draw)

        self._font = Pango.FontDescription.from_string("Monospace 12")
        self._char_w = 8
        self._char_h = 16
        self._measure_font()

        self._cols = 80
        self._rows = 24
        self._styles: list[tuple] = [((242, 242, 242), (0, 0, 0), 0)]
        self._style_ids: dict[tuple, int] = {self._styles[0]: 0}
        self._attr_cache: dict[int, Pango.AttrList] = {}
        self._rows_data: list[list[list]] = []
        self._reset_grid()

        self._default_fg = (242, 242, 242)
        self._default_bg = (0, 0, 0)
        self._pen = (None, None, 0)  # fg, bg, flags
        self._saved_pen = self._pen
        self._row = 0
        self._col = 0
        self._saved_cursor = (0, 0)
        self._autowrap = True
        self._cursor_visible = True

        self._state = "ground"
        self._csi = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")

        self._pid: int | None = None
        self._stdin: int | None = None
        self._subprocess = None
        self._stdout_watch: int | None = None
        self._stderr_watch: int | None = None
        self._child_watch: int | None = None
        self._resize_handler = None
        self._draw_queued = False
        self._spawn_callback = None
        self._spawn_user_data = None

    # -- geometry ------------------------------------------------------
    def _measure_font(self) -> None:
        context = PangoCairo.font_map_get_default().create_context()
        metrics = context.get_metrics(self._font, None)
        if metrics is not None:
            self._char_h = max(1, metrics.get_height() // Pango.SCALE)
        layout = Pango.Layout(context)
        layout.set_font_description(self._font)
        layout.set_text("M", 1)
        width = layout.get_pixel_size()[0]
        self._char_w = max(1, width)

    def set_font(self, description: Pango.FontDescription) -> None:
        self._font = description.copy()
        self._measure_font()

    def get_font(self) -> Pango.FontDescription:
        return self._font

    def get_char_width(self) -> int:
        return self._char_w

    def get_char_height(self) -> int:
        return self._char_h

    def set_colors(self, foreground, background, palette) -> None:
        def rgb(rgba):
            return (round(rgba.red * 255), round(rgba.green * 255),
                    round(rgba.blue * 255))

        self._default_fg = rgb(foreground)
        self._default_bg = rgb(background)
        self._styles[0] = (self._default_fg, self._default_bg, 0)
        self._style_ids = {self._styles[0]: 0}
        self._attr_cache.clear()
        self.queue_draw()

    def set_resize_handler(self, handler) -> None:
        """Call handler(cols, rows) after the widget's grid size changed."""
        self._resize_handler = handler

    def do_size_allocate(self, width, height, baseline):
        Gtk.DrawingArea.do_size_allocate(self, width, height, baseline)
        cols = max(2, width // max(1, self._char_w))
        rows = max(2, height // max(1, self._char_h))
        if (cols, rows) != (self._cols, self._rows):
            self._cols, self._rows = cols, rows
            self._reset_grid()
            if self._resize_handler is not None:
                self._resize_handler(cols, rows)
            self.queue_draw()

    def _reset_grid(self) -> None:
        self._rows_data = [
            [[" ", 0] for _ in range(self._cols)]
            for _ in range(self._rows)
        ]
        self._row = min(getattr(self, "_row", 0), self._rows - 1)
        self._col = min(getattr(self, "_col", 0), self._cols - 1)

    # -- VTE-compatible no-ops -----------------------------------------
    def set_cursor_blink_mode(self, _mode) -> None:
        pass

    def set_cursor_shape(self, _shape) -> None:
        pass

    # -- ANSI parsing --------------------------------------------------
    def feed(self, data) -> None:
        if isinstance(data, str):
            text = data
        else:
            text = self._decoder.decode(bytes(data))
        if text:
            self._consume(text)
            self._schedule_draw()

    def _schedule_draw(self) -> None:
        if not self._draw_queued:
            self._draw_queued = True
            self.queue_draw()

    def _draw(self, _area, cr, width, height):
        self._draw_queued = False
        bg = self._default_bg
        cr.set_source_rgb(bg[0] / 255, bg[1] / 255, bg[2] / 255)
        cr.paint()
        context = self.get_pango_context()
        layout = Pango.Layout(context)
        layout.set_font_description(self._font)
        char_w, row_h = self._char_w, self._char_h
        for index in range(min(self._rows, height // max(1, row_h) + 1)):
            row = self._rows_data[index]
            y = index * row_h
            col = 0
            while col < self._cols:
                style = row[col][1]
                start = col
                while col < self._cols and row[col][1] == style:
                    col += 1
                text = "".join(cell[0] for cell in row[start:col])
                if not text.strip() and style == 0:
                    continue
                fg, cell_bg, flags = self._styles[style]
                fg = fg or self._default_fg
                cell_bg = cell_bg or self._default_bg
                if cell_bg != self._default_bg:
                    cr.set_source_rgb(cell_bg[0] / 255, cell_bg[1] / 255, cell_bg[2] / 255)
                    cr.rectangle(start * char_w, y, (col - start) * char_w, row_h)
                    cr.fill()
                if not text.strip():
                    continue
                layout.set_attributes(self._attr_list(style))
                # Windows fallback fonts can give spaces and box-drawing glyphs
                # different advances. Never let them shift the next column.
                for left, cells, run in ink_runs(row, start, col):
                    layout.set_text(run, -1)
                    advance = layout.get_size()[0] / Pango.SCALE
                    if not advance:
                        continue
                    cr.save()
                    cr.translate(left * char_w, y)
                    cr.scale(cells * char_w / advance, 1)
                    cr.move_to(0, 0)
                    PangoCairo.show_layout(cr, layout)
                    cr.restore()

    def _attr_list(self, style_id: int) -> Pango.AttrList:
        cached = self._attr_cache.get(style_id)
        if cached is not None:
            return cached
        fg, bg, flags = self._styles[style_id]
        fg = fg or self._default_fg
        bg = bg or self._default_bg
        if flags & REVERSE:
            fg, bg = bg, fg
        if flags & HIDDEN:
            fg = bg
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_foreground_new(fg[0] * 257, fg[1] * 257, fg[2] * 257))
        if bg != self._default_bg:
            attrs.insert(Pango.attr_background_new(bg[0] * 257, bg[1] * 257, bg[2] * 257))
        if flags & BOLD:
            attrs.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
        if flags & DIM:
            attrs.insert(Pango.attr_foreground_alpha_new(0x8000))
        if flags & ITALIC:
            attrs.insert(Pango.attr_style_new(Pango.Style.ITALIC))
        if flags & UNDERLINE:
            attrs.insert(Pango.attr_underline_new(Pango.Underline.SINGLE))
        if flags & STRIKE:
            attrs.insert(Pango.attr_strikethrough_new(True))
        self._attr_cache[style_id] = attrs
        return attrs

    def _style_id(self) -> int:
        fg, bg, flags = self._pen
        key = (fg, bg, flags)
        style = self._style_ids.get(key)
        if style is None:
            style = len(self._styles)
            self._styles.append(key)
            self._style_ids[key] = style
        return style

    def _consume(self, text: str) -> None:
        i = 0
        n = len(text)
        while i < n:
            if self._state == "ground":
                j = i
                while j < n and text[j] not in "\x1b\x07\x08\x09\x0a\x0d\x00":
                    j += 1
                if j > i:
                    self._write_text(text[i:j])
                if j == n:
                    return
                char = text[j]
                if char == "\x1b":
                    self._state = "esc"
                elif char == "\x0a":
                    # Emulate the tty's ONLCR: a pipe has no line discipline.
                    self._linefeed()
                    self._col = 0
                elif char == "\x0d":
                    self._col = 0
                elif char == "\x08":
                    self._col = max(0, self._col - 1)
                elif char == "\x09":
                    self._col = min(self._cols - 1, (self._col // 8 + 1) * 8)
                i = j + 1
            elif self._state == "esc":
                char = text[i]
                i += 1
                if char == "[":
                    self._state = "csi"
                    self._csi = ""
                elif char == "]":
                    self._state = "osc"
                elif char == "7":
                    self._saved_cursor = (self._row, self._col)
                    self._saved_pen = self._pen
                    self._state = "ground"
                elif char == "8":
                    self._row, self._col = self._saved_cursor
                    self._pen = self._saved_pen
                    self._state = "ground"
                elif char == "D":
                    self._linefeed()
                    self._state = "ground"
                elif char == "E":
                    self._linefeed()
                    self._col = 0
                    self._state = "ground"
                elif char == "M":
                    if self._row > 0:
                        self._row -= 1
                    self._state = "ground"
                elif char == "c":
                    self._pen = (None, None, 0)
                    self._reset_grid()
                    self._row = self._col = 0
                    self._state = "ground"
                else:
                    self._state = "ground"
            elif self._state == "csi":
                char = text[i]
                i += 1
                if "@" <= char <= "~":
                    self._handle_csi(self._csi, char)
                    self._state = "ground"
                else:
                    self._csi += char
            elif self._state == "osc":
                # OSC payload ends with BEL or ST (ESC \).
                j = text.find("\x07", i)
                k = text.find("\x1b\\", i)
                if k != -1 and (j == -1 or k < j):
                    i = k + 2
                    self._state = "ground"
                elif j != -1:
                    i = j + 1
                    self._state = "ground"
                else:
                    return

    def _write_text(self, text: str) -> None:
        row = self._rows_data[self._row]
        style = self._style_id()
        col = self._col
        for char in text:
            width = char_width(char)
            if width == 0:
                if col > 0:
                    previous = row[col - 1]
                    previous[0] = previous[0] + char
                continue
            if col + width > self._cols:
                if self._autowrap:
                    self._linefeed()
                    row = self._rows_data[self._row]
                    col = 0
                else:
                    col = max(0, self._cols - width)
            cell = row[col]
            cell[0] = char
            cell[1] = style
            col += 1
            if width == 2 and col < self._cols:
                continuation = row[col]
                continuation[0] = ""
                continuation[1] = style
                col += 1
        self._col = min(col, self._cols - 1)

    def _linefeed(self) -> None:
        if self._row + 1 >= self._rows:
            self._rows_data.pop(0)
            self._rows_data.append(
                [[" ", 0] for _ in range(self._cols)])
        else:
            self._row += 1

    def _handle_csi(self, params: str, final: str) -> None:
        private = params.startswith("?")
        if private:
            params = params[1:]
        raw = params.split(";") if params else []
        values = []
        for item in raw:
            try:
                values.append(int(item) if item else 0)
            except ValueError:
                values.append(0)

        def value(index: int, default: int = 0) -> int:
            return values[index] if index < len(values) and values[index] else default

        if final == "m":
            self._sgr(values or [0])
        elif final == "A":
            self._row = max(0, self._row - value(0, 1))
        elif final == "B":
            self._row = min(self._rows - 1, self._row + value(0, 1))
        elif final == "C":
            self._col = min(self._cols - 1, self._col + value(0, 1))
        elif final == "D":
            self._col = max(0, self._col - value(0, 1))
        elif final == "E":
            self._row = min(self._rows - 1, self._row + value(0, 1))
            self._col = 0
        elif final == "F":
            self._row = max(0, self._row - value(0, 1))
            self._col = 0
        elif final == "G":
            self._col = max(0, min(self._cols - 1, value(0, 1) - 1))
        elif final in ("H", "f"):
            self._row = max(0, min(self._rows - 1, value(0, 1) - 1))
            self._col = max(0, min(self._cols - 1, value(1, 1) - 1))
        elif final == "d":
            self._row = max(0, min(self._rows - 1, value(0, 1) - 1))
        elif final == "J":
            self._erase_display(value(0, 0))
        elif final == "K":
            self._erase_line(value(0, 0))
        elif final == "h" and private:
            if 25 in values:
                self._cursor_visible = True
            if 7 in values:
                self._autowrap = True
        elif final == "l" and private:
            if 25 in values:
                self._cursor_visible = False
            if 7 in values:
                self._autowrap = False
        elif final == "s":
            self._saved_cursor = (self._row, self._col)
            self._saved_pen = self._pen
        elif final == "u":
            self._row, self._col = self._saved_cursor
            self._pen = self._saved_pen

    def _erase_line(self, mode: int) -> None:
        row = self._rows_data[self._row]
        if mode == 0:
            span = range(self._col, self._cols)
        elif mode == 1:
            span = range(0, self._col + 1)
        else:
            span = range(0, self._cols)
        for index in span:
            row[index] = [" ", 0]

    def _erase_display(self, mode: int) -> None:
        blank = [[" ", 0] for _ in range(self._cols)]
        if mode == 0:
            self._erase_line(0)
            for index in range(self._row + 1, self._rows):
                self._rows_data[index] = [cell[:] for cell in blank]
        elif mode == 1:
            self._erase_line(1)
            for index in range(0, self._row):
                self._rows_data[index] = [cell[:] for cell in blank]
        else:
            for index in range(self._rows):
                self._rows_data[index] = [cell[:] for cell in blank]

    def _sgr(self, values: list[int]) -> None:
        fg, bg, flags = self._pen
        index = 0
        while index < len(values):
            code = values[index]
            if code == 0:
                fg, bg, flags = None, None, 0
            elif code == 1:
                flags |= BOLD
            elif code == 2:
                flags |= DIM
            elif code == 3:
                flags |= ITALIC
            elif code == 4:
                flags |= UNDERLINE
            elif code == 5:
                flags |= BLINK
            elif code == 7:
                flags |= REVERSE
            elif code == 8:
                flags |= HIDDEN
            elif code == 9:
                flags |= STRIKE
            elif code == 22:
                flags &= ~(BOLD | DIM)
            elif code == 23:
                flags &= ~ITALIC
            elif code == 24:
                flags &= ~UNDERLINE
            elif code == 25:
                flags &= ~BLINK
            elif code == 27:
                flags &= ~REVERSE
            elif code == 28:
                flags &= ~HIDDEN
            elif code == 29:
                flags &= ~STRIKE
            elif 30 <= code <= 37:
                fg = _BASE_COLORS[code - 30]
            elif code == 39:
                fg = None
            elif 40 <= code <= 47:
                bg = _BASE_COLORS[code - 40]
            elif code == 49:
                bg = None
            elif 90 <= code <= 97:
                fg = _BRIGHT_COLORS[code - 90]
            elif 100 <= code <= 107:
                bg = _BRIGHT_COLORS[code - 100]
            elif code in (38, 48):
                target_fg = code == 38
                if index + 1 < len(values) and values[index + 1] == 2:
                    r = values[index + 2] if index + 2 < len(values) else 0
                    g = values[index + 3] if index + 3 < len(values) else 0
                    b = values[index + 4] if index + 4 < len(values) else 0
                    color = (r, g, b)
                    index += 4
                elif index + 1 < len(values) and values[index + 1] == 5:
                    color = xterm_color(values[index + 2] if index + 2 < len(values) else 0)
                    index += 2
                else:
                    color = None
                    index += 1
                if target_fg:
                    fg = color
                else:
                    bg = color
            index += 1
        self._pen = (fg, bg, flags)

    # -- child process -------------------------------------------------
    def spawn_async(self, pty_flags=None, working_directory=None, argv=None,
                    envv=None, spawn_flags=0, child_setup=None, timeout=-1,
                    cancellable=None, callback=None, user_data=None) -> None:
        if argv is None:
            argv = []
        env = dict(os.environ)
        if envv is not None:
            for item in envv:
                key, _, val = item.partition("=")
                env[key] = val
        env["COLUMNS"] = str(self._cols)
        env["LINES"] = str(self._rows)
        if os.name == "nt":
            # GLib spawn routes console children through a helper that opens a
            # console window when the parent is a GUI process. Windows has no
            # PTY anyway, so spawn the child directly without a console.
            self._spawn_windows(
                argv, env, working_directory or os.path.expanduser("~"),
                callback, user_data,
            )
            return
        envp = [f"{key}={val}" for key, val in env.items()]
        flags = GLib.SpawnFlags.SEARCH_PATH | GLib.SpawnFlags.DO_NOT_REAP_CHILD
        self._spawn_callback = callback
        self._spawn_user_data = user_data
        try:
            result = GLib.spawn_async_with_pipes(
                working_directory or os.path.expanduser("~"),
                argv,
                envp,
                flags,
                None,
                None,
                True,
                True,
                True,
            )
        except GLib.Error as error:
            self._spawn_callback = None
            if callback is not None:
                callback(self, -1, error, user_data)
            return
        # PyGObject has returned both (pid, in, out, err) and a named tuple
        # led by a success flag across versions; accept either shape.
        if hasattr(result, "child_pid"):
            pid = result.child_pid
            stdin_fd, stdout_fd, stderr_fd = (
                result.standard_input, result.standard_output, result.standard_error)
        elif len(result) == 5:
            _ok, pid, stdin_fd, stdout_fd, stderr_fd = result
        else:
            pid, stdin_fd, stdout_fd, stderr_fd = result
        self._pid = pid
        self._stdin = stdin_fd
        self._stdout_watch = GLib.io_add_watch(
            stdout_fd,
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._on_readable,
            stdout_fd,
        )
        self._stderr_watch = GLib.io_add_watch(
            stderr_fd,
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
            self._on_stderr,
            stderr_fd,
        )
        self._child_watch = GLib.child_watch_add(
            GLib.PRIORITY_DEFAULT, pid, self._on_child_exit
        )
        if callback is not None:
            callback(self, pid, None, user_data)
            self._spawn_callback = None

    def _spawn_windows(self, argv, env, cwd, callback, user_data) -> None:
        """Start the child with CreateProcess and no console window."""
        import subprocess
        import threading

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=flags,
            )
        except OSError as error:
            if callback is not None:
                callback(self, -1, error, user_data)
            return
        self._subprocess = proc
        self._pid = proc.pid
        self._stdin = proc.stdin.fileno()
        # GLib's io watch does not deliver pipe data reliably on Windows, so
        # plain threads read the pipes and hand the bytes to the main loop.
        threading.Thread(target=self._pump, args=(proc.stdout, True), daemon=True).start()
        threading.Thread(target=self._pump, args=(proc.stderr, False), daemon=True).start()
        threading.Thread(target=self._reap, args=(proc,), daemon=True).start()
        if callback is not None:
            callback(self, proc.pid, None, user_data)

    def _pump(self, stream, is_stdout: bool) -> None:
        while True:
            try:
                data = stream.read1(65536)
            except (OSError, ValueError):
                data = b""
            if not data:
                break
            if is_stdout:
                GLib.idle_add(self.feed, data)
            else:
                GLib.idle_add(self._write_stderr, data)

    def _write_stderr(self, data) -> bool:
        import sys
        sys.stderr.write(data.decode("utf-8", "replace"))
        sys.stderr.flush()
        return False

    def _reap(self, proc) -> None:
        status = proc.wait()
        GLib.idle_add(self._on_child_exit, proc.pid, status)

    def _on_readable(self, _fd, condition, read_fd) -> bool:
        try:
            data = os.read(read_fd, 1 << 16)
        except OSError:
            data = b""
        if data:
            self.feed(data)
            return True
        self._stdout_watch = None
        try:
            os.close(read_fd)
        except OSError:
            pass
        return False

    def _on_stderr(self, _fd, condition, read_fd) -> bool:
        try:
            data = os.read(read_fd, 1 << 16)
        except OSError:
            data = b""
        if data:
            import sys
            sys.stderr.write(data.decode("utf-8", "replace"))
            sys.stderr.flush()
            return True
        self._stderr_watch = None
        try:
            os.close(read_fd)
        except OSError:
            pass
        return False

    def _on_child_exit(self, pid, status) -> None:
        self._child_watch = None
        self._pid = None
        if self._stdin is not None:
            try:
                if self._subprocess is not None:
                    self._subprocess.stdin.close()
                else:
                    os.close(self._stdin)
            except OSError:
                pass
            self._stdin = None
        # GLib on Windows reports the process exit code directly; the Unix
        # encoding is only meaningful with a real waitpid.
        self.emit("child-exited", status)

    def feed_child(self, data) -> None:
        """Send input to the child, or stop it for Ctrl+C.

        A pipe is not a console: byte 3 would never raise SIGINT on Windows,
        so the interrupt is delivered by terminating the child, which then
        reports a non-zero exit exactly like an interrupted animation.
        """
        data = bytes(data)
        if data == b"\x03":
            self.terminate_child()
            return
        if self._stdin is not None:
            try:
                os.write(self._stdin, data)
            except OSError:
                pass

    def terminate_child(self) -> None:
        pid = self._pid
        if pid is None:
            return
        if os.name == "nt":
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
            if handle:
                ctypes.windll.kernel32.TerminateProcess(handle, 1)
                ctypes.windll.kernel32.CloseHandle(handle)
        else:
            try:
                os.kill(pid, 15)
            except OSError:
                pass

    def get_child_pid(self) -> int | None:
        return self._pid
