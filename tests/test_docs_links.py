import re
import unittest
from _bootstrap import ROOT

LINK = re.compile(r"\]\(([^)#]+\.md)(?:#[^)]*)?\)")


class DocumentationLinkTests(unittest.TestCase):
    def test_local_markdown_links_resolve(self):
        documents = [
            path
            for path in ROOT.rglob("*.md")
            if ".git" not in path.parts and "__pycache__" not in path.parts
        ]
        broken = []
        for document in documents:
            text = document.read_text(encoding="utf-8")
            for target in LINK.findall(text):
                if target.startswith(("http:", "https:", "mailto:")):
                    continue
                if not (document.parent / target).is_file():
                    broken.append(f"{document.relative_to(ROOT)} -> {target}")
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
