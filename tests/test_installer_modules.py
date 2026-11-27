import re
import unittest
from _bootstrap import ROOT


class InstallerModuleTests(unittest.TestCase):
    def test_development_installer_copies_every_source_module(self):
        installer = (ROOT / "install.sh").read_text(encoding="utf-8")
        installed = set(re.findall(r'install -m 0[0-9]+ "\$py_src/([A-Za-z0-9_]+\.py)"', installer))
        for group in re.findall(r"for module in ([^;]+); do", installer):
            installed.update(f"{name}.py" for name in group.split())
        source = {path.name for path in (ROOT / "src").glob("*.py")}
        self.assertEqual(sorted(source - installed), [])


if __name__ == "__main__":
    unittest.main()
