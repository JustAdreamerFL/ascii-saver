import contextlib
import io
import unittest
from unittest.mock import patch

from _bootstrap import SRC  # noqa: F401

import cli
import ctl


class WatcherCliTests(unittest.TestCase):
    def test_cli_routes_watcher_actions(self):
        parser = cli.make_parser()
        for action, expected in (
            ("on", ["watcher", "on"]),
            ("off", ["watcher", "off"]),
            ("status", ["watcher", "status"]),
        ):
            args = parser.parse_args(["watcher", action])
            self.assertEqual(cli.target_for(args), ("ctl.py", expected))
        args = parser.parse_args(["watcher"])
        self.assertEqual(cli.target_for(args), ("ctl.py", ["watcher", "status"]))

    def test_status_reports_activity_and_login_state(self):
        output = io.StringIO()
        with (
            patch.object(ctl, "watcher_state", return_value=(True, "running")),
            patch.object(ctl, "service_enabled", return_value=False),
            patch.object(ctl, "autostart_configured", return_value=True),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(ctl.command_watcher("status"), 0)
        text = output.getvalue()
        self.assertIn("idle watcher: running", text)
        self.assertIn("active now: yes", text)
        self.assertIn("start at login: yes", text)

    def test_on_and_off_call_watcher_control(self):
        output = io.StringIO()
        with (
            patch.object(ctl, "set_watcher_enabled", return_value=(True, "Idle watcher enabled")) as control,
            patch.object(ctl, "watcher_state", return_value=(True, "running")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(ctl.command_watcher("on"), 0)
            control.assert_called_once_with(True)
            self.assertIn("Idle watcher enabled", output.getvalue())
        output = io.StringIO()
        with (
            patch.object(ctl, "set_watcher_enabled", return_value=(True, "Idle watcher disabled")) as control,
            patch.object(ctl, "watcher_state", return_value=(False, "disabled")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(ctl.command_watcher("off"), 0)
            control.assert_called_once_with(False)
            self.assertIn("Idle watcher disabled", output.getvalue())

    def test_failed_control_returns_nonzero(self):
        output = io.StringIO()
        with (
            patch.object(ctl, "set_watcher_enabled", return_value=(False, "failed")),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(ctl.command_watcher("on"), 1)
        self.assertIn("failed", output.getvalue())


if __name__ == "__main__":
    unittest.main()
