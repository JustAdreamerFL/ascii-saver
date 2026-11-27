"""Development-channel identity and mixed-installation repair contracts."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path
from unittest.mock import patch

from _bootstrap import ROOT, read_source

import ctl
from build_channel import channel_label, development_build, packaged_build
from component_versions import collect_versions


class BuildChannelTests(unittest.TestCase):
    def test_package_environment_selects_release_channel(self):
        with patch.dict("os.environ", {"ASCII_SAVER_PACKAGE_DIR": "/usr/lib/ascii-saver"}):
            self.assertTrue(packaged_build())
            self.assertFalse(development_build())
            self.assertEqual(channel_label(), "Release package")

    def test_source_install_without_marker_is_not_development(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("build_channel.development_marker", return_value=Path("/nonexistent")),
        ):
            self.assertFalse(packaged_build())
            self.assertFalse(development_build())
            self.assertEqual(channel_label(), "Source install")

    def test_explicit_dev_environment_selects_development_channel(self):
        with patch.dict("os.environ", {"ASCII_SAVER_DEV_BUILD": "1"}, clear=True):
            self.assertFalse(packaged_build())
            self.assertTrue(development_build())
            self.assertEqual(channel_label(), "Development build")

    def test_marker_file_selects_development_channel(self):
        with patch.dict("os.environ", {}, clear=True):
            with patch("build_channel.development_marker", return_value=Path(__file__)):
                self.assertTrue(development_build())
                self.assertEqual(channel_label(), "Development build")

    def test_component_report_exposes_the_channel(self):
        versions = collect_versions(ROOT / "src")
        self.assertIn("channel", versions)
        self.assertIn("Build channel", read_source("component_versions.py"))


class DevelopmentPresentationTests(unittest.TestCase):
    def test_main_window_uses_the_libadwaita_devel_header(self):
        settings = read_source("settings.py")
        shell = read_source("preferences_shell.py")
        self.assertIn('self.add_css_class("devel")', settings)
        self.assertIn('title="ASCII Saver (Development)" if development else "ASCII Saver"',
                      settings)
        self.assertNotIn('label="DEV"', shell)

    def test_about_dialog_marks_development_builds(self):
        menu = read_source("app_menu.py")
        self.assertIn("'ASCII Saver (Development)' if development else 'ASCII Saver'", menu)
        self.assertIn("(development)", menu)
        ast.parse(menu)


class InstallationConflictTests(unittest.TestCase):
    def test_live_conflicts_can_be_reported_without_latent_autostart(self):
        with (
            patch.object(ctl, "watcher_processes",
                         return_value=[(123, "/usr/lib/ascii-saver/ascii-saver-watcher-kde")]),
            patch.object(ctl, "_matches_installed_watcher", return_value=False),
            patch.object(ctl, "package_dir", None),
            patch.object(ctl, "system_autostart_file", Path("/nonexistent")),
            patch.object(ctl, "user_autostart_file", Path("/nonexistent")),
        ):
            self.assertEqual(ctl.watcher_conflicts(include_latent=False),
                             ["/usr/lib/ascii-saver/ascii-saver-watcher-kde (PID 123)"])
            self.assertEqual(ctl.watcher_conflicts(), [
                "/usr/lib/ascii-saver/ascii-saver-watcher-kde (PID 123)"])

    def test_repair_starts_and_verifies_this_installation(self):
        with (
            patch.object(ctl, "watcher_processes", return_value=[]),
            patch.object(ctl, "watcher_pid_file", return_value=None),
            patch.object(ctl, "package_dir", None),
            patch.object(ctl, "service_loaded", return_value=False),
            patch.object(ctl, "set_watcher_enabled", return_value=(True, "enabled")) as enable,
            patch.object(ctl, "wait_for_current_watcher", return_value=True) as verify,
        ):
            ok, message = ctl.resolve_watcher_conflicts()
        self.assertTrue(ok)
        enable.assert_called_once_with(True)
        verify.assert_called_once()
        self.assertIn("active", message)

    def test_repair_fails_when_the_watcher_does_not_stay_running(self):
        with (
            patch.object(ctl, "watcher_processes", return_value=[]),
            patch.object(ctl, "watcher_pid_file", return_value=None),
            patch.object(ctl, "package_dir", None),
            patch.object(ctl, "service_loaded", return_value=False),
            patch.object(ctl, "set_watcher_enabled", return_value=(True, "enabled")),
            patch.object(ctl, "wait_for_current_watcher", return_value=False),
            patch.object(ctl, "watcher_service_error", return_value="another instance is already running"),
        ):
            ok, message = ctl.resolve_watcher_conflicts()
        self.assertFalse(ok)
        self.assertIn("another instance is already running", message)


class InstallerConflictGuardTests(unittest.TestCase):
    def test_normal_installer_ships_channel_module_but_not_dev_marker(self):
        installer = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("build_channel", installer)
        self.assertNotIn(".development-build", installer)
        self.assertNotIn("system_autostart_file", installer)

    def test_dev_installer_marks_the_app_and_hides_package_autostart(self):
        dev_installer = (ROOT / "install-dev.sh").read_text(encoding="utf-8")
        self.assertIn('"$source_dir/install.sh" "$@"', dev_installer)
        self.assertIn(".development-build", dev_installer)
        self.assertIn('system_autostart_file="/etc/xdg/autostart/', dev_installer)
        self.assertIn("Hidden=true", dev_installer)


if __name__ == "__main__":
    unittest.main()
