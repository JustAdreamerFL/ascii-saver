import ast
import unittest

from _bootstrap import read_source


class PreferencesImportTests(unittest.TestCase):
    def test_gallery_view_imports_center_string_dropdown(self):
        tree = ast.parse(read_source("preferences_gallery_view.py"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "adwaita_ui":
                imported.update(alias.name for alias in node.names)
        used = {
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        self.assertIn("center_string_dropdown", used)
        self.assertIn("center_string_dropdown", imported)



class PhotoWindowImportTests(unittest.TestCase):
    def test_photo_window_imports_gdk_for_shortcuts(self):
        tree = ast.parse(read_source("photo_ascii_view.py"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "gi.repository":
                imported.update(alias.name for alias in node.names)
        self.assertIn("Gdk", imported)


if __name__ == "__main__":
    unittest.main()
