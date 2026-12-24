"""Build a palette-tintable, on-disk preview from real ttfx simulation frames.

This synchronous worker entry point uses no GTK objects or display connection.
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
from zipfile import ZIP_DEFLATED, ZipFile

from effect_catalog import EFFECTS
from preview_tint import SOURCE_BACKGROUND, coverage_mask

_MAX_ARTWORK_BYTES = 2_000_000  # The artwork library's input limit.
_MAX_COLS, _MAX_ROWS = 68, 24  # Artwork, before adding motion space around it.
_MAX_STEPS = 2000
_MAX_FRAME_BYTES = 128 * 1024
_TIMEOUT_SECONDS = 6
_FRAME_COUNT = 25  # Including the poster.
_WIDTH, _HEIGHT = 224, 100
_SGR = re.compile(r'\x1b\[([0-9;]*)m')
_DEFAULT_FG = (242, 242, 242)
# Fractional bounds and opacity for the commonly used fills. These tile without
# seams even when the font's glyph metrics and the preview's cell sizes differ.
_BLOCKS = {
    '█': (0, 0, 1, 1, 1), '▀': (0, 0, 1, .5, 1), '▄': (0, .5, 1, .5, 1),
    '▌': (0, 0, .5, 1, 1), '▐': (.5, 0, .5, 1, 1),
    '░': (0, 0, 1, 1, .25), '▒': (0, 0, 1, 1, .5), '▓': (0, 0, 1, 1, .75),
}


def _channel_table(channel: int) -> bytes:
    # The standard mask takes the max contrast across RGB. Because our frames
    # are opaque, apply that same transform through three byte lookup tables.
    pixels = bytearray(bytes((*SOURCE_BACKGROUND, 255)) * 256)
    pixels[channel::4] = bytes(range(256))
    return coverage_mask(pixels)


_CHANNEL_TABLES = tuple(_channel_table(channel) for channel in range(3))


def _opaque_mask(rgba: bytes) -> bytes:
    red, green, blue = _CHANNEL_TABLES
    return bytes(map(max, rgba[0::4].translate(red), rgba[1::4].translate(green),
                     rgba[2::4].translate(blue)))


def _preview_artwork(artwork: Path) -> tuple[bytes, int, int]:
    if not artwork.is_file():
        raise ValueError('Preview artwork must be a regular file')
    with artwork.open('rb') as source:
        data = source.read(_MAX_ARTWORK_BYTES + 1)
    if len(data) > _MAX_ARTWORK_BYTES:
        raise ValueError('Artwork is too large to preview')
    text = data.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    # ttfx ignores existing colors by default. SGR takes no cells; do not
    # accidentally size or downsample artwork as if its escapes were glyphs.
    if '\x1b' in text:
        text = _SGR.sub('', text)
    if any(not char.isprintable() and char not in '\t\n' for char in text):
        raise ValueError('Artwork contains unsupported control or format characters')
    lines = text.strip('\n').split('\n')
    for i, line in enumerate(lines):
        lines[i] = line.expandtabs(4).rstrip()
    first = next((i for i, line in enumerate(lines) if line), None)
    if first is None:
        raise ValueError('Artwork is empty')
    end = len(lines)
    while not lines[end - 1]:
        end -= 1
    del lines[end:]
    del lines[:first]
    indent = min(len(line) - len(line.lstrip(' ')) for line in lines if line)
    if indent:
        for i, line in enumerate(lines):
            lines[i] = line[indent:]
    width, height = max(map(len, lines)), len(lines)
    if width > _MAX_COLS or height > _MAX_ROWS:
        # Preview very large art proportionally. Keep the nearest *inked* cell
        # in each bucket so that thin lines do not disappear between samples.
        ratio = min(_MAX_COLS / width, _MAX_ROWS / height)
        cols, rows = max(1, round(width * ratio)), max(1, round(height * ratio))
        reduced = [[' '] * cols for _ in range(rows)]
        distances = [[float('inf')] * cols for _ in range(rows)]
        for y, line in enumerate(lines):
            dy = (y + .5) * rows / height
            row = int(dy)
            vertical = (dy - row - .5) ** 2
            for x, char in enumerate(line):
                if char == ' ':
                    continue
                dx = (x + .5) * cols / width
                col = int(dx)
                distance = (dx - col - .5) ** 2 + vertical
                if distance < distances[row][col]:
                    distances[row][col] = distance
                    reduced[row][col] = char
        lines = [''.join(row).rstrip() for row in reduced]
        width, height = cols, rows
    return '\n'.join(lines).encode('utf-8'), max(16, width + 8), max(7, height + 4)


def _dump_frames(command: list[str], text: bytes) -> list[bytes]:
    # Read bounded length-prefixed records instead of retaining a communicate()
    # buffer, and thin samples in place as the total number of steps grows.
    # A watchdog also interrupts blocking pipe reads on Windows (no select()).
    kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, **kwargs) as child:
        timed_out = False

        def expire():
            nonlocal timed_out
            timed_out = True
            child.kill()

        timer = Timer(_TIMEOUT_SECONDS, expire)
        timer.daemon = True
        timer.start()
        samples, stride, count, last = [], 1, 0, None
        try:
            with child.stdin as source:
                source.write(text)
            while header := child.stdout.readline(10):
                if not header.endswith(b'\n') or not header[:-1].isdigit():
                    raise ValueError('Invalid ttfx preview frame header')
                size = int(header)
                if not 0 < size <= _MAX_FRAME_BYTES or count >= _MAX_STEPS:
                    raise ValueError('ttfx preview output exceeds the frame budget')
                frame = child.stdout.read(size)
                if len(frame) != size or child.stdout.read(1) != b'\n':
                    raise ValueError('Incomplete ttfx preview frame')
                if count % stride == 0:
                    samples.append((count, frame))
                    if len(samples) >= _FRAME_COUNT * 2:
                        samples = samples[::2]
                        stride *= 2
                count += 1
                last = frame
            status = child.wait()
        except BaseException as error:
            child.kill()
            if timed_out:
                raise TimeoutError('ttfx timed out generating a preview') from error
            raise
        finally:
            timer.cancel()
            timer.join()
        if timed_out:
            raise TimeoutError('ttfx timed out generating a preview')
        if status != 0 or last is None:
            raise RuntimeError(f'ttfx did not produce a preview (exit {status})')

    if samples[-1][0] != count - 1:
        samples.append((count - 1, last))
    if len(samples) > _FRAME_COUNT:
        samples = [samples[round(i * (len(samples) - 1) / (_FRAME_COUNT - 1))]
                   for i in range(_FRAME_COUNT)]
    return [frame for _, frame in samples]


@lru_cache(maxsize=2048)
def _sgr(params):
    """Decode the SGR emitted by ttfx; cache recurring per-cell styles."""
    values = [int(value) if value else 0 for value in params.split(';')]
    updates = []
    i = 0
    while i < len(values):
        code = values[i]
        if code in (38, 48) and i + 4 < len(values) and values[i + 1] == 2:
            updates.append((code, tuple(values[i + 2:i + 5])))
            i += 5
        else:
            updates.append((code, None))
            i += 1
    return tuple(updates)


class _Rasterizer:
    def __init__(self, cairo, cols: int, rows: int):
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, _WIDTH, _HEIGHT)
        self.ctx = cairo.Context(self.surface)
        self.cols, self.rows = cols, rows
        # Work in terminal-cell units, then fit the entire virtual canvas in the
        # thumbnail, including for tall art. Small fonts need unhinted metrics.
        self.step = min(_WIDTH / (cols * 8), _HEIGHT / (rows * 15))
        self.ctx.translate((_WIDTH - cols * 8 * self.step) / 2,
                           (_HEIGHT - rows * 15 * self.step) / 2)
        self.ctx.scale(self.step, self.step)
        self.family = 'Consolas' if sys.platform == 'win32' else 'monospace'
        self.cairo = cairo
        options = self.ctx.get_font_options()
        options.set_antialias(cairo.ANTIALIAS_GRAY)
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        options.set_hint_style(cairo.HINT_STYLE_NONE)
        self.ctx.set_font_options(options)
        self.bold = None
        self.color = None
        self.advances = {}
        self._font(False)
        ascent, descent, *_ = self.ctx.font_extents()
        self.baseline = (15 + ascent - descent) / 2

    def _font(self, bold):
        if bold != self.bold:
            self.ctx.select_font_face(self.family, self.cairo.FONT_SLANT_NORMAL,
                                      self.cairo.FONT_WEIGHT_BOLD if bold else self.cairo.FONT_WEIGHT_NORMAL)
            self.ctx.set_font_size(13)
            self.bold = bold

    def _source(self, color, alpha=1):
        style = (color, alpha)
        if style != self.color:
            self.ctx.set_source_rgba(*(c / 255 for c in color), alpha)
            self.color = style

    def render(self, frame: bytes) -> bytes:
        self._source(SOURCE_BACKGROUND)
        self.ctx.paint()
        fg, bg, bold = _DEFAULT_FG, None, False
        for y, line in enumerate(frame.decode('utf-8').split('\n')[:self.rows]):
            x = 0
            top = y * 15
            pieces = _SGR.split(line)
            for i, piece in enumerate(pieces):
                if i % 2:
                    for code, color in _sgr(piece):
                        if code == 0:
                            fg, bg, bold = _DEFAULT_FG, None, False
                        elif code == 38 and color is not None:
                            fg = color
                        elif code == 48 and color is not None:
                            bg = color
                        elif code == 39:
                            fg = _DEFAULT_FG
                        elif code == 49:
                            bg = None
                        elif code in (1, 22):
                            bold = code == 1
                    continue
                if bg is None and not piece.strip(' '):
                    x += len(piece)
                    continue
                for char in piece[:max(0, self.cols - x)]:
                    left = x * 8
                    x += 1
                    if bg is not None:
                        self._source(bg)
                        self.ctx.rectangle(left, top, 8, 15)
                        self.ctx.fill()
                    if char == ' ' or not char.isprintable():
                        continue
                    if char in _BLOCKS:
                        dx, dy, width, height, alpha = _BLOCKS[char]
                        self._source(fg, alpha)
                        self.ctx.rectangle(left + dx * 8, top + dy * 15, width * 8, height * 15)
                        self.ctx.fill()
                    else:
                        self._source(fg)
                        self._font(bold)
                        key = (bold, char)
                        offset = self.advances.get(key)
                        if offset is None:
                            offset = (8 - self.ctx.text_extents(char).x_advance) / 2
                            self.advances[key] = offset
                        self.ctx.move_to(left + offset, top + self.baseline)
                        self.ctx.show_text(char)
        self.surface.flush()
        pixels = self.surface.get_data()
        # Cairo RGB24 stores native-endian xRGB in four bytes per pixel.
        ri, gi, bi = (2, 1, 0) if sys.byteorder == 'little' else (1, 2, 3)
        result = bytearray(b'\xff') * (_WIDTH * _HEIGHT * 4)
        result[0::4] = pixels[ri::4]
        result[1::4] = pixels[gi::4]
        result[2::4] = pixels[bi::4]
        return bytes(result)


def generate_pack(binary: Path, artwork: Path, effect: str, target: Path) -> None:
    """Generate and atomically publish one ttfx preview, or raise on failure."""
    if effect not in EFFECTS:
        raise ValueError(f'Unknown ttfx effect: {effect}')
    import cairo  # Optional until the worker is asked to generate a pack.

    text, cols, rows = _preview_artwork(artwork)
    frames = _dump_frames([
        str(binary.resolve()), '--seed', '1', '--frame-rate', '16', '--parity-dump',
        '--max-frames', str(_MAX_STEPS), '--ignore-terminal-dimensions',
        '--canvas-width', str(cols), '--canvas-height', str(rows), '--anchor-text', 'c', effect,
    ], text)
    raster = _Rasterizer(cairo, cols, rows)
    # Rotate the sequence at its loop boundary so cards have a useful poster
    # instead of showing the often empty first simulation frame.
    frames = frames[-1:] + frames[:-1]
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.preview-', suffix='.tmp',
                                         delete=False) as pending:
            partial = Path(pending.name)
            with ZipFile(pending, 'w', compression=ZIP_DEFLATED, compresslevel=3) as archive:
                delays = []
                previous = None
                for i, frame in enumerate(frames):
                    rgba = raster.render(frame)
                    delay = 540 if i == 0 else 115
                    if rgba == previous:
                        delays[-1] = min(1000, delays[-1] + delay)
                        continue
                    slot = len(delays)
                    archive.writestr(f'frames/{slot:03d}.rgba', rgba)
                    archive.writestr(f'masks/{slot:03d}.gray', _opaque_mask(rgba))
                    delays.append(delay)
                    previous = rgba
                archive.writestr('metadata.json', json.dumps({
                    'width': _WIDTH, 'height': _HEIGHT, 'delays_ms': delays,
                    'format_version': 2, 'mask_version': 1,
                }))
        partial.replace(target)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
