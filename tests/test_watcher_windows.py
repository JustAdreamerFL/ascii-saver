#!/usr/bin/env python3
"""Policy tests for the Windows idle watcher (no Windows required)."""

from __future__ import annotations
from _bootstrap import SRC  # noqa: F401

import unittest
from unittest.mock import patch

import watcher_windows


class ShouldRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.watcher = watcher_windows.WindowsWatcher()

    def check(self, config, *, locked=False, idle=999.0, inhibited=False,
              fullscreen=False, running=False):
        with patch.multiple(
            watcher_windows,
            session_locked=lambda: locked,
            idle_seconds=lambda: idle,
            display_required=lambda: inhibited,
            busy_fullscreen=lambda: fullscreen,
        ), patch.object(watcher_windows.WindowsWatcher, "_renderer_running",
                        lambda _self: running):
            return self.watcher.should_run(config)

    def test_watcher_cannot_own_the_renderer_pid_or_stop_manual_playback(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'XDG_RUNTIME_DIR': tmp}):
            self.assertTrue(self.watcher.claim_pid_file())
            self.assertFalse(watcher_windows.helpers.pid_file_path().exists())
            self.assertTrue(self.watcher.pid_file.name.startswith('ascii-saver-watcher-'))
            self.watcher.release_pid_file()
        with patch.object(watcher_windows.helpers, 'current_saver_pid', return_value=12345), \
                patch('platform_support.terminate_process') as stop:
            self.watcher.stop_renderer('user active')
            stop.assert_not_called()

    def test_bundled_playback_uses_python_not_a_shell(self):
        import ctl
        from pathlib import Path
        with patch.object(ctl.sys, 'platform', 'win32'), patch.dict('os.environ', {}, clear=True):
            self.assertEqual(ctl.playback_argv(), [str(ctl.python_binary), str(Path(ctl.__file__).resolve().with_name('app.py'))])

    def test_disabled_blocks(self) -> None:
        self.assertEqual(self.check({"enabled": False})[0], False)
        self.assertEqual(self.check({"enabled": False})[1], "disabled")

    def test_locked_blocks(self) -> None:
        allowed, reason = self.check({"enabled": True}, locked=True)
        self.assertFalse(allowed)
        self.assertEqual(reason, "session locked")

    def test_active_user_blocks(self) -> None:
        allowed, reason = self.check({"enabled": True, "idle_delay": 120}, idle=30)
        self.assertFalse(allowed)
        self.assertEqual(reason, "user active")

    def test_idle_runs(self) -> None:
        allowed, reason = self.check({"enabled": True, "idle_delay": 10})
        self.assertTrue(allowed)
        self.assertEqual(reason, "idle")

    def test_inhibitor_blocks_start_only(self) -> None:
        config = {"enabled": True, "idle_delay": 10, "respect_inhibitors": True}
        allowed, reason = self.check(config, inhibited=True)
        self.assertFalse(allowed)
        self.assertEqual(reason, "inhibited by another application")
        # Our own renderer holds the display inhibitor; do not fight it.
        self.assertTrue(self.check(config, inhibited=True, running=True)[0])

    def test_inhibitor_setting_off(self) -> None:
        config = {"enabled": True, "idle_delay": 10, "respect_inhibitors": False}
        self.assertTrue(self.check(config, inhibited=True)[0])

    def test_fullscreen_blocks_start_only(self) -> None:
        config = {"enabled": True, "idle_delay": 10, "ignore_fullscreen": True}
        allowed, reason = self.check(config, fullscreen=True)
        self.assertFalse(allowed)
        self.assertEqual(reason, "fullscreen application")
        self.assertTrue(self.check(config, fullscreen=True, running=True)[0])

    def test_fullscreen_setting_off(self) -> None:
        config = {"enabled": True, "idle_delay": 10, "ignore_fullscreen": False}
        self.assertTrue(self.check(config, fullscreen=True)[0])


class PlatformHelperTests(unittest.TestCase):
    def test_synthetic_motion_does_not_count_as_windows_input(self):
        import platform_support as platform
        with patch.object(platform, 'IS_WINDOWS', True), patch.object(platform, '_user32') as lib:
            def report(info):
                info._obj.dwTime = 123
                return True
            lib.return_value.GetLastInputInfo.side_effect = report
            self.assertFalse(platform.windows_input_changed(123))
            self.assertTrue(platform.windows_input_changed(122))
            self.assertTrue(platform.windows_input_changed(None))
            lib.return_value.GetLastInputInfo.side_effect = lambda _: False
            self.assertTrue(platform.windows_input_changed(123))

    def test_raise_fullscreen_without_changing_monitor_bounds(self):
        import platform_support as platform
        with patch.object(platform, 'IS_WINDOWS', True), patch.object(platform, '_user32') as lib:
            platform.raise_saver_window(123, primary=True)
            api = lib.return_value
            api.SetWindowPos.assert_called_once_with(123, -1, 0, 0, 0, 0, 0x13)
            api.SetForegroundWindow.assert_called_once_with(123)
            platform.raise_saver_window(456, primary=False)
            api.SetForegroundWindow.assert_called_once_with(123)

    def test_idle_seconds_is_zero_without_windows(self) -> None:
        import platform_support
        if platform_support.IS_WINDOWS:
            self.skipTest("Windows host")
        self.assertEqual(platform_support.idle_seconds(), 0.0)
        self.assertFalse(platform_support.session_locked())
        self.assertFalse(platform_support.display_required())
        self.assertFalse(platform_support.busy_fullscreen())

    def test_process_alive_for_self(self) -> None:
        import os
        import platform_support
        self.assertTrue(platform_support.process_alive(os.getpid()))
        self.assertFalse(platform_support.process_alive(0))


if __name__ == "__main__":
    unittest.main()
