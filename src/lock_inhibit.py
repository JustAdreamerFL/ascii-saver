"""Keep the session from locking while the screensaver is showing.

A screensaver that hands the screen to the lock screen is the normal,
safe behavior. Some users prefer the animation to stay visible until the
display would actually power off, so "Inhibit screen lock while running"
is an explicit opt-in setting.

Linux uses the session D-Bus inhibitors that GNOME, KDE and systemd-logind
already expose. Windows uses the thread execution state API, which keeps the
display awake and therefore stops the screen saver and the idle lock that
follows it. Every backend is best-effort: a missing service must never stop
the screensaver from running.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field

INHIBIT_REASON = "ASCII Saver is running"
APP_NAME = "com.github.justadreamerfl.asciisaver"

# GNOME SessionManager flags: 8 = inhibit session idle (blank/lock).
GNOME_IDLE_FLAG = 8


@dataclass
class _Cookie:
    kind: str
    value: object


@dataclass
class LockInhibitor:
    """Acquire every available idle/lock inhibitor once and release them all."""

    enabled: bool = True
    _cookies: list[_Cookie] = field(default_factory=list)
    _active: bool = False

    def acquire(self) -> bool:
        """Take the inhibitors. Returns whether at least one was taken."""
        if not self.enabled or self._active:
            return bool(self._cookies)
        self._active = True
        if sys.platform == "win32":
            self._acquire_windows()
        else:
            self._acquire_dbus()
        return bool(self._cookies)

    def release(self) -> None:
        if not self._active and not self._cookies:
            return
        self._active = False
        if sys.platform == "win32":
            self._release_windows()
        else:
            self._release_dbus()
        self._cookies.clear()

    # -- Linux ---------------------------------------------------------
    def _session_bus(self):
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
        try:
            return Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return None

    def _call(self, bus, destination, path, interface, method, parameters, reply_type):
        """Synchronous D-Bus call with a short timeout; None on any failure."""
        from gi.repository import Gio, GLib
        try:
            reply = bus.call_sync(
                destination, path, interface, method, parameters,
                GLib.VariantType.new(reply_type),
                Gio.DBusCallFlags.NONE, 500, None,
            )
        except Exception:  # noqa: BLE001 - a missing service is not an error
            return None
        return reply.unpack() if reply is not None else None

    def _acquire_dbus(self) -> None:
        bus = self._session_bus()
        if bus is None:
            return
        from gi.repository import GLib
        # KDE Plasma (and other ScreenSaver implementations).
        cookie = self._call(bus, "org.freedesktop.ScreenSaver", "/ScreenSaver",
                            "org.freedesktop.ScreenSaver", "Inhibit",
                            GLib.Variant("(ss)", (APP_NAME, INHIBIT_REASON)), "(u)")
        if cookie:
            self._cookies.append(_Cookie("screensaver", cookie[0]))
        # GNOME Shell / gnome-session.
        cookie = self._call(bus, "org.gnome.SessionManager", "/org/gnome/SessionManager",
                            "org.gnome.SessionManager", "Inhibit",
                            GLib.Variant("(ssuu)", (APP_NAME, INHIBIT_REASON,
                                                   0, GNOME_IDLE_FLAG)), "(u)")
        if cookie:
            self._cookies.append(_Cookie("gnome", cookie[0]))
        # systemd-logind idle inhibitor, honored by both desktops for idle
        # actions (including suspend and lock on many configurations).
        fd = self._call(bus, "org.freedesktop.login1", "/org/freedesktop/login1",
                        "org.freedesktop.login1.Manager", "Inhibit",
                        GLib.Variant("(ssss)", ("idle", APP_NAME, INHIBIT_REASON,
                                                "block")), "(h)")
        if fd:
            self._cookies.append(_Cookie("logind", fd[0]))

    def _release_dbus(self) -> None:
        bus = self._session_bus()
        if bus is None:
            # Without a bus the held file descriptor is still ours to close.
            for cookie in self._cookies:
                if cookie.kind == "logind":
                    _close_fd(cookie.value)
            return
        from gi.repository import GLib
        for cookie in reversed(self._cookies):
            if cookie.kind == "screensaver":
                self._call(bus, "org.freedesktop.ScreenSaver", "/ScreenSaver",
                           "org.freedesktop.ScreenSaver", "UnInhibit",
                           GLib.Variant("(u)", (int(cookie.value),)), "()")
            elif cookie.kind == "gnome":
                self._call(bus, "org.gnome.SessionManager", "/org/gnome/SessionManager",
                           "org.gnome.SessionManager", "Uninhibit",
                           GLib.Variant("(u)", (int(cookie.value),)), "()")
            elif cookie.kind == "logind":
                _close_fd(cookie.value)

    # -- Windows -------------------------------------------------------
    # ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED: the display
    # stays on, so the configured screen saver (and the lock after it) never
    # starts while the ASCII Saver runs.
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_DISPLAY_REQUIRED = 0x00000002

    def _acquire_windows(self) -> None:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        previous = kernel32.SetThreadExecutionState(
            self.ES_CONTINUOUS | self.ES_DISPLAY_REQUIRED | self.ES_SYSTEM_REQUIRED
        )
        if previous:
            self._cookies.append(_Cookie("execution-state", previous))

    def _release_windows(self) -> None:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        if any(cookie.kind == "execution-state" for cookie in self._cookies):
            kernel32.SetThreadExecutionState(self.ES_CONTINUOUS)


def _close_fd(fd) -> None:
    try:
        os.close(int(fd))
    except (OSError, TypeError, ValueError):
        pass
