"""Riff-style per-control padlocks for safe preference scrolling."""
from __future__ import annotations

import ast
import unittest

from _bootstrap import read_source


def source(name: str) -> str:
    return read_source(name)


class PreferencesLockTests(unittest.TestCase):
    def test_each_adjustable_control_gets_its_own_padlock(self):
        ui = source("adwaita_ui.py")
        self.assertIn("class LockablePreferencesGroup(Adw.PreferencesGroup):", ui)
        self.assertIn("SCROLL_INPUT_TYPES = (Gtk.Scale, Gtk.SpinButton)", ui)
        self.assertIn("self.control_locks = {}", ui)
        self.assertIn("for control, control_row in self._scroll_controls(row):", ui)
        self.assertIn("self._add_control_lock(control, control_row)", ui)
        self.assertIn("self.control_locks[control] = lock", ui)
        self.assertNotIn("set_header_suffix", ui)

    def test_padlocks_are_small_flat_toggles_with_riff_icons(self):
        ui = source("adwaita_ui.py")
        self.assertIn("lock = Gtk.ToggleButton()", ui)
        self.assertIn('lock.add_css_class("flat")', ui)
        self.assertIn("lock.set_valign(Gtk.Align.CENTER)", ui)
        self.assertIn('"changes-prevent-symbolic"', ui)
        self.assertIn('"changes-allow-symbolic"', ui)
        self.assertIn("row.add_suffix(lock)", ui)

    def test_padlocks_start_locked_and_toggle_only_their_control(self):
        ui = source("adwaita_ui.py")
        self.assertIn("control.set_sensitive(False)", ui)
        self.assertIn("lock.set_active(True)", ui)
        self.assertIn("def _control_lock_toggled(button, control):", ui)
        self.assertIn("control.set_sensitive(not locked)", ui)
        self.assertIn('button.set_icon_name(', ui)

    def test_tooltip_names_the_locked_control(self):
        ui = source("adwaita_ui.py")
        self.assertIn('title = row.get_title() if hasattr(row, "get_title") else ""', ui)
        self.assertIn('"Lock {control} to prevent accidental changes"', ui)
        self.assertIn("lock.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])", ui)

    def test_repeated_row_insertion_does_not_duplicate_padlocks(self):
        ui = source("adwaita_ui.py")
        self.assertIn("if control in self.control_locks:", ui)

    def test_preference_pages_use_lockable_groups_but_home_does_not(self):
        controls = source("preferences_controls.py")
        pages = source("preferences_pages.py")
        gallery = source("preferences_gallery_view.py")
        try:
            home = source("main_view.py")
        except FileNotFoundError:
            home = ""
        for text in (controls, pages):
            self.assertIn("make_lockable_group", text)
        self.assertIn('self.monitor_rates_group = make_lockable_group("Per-display frame rates")',
                      controls)
        self.assertIn('advanced_group = make_lockable_group("Advanced")', pages)
        # The embedded library page is plain content, not a lockable form.
        self.assertNotIn("make_lockable_group", gallery)
        # Action-only groups do not need padlocks.
        self.assertIn('tools_group = make_group("Tools")', pages)
        if home:
            self.assertIn("make_group(", home)
            self.assertNotIn("make_lockable_group", home)

    def test_no_global_or_group_header_lock_remains(self):
        shell = source("preferences_shell.py")
        self.assertNotIn("preferences_lock", shell)
        self.assertNotIn("_apply_preferences_lock", shell)
        self.assertNotIn("_apply_preferences_lock", source("settings.py"))

    def test_modified_modules_parse(self):
        for name in ("adwaita_ui.py", "preferences_shell.py", "preferences_pages.py",
                     "preferences_controls.py", "preferences_gallery_view.py",
                     "settings.py"):
            ast.parse(source(name))


if __name__ == "__main__":
    unittest.main()
