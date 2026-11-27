import datetime as dt
import importlib.util
import tempfile
import unittest
from pathlib import Path

from _bootstrap import ROOT


def load_module():
    spec = importlib.util.spec_from_file_location(
        "bump_version", ROOT / "scripts/bump-version.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VersionBumpTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "src").mkdir()
        (self.root / "debian").mkdir()
        (self.root / "packaging/fedora").mkdir(parents=True)
        (self.root / "packaging/arch").mkdir(parents=True)
        (self.root / "data").mkdir()
        (self.root / "VERSION").write_text("0.115.0\n", encoding="utf-8")
        (self.root / "src/build_info.py").write_text(
            'BUILD_VERSION = "0.115.0"\n', encoding="utf-8"
        )
        (self.root / "debian/changelog").write_text(
            "ascii-saver (0.115.0) unstable; urgency=medium\n\n"
            "  * Old.\n\n"
            " -- JustAdreamerFL <Slavouli@gmail.com>  Mon, 24 Nov 2026 00:00:00 +0000\n",
            encoding="utf-8",
        )
        (self.root / "packaging/fedora/ascii-saver.spec").write_text(
            "Name: ascii-saver\nVersion:        0.115.0\n\n%changelog\n"
            "* Mon Nov 24 2026 JustAdreamerFL <Slavouli@gmail.com> - 0.115.0-1\n- Old.\n",
            encoding="utf-8",
        )
        (self.root / "packaging/arch/PKGBUILD").write_text(
            "pkgver=0.115.0\n", encoding="utf-8"
        )
        (self.root / "data/com.github.justadreamerfl.asciisaver.metainfo.xml").write_text(
            '  <releases>\n    <release version="0.115.0" date="2026-11-24"/>\n  </releases>\n',
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_updates_all_release_metadata(self):
        changed = self.module.bump(self.root, "0.116.0", dt.date(2026, 12, 1))
        self.assertEqual(len(changed), 6)
        self.assertEqual((self.root / "VERSION").read_text().strip(), "0.116.0")
        self.assertIn('BUILD_VERSION = "0.116.0"', (self.root / "src/build_info.py").read_text())
        changelog = (self.root / "debian/changelog").read_text()
        self.assertIn("ascii-saver (0.116.0)", changelog)
        self.assertIn("Tue, 01 Dec 2026", changelog)
        spec = (self.root / "packaging/fedora/ascii-saver.spec").read_text()
        self.assertIn("Version:        0.116.0", spec)
        self.assertIn("0.116.0-1", spec)
        self.assertIn("pkgver=0.116.0", (self.root / "packaging/arch/PKGBUILD").read_text())
        metainfo = (self.root / "data/com.github.justadreamerfl.asciisaver.metainfo.xml").read_text()
        self.assertIn('<release version="0.116.0" date="2026-12-01"/>', metainfo)

    def test_second_run_is_idempotent(self):
        self.module.bump(self.root, "0.116.0", dt.date(2026, 12, 1))
        first = {
            "changelog": (self.root / "debian/changelog").read_text(),
            "spec": (self.root / "packaging/fedora/ascii-saver.spec").read_text(),
            "metainfo": (self.root / "data/com.github.justadreamerfl.asciisaver.metainfo.xml").read_text(),
        }
        self.module.bump(self.root, "0.116.0", dt.date(2026, 12, 1))
        self.assertEqual((self.root / "debian/changelog").read_text(), first["changelog"])
        self.assertEqual((self.root / "packaging/fedora/ascii-saver.spec").read_text(), first["spec"])
        self.assertEqual((self.root / "data/com.github.justadreamerfl.asciisaver.metainfo.xml").read_text(), first["metainfo"])

    def test_rejects_invalid_versions(self):
        with self.assertRaises(ValueError):
            self.module.bump(self.root, "0.116", dt.date(2026, 12, 1))


if __name__ == "__main__":
    unittest.main()
