"""Editor window lifetime: reuse, clearing and parent-close behavior."""
from __future__ import annotations

import ast
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock

from _bootstrap import read_source


def method_from_source(filename, class_name, method, env):
    """Execute a class method's real Python body without importing GTK."""
    tree = ast.parse(read_source(filename))
    owner = next(item for item in tree.body if isinstance(item, ast.ClassDef)
                and item.name == class_name)
    node = next(item for item in owner.body if isinstance(item, ast.FunctionDef)
                and item.name == method)
    node = ast.FunctionDef(name=node.name, args=node.args, body=node.body,
                           decorator_list=[], returns=None, type_comment=None)
    node.args.args = [ast.arg(arg=arg.arg) for arg in node.args.args]
    module = ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[]))
    scope = dict(env)
    exec(compile(module, filename, "exec"), scope)
    return scope[method]


class FakeWindow:
    def __init__(self, *args, **kwargs):
        self.present = Mock()
        self.close = Mock()
        self.destroy = Mock()
        self.connect = Mock()
        self.set_transient_for = Mock()


class FakeArtworkEditor:
    """Mirrors the real editor close contract used by Preferences.

    A clean close reports through the finished callback, which clears the
    Preferences reference. A dirty close is vetoed by the editor's own
    discard confirmation, so the reference stays in place.
    """

    def __init__(self, owner, dirty):
        self.owner = owner
        self.dirty = dirty
        self.present = Mock()

    def close(self):
        if not self.dirty:
            self.owner._default_artwork_editor = None


def closing_dummy(editor=None):
    dummy = types.SimpleNamespace(
        _closed=False,
        artwork_page=types.SimpleNamespace(_closing=Mock()),
        _pack_queue=Mock(),
        _status_timer=None,
        _monitor_model=None,
        _monitor_handler=None,
        _playlist_json_window=None,
        _diagnostics_window=FakeWindow(),
        duration_window=FakeWindow(),
        _performance_window=FakeWindow(),
        _effect_preview_window=None,
        effect_previews={},
        _stop_effect_preview=Mock(), _apply_update_on_close=Mock(),
    )
    dummy._default_artwork_editor = editor
    dummy.get_application = lambda: types.SimpleNamespace(window=None)
    return dummy


def closing_function():
    return method_from_source(
        "settings.py", "SettingsWindow", "_preferences_closing",
        {"GLib": types.SimpleNamespace(source_remove=Mock()),
         "Gtk": types.SimpleNamespace(Window=types.SimpleNamespace(list_toplevels=lambda: []))},
    )


class PreferencesClosingTests(unittest.TestCase):
    def test_clean_artwork_editor_lets_preferences_close(self):
        fn = closing_function()
        dummy = closing_dummy()
        editor = FakeArtworkEditor(dummy, dirty=False)
        dummy._default_artwork_editor = editor
        result = fn(dummy)
        self.assertFalse(result)
        self.assertTrue(dummy._closed)
        for attribute in ("_diagnostics_window", "duration_window", "_performance_window"):
            window = getattr(dummy, attribute)
            # References are cleared after closing, windows saw one close.
            self.assertIsNone(window)
        editor.present.assert_not_called()

    def test_dirty_artwork_editor_vetoes_preferences_close(self):
        fn = closing_function()
        dummy = closing_dummy()
        editor = FakeArtworkEditor(dummy, dirty=True)
        dummy._default_artwork_editor = editor
        diagnostics = dummy._diagnostics_window
        result = fn(dummy)
        self.assertTrue(result)
        self.assertFalse(dummy._closed)
        diagnostics.close.assert_not_called()
        editor.present.assert_called_once()

    def test_no_artwork_editor_closes_tool_windows(self):
        fn = closing_function()
        dummy = closing_dummy(editor=None)
        result = fn(dummy)
        self.assertFalse(result)
        self.assertIsNone(dummy._diagnostics_window)
        self.assertIsNone(dummy.duration_window)
        self.assertIsNone(dummy._performance_window)


class ToolWindowReuseTests(unittest.TestCase):
    def test_performance_window_is_reused_and_cleared(self):
        created = []

        class FakePerformanceWindow(FakeWindow):
            def __init__(self, path):
                super().__init__()
                self.path = path
                created.append(self)

        opener = method_from_source(
            "preferences_actions.py", "PreferenceActionsMixin", "_open_performance",
            {"PerformanceWindow": FakePerformanceWindow, "Path": Path, "os": os},
        )
        closer = method_from_source(
            "preferences_actions.py", "PreferenceActionsMixin", "_performance_closed", {}
        )
        dummy = types.SimpleNamespace()
        dummy._performance_closed = lambda *_args: closer(dummy)
        opener(dummy, None)
        first = dummy._performance_window
        self.assertIsNotNone(first)
        opener(dummy, None)
        self.assertIs(dummy._performance_window, first)
        self.assertEqual(len(created), 1)
        # One present at creation and one when the existing window is reused.
        self.assertEqual(first.present.call_count, 2)
        self.assertFalse(closer(dummy))
        self.assertIsNone(dummy._performance_window)

    def test_duration_window_is_reused_and_cleared(self):
        created = []

        class FakeDurationWindow(FakeWindow):
            def __init__(self):
                super().__init__()
                created.append(self)

        fake_module = types.ModuleType("measurements_ui")
        fake_module.build_window = lambda parent, rows, labels: FakeDurationWindow()
        opener = method_from_source(
            "preferences_actions.py", "PreferenceActionsMixin", "_open_duration_profiles",
            {"Path": Path, "profile": lambda records, min_runs: [],
             "read_records": lambda cache: [], "os": sys.modules["os"]},
        )
        dummy = types.SimpleNamespace(monitor_labels={})
        closer = method_from_source(
            "preferences_actions.py", "PreferenceActionsMixin", "_duration_closed", {}
        )
        dummy._duration_closed = lambda *_args: closer(dummy)
        original = sys.modules.get("measurements_ui")
        sys.modules["measurements_ui"] = fake_module
        try:
            opener(dummy, None)
            first = dummy.duration_window
            opener(dummy, None)
        finally:
            if original is None:
                sys.modules.pop("measurements_ui", None)
            else:
                sys.modules["measurements_ui"] = original
        self.assertIs(dummy.duration_window, first)
        self.assertEqual(len(created), 1)
        self.assertEqual(first.present.call_count, 2)
        self.assertFalse(closer(dummy))
        self.assertIsNone(dummy.duration_window)

    def test_openers_present_existing_windows_by_source_contract(self):
        actions = read_source("preferences_actions.py")
        self.assertIn('existing = getattr(self, "_performance_window", None)', actions)
        self.assertIn('existing = getattr(self, "duration_window", None)', actions)


if __name__ == "__main__":
    unittest.main()
