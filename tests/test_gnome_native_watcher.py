"""Contracts for the optional, GNOME-specific native idle daemon."""
from _bootstrap import SRC, read_source  # noqa: F401
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class GnomeNativeWatcherTests(unittest.TestCase):
    def test_mutter_protocol(self):
        source = (ROOT / "native/gnome/gnome_idle_watcher.c").read_text()
        for symbol in ("org.gnome.Mutter.IdleMonitor", "AddIdleWatch", "AddUserActiveWatch",
                       "WatchFired", "RemoveWatch", "GetIdletime", "GLib", "GSubprocess"):
            # Actual GLib APIs have g_ prefixes; the implementation uses GIO.
            if symbol == "GLib":
                symbol = "g_main_loop_run"
            self.assertIn(symbol, source)
        self.assertNotIn("PyGObject", source)

    def test_cinnamon_bus_names_share_the_same_source(self):
        source = (ROOT / "native/gnome/gnome_idle_watcher.c").read_text()
        for symbol in ("ASCII_SAVER_CINNAMON_BACKEND", "org.cinnamon.Muffin.IdleMonitor",
                       "/org/cinnamon/Muffin/IdleMonitor/Core",
                       "org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver",
                       "\"cinnamon\""):
            self.assertIn(symbol, source)
        # The lock query must use the backend names, not hardcoded GNOME ones.
        self.assertNotIn('"org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"', source)

    def test_cinnamon_watcher_build_and_service(self):
        installer = (ROOT / "install.sh").read_text()
        self.assertIn("-DASCII_SAVER_CINNAMON_BACKEND", installer)
        self.assertIn('systemd/cinnamon-ascii-saver.service', installer)
        unit = (ROOT / "data/systemd/cinnamon-ascii-saver.service").read_text()
        self.assertIn("WantedBy=graphical-session.target", unit)
        self.assertIn("ASCII Saver Cinnamon idle watcher", unit)

    def test_installer_selects_native_backend(self):
        installer = (ROOT / "install.sh").read_text()
        self.assertIn("gnome_idle_watcher.c", installer)
        self.assertIn('pkg-config --cflags gio-2.0 json-glib-1.0', installer)
        self.assertIn('if [[ "$backend" == kde ]]', installer)
        self.assertIn('service_source="$data_src/systemd/gnome-ascii-saver.service"', installer)
        self.assertNotIn('"$py_src/gnome_idle_watcher.py"', installer)


if __name__ == "__main__":
    unittest.main()
