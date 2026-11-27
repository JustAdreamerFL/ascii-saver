"""Automatic activation is one control: watcher lifecycle plus saved policy."""
import unittest
from unittest.mock import patch

from _bootstrap import read_source  # noqa: F401

import ctl


class ActivationControlTests(unittest.TestCase):
    def test_enabling_persists_policy_and_starts_watcher(self):
        events = []
        with (
            patch.object(ctl, "set_watcher_enabled",
                         side_effect=lambda value: events.append(("watcher", value)) or (True, "ok")),
            patch.object(ctl, "update_config_values",
                         side_effect=lambda values: events.append(("config", values))),
        ):
            ok, message = ctl.set_activation_enabled(True)
        self.assertTrue(ok)
        self.assertIn("enabled", message)
        self.assertEqual(events, [("config", {"enabled": True}), ("watcher", True)])

    def test_failed_watcher_start_reports_error(self):
        with (
            patch.object(ctl, "set_watcher_enabled", return_value=(False, "Could not start")),
            patch.object(ctl, "update_config_values"),
        ):
            ok, message = ctl.set_activation_enabled(True)
        self.assertFalse(ok)
        self.assertEqual(message, "Could not start")

    def test_disabling_persists_policy_before_stopping_watcher(self):
        events = []
        with (
            patch.object(ctl, "set_watcher_enabled",
                         side_effect=lambda value: events.append(("watcher", value)) or (True, "ok")),
            patch.object(ctl, "update_config_values",
                         side_effect=lambda values: events.append(("config", values))),
        ):
            ok, _message = ctl.set_activation_enabled(False)
        self.assertTrue(ok)
        self.assertEqual(events, [("config", {"enabled": False}), ("watcher", False)])

    def test_preferences_show_one_activation_switch(self):
        controls = read_source("preferences_controls.py")
        pages = read_source("preferences_pages.py")
        self.assertNotIn("self.watcher = Adw.SwitchRow()", controls)
        self.assertNotIn('"Idle watcher", self.watcher', pages)
        self.assertIn('"Automatic activation", self.enabled', pages)
        self.assertIn('self.enabled.connect("notify::active", self._toggle_activation)', controls)


if __name__ == "__main__":
    unittest.main()
