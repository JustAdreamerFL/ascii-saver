"""Round-trip generated artwork previews through the application's reader."""
from _bootstrap import SRC  # noqa: F401
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from artwork_preview_pack import _dump_frames, generate_pack
from preview_asset import PackedPreview
from preview_tint import coverage_mask


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / 'ttfx-rust' / 'target' / 'release' / 'ttfx'
if not BIN.is_file():
    BIN = BIN.with_suffix('.exe')
HAS_CAIRO = importlib.util.find_spec('cairo') is not None


class PreviewPipeTests(unittest.TestCase):
    def test_partial_output_from_a_stalled_child_times_out(self):
        code = ("import sys,time; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'12\\n'); "
                "sys.stdout.buffer.flush(); time.sleep(20)")
        with patch('artwork_preview_pack._TIMEOUT_SECONDS', .3):
            with self.assertRaises(TimeoutError):
                _dump_frames([sys.executable, '-c', code], b'art')

    def test_oversized_frame_is_refused_before_reading_its_payload(self):
        code = "import sys; sys.stdin.buffer.read(); sys.stdout.buffer.write(b'999999999\\n')"
        with self.assertRaisesRegex(ValueError, 'frame budget'):
            _dump_frames([sys.executable, '-c', code], b'art')


@unittest.skipUnless(HAS_CAIRO and BIN.is_file(), 'requires pycairo and release ttfx')
class RealArtworkPreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artwork = self.root / 'Art Ünicode.txt'
        self.target = self.root / 'previews' / 'art.aspr'
        self.artwork.write_text('   ╭──────╮\n   │█ É Ω▌│\n   ╰──────╯\n', encoding='utf-8')

    def generate(self, effect):
        self.assertIsNone(generate_pack(BIN, self.artwork, effect, self.target))
        with PackedPreview(self.target) as pack, ZipFile(self.target) as archive:
            self.assertIsNone(archive.testzip())
            masks = []
            for i in range(pack.frame_count):
                mask = pack.mask_frame(i)
                self.assertEqual(len(mask), pack.width * pack.height)
                self.assertEqual(mask, archive.read(f'masks/{i:03d}.gray'))
                rgba = pack.frame(i)
                self.assertEqual(len(rgba), len(mask) * 4)
                self.assertEqual(mask, coverage_mask(rgba))
                masks.append(mask)
        self.assertGreater(len(set(masks)), 2)
        self.assertGreater(max(masks[0]), 40)
        return masks

    def test_motion_comes_from_the_requested_effect_and_artwork(self):
        wipe = self.generate('wipe')
        self.assertNotEqual(wipe, self.generate('slide'))
        self.artwork.write_text('   Completely different artwork\n', encoding='utf-8')
        self.assertNotEqual(wipe, self.generate('wipe'))

    def test_color_only_effect_still_animates_the_palette_mask(self):
        self.generate('colorshift')

    def test_existing_sgr_colors_do_not_change_cell_positions(self):
        plain = self.generate('wipe')
        text = self.artwork.read_text(encoding='utf-8')
        self.artwork.write_text(text.replace('É', '\x1b[31mÉ\x1b[0m'), encoding='utf-8')
        self.assertEqual(self.generate('wipe'), plain)

    def test_failed_rasterization_preserves_previous_pack(self):
        self.generate('wipe')
        before = self.target.read_bytes()
        with patch('artwork_preview_pack._Rasterizer.render', side_effect=RuntimeError('test')):
            with self.assertRaisesRegex(RuntimeError, 'test'):
                generate_pack(BIN, self.artwork, 'slide', self.target)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_large_artwork_is_fitted_and_oversized_input_is_refused(self):
        self.artwork.write_text(('█' * 200 + '\n') * 90, encoding='utf-8')
        self.generate('wipe')
        before = self.target.read_bytes()
        self.artwork.write_bytes(b'X' * 2_000_001)
        with self.assertRaises(ValueError):
            generate_pack(BIN, self.artwork, 'wipe', self.target)
        self.assertEqual(self.target.read_bytes(), before)
