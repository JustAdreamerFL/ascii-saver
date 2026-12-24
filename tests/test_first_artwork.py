import tempfile
import unittest
from pathlib import Path
from _bootstrap import SRC
import artwork_selection


class FirstArtworkTests(unittest.TestCase):
    def test_seed_only_missing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            target = base / "profile" / "logo.txt"
            source = SRC.parent / "config" / "logo.txt"
            artwork_selection.seed_artwork(target.parent, source)
            self.assertEqual(target.read_bytes(), source.read_bytes())
            target.write_bytes(b"my drawing")
            artwork_selection.seed_artwork(target.parent, source)
            self.assertEqual(target.read_bytes(), b"my drawing")
            target.unlink()
            target.symlink_to(base / "missing")
            artwork_selection.seed_artwork(target.parent, source)
            self.assertFalse(target.exists())
            self.assertTrue(target.is_symlink())
