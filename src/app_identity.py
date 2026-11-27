"""Choose the Preferences application identity and retire stale owners."""
from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gio

APP_ID = "com.github.justadreamerfl.asciisaver"


def _application_owner_pid() -> int | None:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "NameHasOwner",
            GLib.Variant("(s)", (APP_ID,)), GLib.VariantType.new("(b)"),
            Gio.DBusCallFlags.NONE, 500, None,
        )
        if not reply.unpack()[0]:
            return None
        reply = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "GetConnectionUnixProcessID",
            GLib.Variant("(s)", (APP_ID,)), GLib.VariantType.new("(u)"),
            Gio.DBusCallFlags.NONE, 500, None,
        )
        return int(reply.unpack()[0])
    except (GLib.Error, OSError, TypeError):
        return None


def _owner_settings_path(pid: int) -> Path | None:
    try:
        arguments = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return None
    for argument in arguments:
        if argument.endswith(b"settings.py"):
            try:
                return Path(os.fsdecode(argument)).resolve()
            except OSError:
                return None
    return None


def _stop_stale_owner(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return _application_owner_pid() is None
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if _application_owner_pid() is None:
            return True
        time.sleep(0.05)
    return _application_owner_pid() is None


def settings_application_id() -> str:
    pid = _application_owner_pid()
    if pid is None:
        return APP_ID
    owner = _owner_settings_path(pid)
    if owner is not None and owner != Path(__file__).resolve():
        print(
            f"ascii-saver: ending stale Preferences process {pid} "
            f"from {owner}",
            file=sys.stderr,
        )
        if _stop_stale_owner(pid):
            return APP_ID
        print(
            "ascii-saver: stale Preferences did not exit; starting an isolated instance",
            file=sys.stderr,
        )
        return f"{APP_ID}.stale{os.getpid()}"
    return APP_ID
