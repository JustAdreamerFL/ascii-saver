import unittest

from _bootstrap import read_source


class AccessibilityTests(unittest.TestCase):
    def test_icon_only_controls_expose_accessible_labels(self):
        checks = {
            "preferences_controls.py": [
                '["Restore default palette"]',
                '["Use shared palette colors"]',
                '["Use default artwork"]',
                '["Screensaver font"]',
                '["Background color"]',
                '"{scope} color {position}"',
                '"{display} artwork file"',
            ],
            "preferences_defaults.py": ['"Reset to {value}"'],
            "preferences_gallery_view.py": ['"Preview {effect} with your artwork"'],
            "playlist_editor.py": ['[Gtk.AccessibleProperty.LABEL], [label]', "'Preview {effect}'.format(effect=effect)"],
            "diagnostics_view.py": ['["Refresh component status"]'],
            "preferences_pages.py": ['["Restore default background color"]'],
        }
        for filename, snippets in checks.items():
            source = read_source(filename)
            for snippet in snippets:
                with self.subTest(file=filename, snippet=snippet):
                    self.assertIn(snippet, source)


if __name__ == "__main__":
    unittest.main()
