#!/usr/bin/env python3
"""Unit tests for the idle/lock inhibitor facade."""

from __future__ import annotations
from _bootstrap import SRC  # noqa: F401

import os
import unittest

import lock_inhibit
from lock_inhibit import LockInhibitor


class FakeReply:
    def __init__(self, value):
        self._value = value

    def unpack(self):
        return self._value


class FakeBus:
    """Minimal stand-in for a Gio.DBusConnection.

    ``answers`` maps a bus name to its Inhibit reply; every other call is
    recorded and answered with Success (or a failure when the name is absent).
    """

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def call_sync(self, destination, path, interface, method, parameters,
                  reply_type, flags, timeout, cancellable):
        self.calls.append((destination, method, parameters.unpack()))
        if method == "Inhibit":
            if destination not in self.answers:
                raise RuntimeError(f"{destination} does not provide Inhibit")
            return FakeReply(self.answers[destination])
        return FakeReply(())


class LockInhibitorTests(unittest.TestCase):
    def _inhibitor(self, answers, enabled=True):
        inhibitor = LockInhibitor(enabled=enabled)
        bus = FakeBus(answers)
        inhibitor._session_bus = lambda: bus
        return inhibitor, bus

    def test_disabled_takes_nothing(self) -> None:
        inhibitor, bus = self._inhibitor(
            {"org.freedesktop.ScreenSaver": (7,)}, enabled=False)
        self.assertFalse(inhibitor.acquire())
        self.assertEqual(bus.calls, [])
        inhibitor.release()
        self.assertEqual(bus.calls, [])

    def test_acquires_screensaver_gnome_and_logind(self) -> None:
        read_fd, write_fd = os.pipe()
        self.addCleanup(lambda: os.close(write_fd))
        inhibitor, bus = self._inhibitor({
            "org.freedesktop.ScreenSaver": (11,),
            "org.gnome.SessionManager": (22,),
            "org.freedesktop.login1": (read_fd,),
        })
        self.assertTrue(inhibitor.acquire())
        self.assertEqual(
            [cookie.kind for cookie in inhibitor._cookies],
            ["screensaver", "gnome", "logind"],
        )
        self.assertEqual(
            [c[2] for c in bus.calls if c[1] == "Inhibit"],
            [(lock_inhibit.APP_NAME, lock_inhibit.INHIBIT_REASON),
             (lock_inhibit.APP_NAME, lock_inhibit.INHIBIT_REASON, 0, 8),
             ("idle", lock_inhibit.APP_NAME, lock_inhibit.INHIBIT_REASON, "block")],
        )
        inhibitor.release()
        released = [(d, m) for d, m, _args in bus.calls if m != "Inhibit"]
        self.assertIn(("org.freedesktop.ScreenSaver", "UnInhibit"), released)
        self.assertIn(("org.gnome.SessionManager", "Uninhibit"), released)
        # The logind pipe descriptor is closed on release.
        with self.assertRaises(OSError):
            os.fstat(read_fd)

    def test_missing_services_do_not_prevent_the_others(self) -> None:
        inhibitor, bus = self._inhibitor({"org.gnome.SessionManager": (5,)})
        self.assertTrue(inhibitor.acquire())
        self.assertEqual([c.kind for c in inhibitor._cookies], ["gnome"])

    def test_no_bus_acquires_nothing(self) -> None:
        inhibitor = LockInhibitor(enabled=True)
        inhibitor._session_bus = lambda: None
        self.assertFalse(inhibitor.acquire())
        inhibitor.release()

    def test_release_without_bus_still_closes_logind_fd(self) -> None:
        read_fd, write_fd = os.pipe()
        self.addCleanup(lambda: os.close(write_fd))
        inhibitor = LockInhibitor(enabled=True)
        inhibitor._cookies.append(lock_inhibit._Cookie("logind", read_fd))
        inhibitor._active = True
        inhibitor._session_bus = lambda: None
        inhibitor.release()
        with self.assertRaises(OSError):
            os.fstat(read_fd)

    def test_release_is_idempotent(self) -> None:
        inhibitor, bus = self._inhibitor({"org.freedesktop.ScreenSaver": (1,)})
        inhibitor.acquire()
        calls = len(bus.calls)
        inhibitor.release()
        inhibitor.release()
        self.assertEqual(
            len([c for c in bus.calls[calls:] if c[1] == "UnInhibit"]), 1)


if __name__ == "__main__":
    unittest.main()
