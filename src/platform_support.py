"""Platform hooks for the Windows port next to the Unix desktops.

Everything here is stdlib-only and import-safe on both platforms, so the
shared modules can call it without a gi import. Windows calls go through
ctypes; Unix callers keep using the desktop integration they already have.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"


def spawn_terminal(*, terminal, pty_flags, working_directory, argv, envv, spawn_flags,
                   child_setup, timeout, cancellable, callback, user_data):
    """Bridge the extra positional child_setup_data slot in VTE's GI binding."""
    args = (pty_flags, working_directory, argv, envv, spawn_flags, child_setup)
    if pty_flags is not None:
        args += (None,)
    terminal.spawn_async(*args, timeout, cancellable, callback, user_data)


def app_data_dir(env=None) -> Path:
    """Per-user data directory for config-adjacent state."""
    source = os.environ if env is None else env
    if IS_WINDOWS:
        base = source.get("APPDATA") or source.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "ascii-saver"
    return Path(source.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ascii-saver"


# -- Windows session helpers ------------------------------------------
def _user32():
    import ctypes
    return ctypes.windll.user32


def _kernel32():
    import ctypes
    return ctypes.windll.kernel32


def raise_saver_window(handle: int, *, primary: bool) -> None:
    """Keep the mapped saver above the taskbar without moving it off its output."""
    if not IS_WINDOWS:
        return
    from ctypes import wintypes
    api = _user32()
    api.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.INT, wintypes.INT,
                                 wintypes.INT, wintypes.INT, wintypes.UINT]
    # HWND_TOPMOST, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE.
    api.SetWindowPos(handle, -1, 0, 0, 0, 0, 0x13)
    if primary:
        api.SetForegroundWindow.argtypes = [wintypes.HWND]
        api.SetForegroundWindow(handle)


def session_locked() -> bool:
    """Whether the workstation is locked or on the secure desktop.

    OpenInputDesktop fails while the lock screen owns the input desktop;
    that is the documented way to detect it without a hook.
    """
    if not IS_WINDOWS:
        return False
    user32 = _user32()
    desktop = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if desktop:
        user32.CloseDesktop(desktop)
        return False
    return True


def lock_workstation() -> bool:
    if not IS_WINDOWS:
        return False
    return bool(_user32().LockWorkStation())


def windows_input_tick() -> int | None:
    """Timestamp of the last real session input, independent of GTK mapping."""
    if not IS_WINDOWS:
        return None
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    return info.dwTime if _user32().GetLastInputInfo(ctypes.byref(info)) else None


def windows_input_changed(initial: int | None) -> bool:
    current = windows_input_tick()
    return initial is None or current is None or initial != current


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input, system wide."""
    last = windows_input_tick()
    if last is None:
        return 0.0
    tick_now = _kernel32().GetTickCount64()
    # dwTime is a 32-bit tick; extend it against the 64-bit clock.
    elapsed_ms = (tick_now - last) & 0xFFFFFFFF
    return elapsed_ms / 1000.0


def display_required() -> bool:
    """Whether any process currently requests the display to stay on.

    This is the Windows equivalent of a desktop idle inhibitor: media
    players and presentation tools raise ES_DISPLAY_REQUIRED through
    SetThreadExecutionState, and the system aggregates those requests.
    """
    if not IS_WINDOWS:
        return False
    import ctypes

    state = ctypes.c_uint(0)
    # POWER_INFORMATION_LEVEL SystemExecutionState = 16.
    status = ctypes.windll.powrprof.CallNtPowerInformation(
        16, None, 0, ctypes.byref(state), ctypes.sizeof(state))
    if status != 0:
        return False
    return bool(state.value & 0x00000002)  # ES_DISPLAY_REQUIRED


def busy_fullscreen() -> bool:
    """Whether a fullscreen or presentation app owns the screen."""
    if not IS_WINDOWS:
        return False
    import ctypes

    state = ctypes.c_int(0)
    result = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    if result != 0:
        return False
    # QUNS_BUSY (2), QUNS_RUNNING_D3D_FULL_SCREEN (3), QUNS_PRESENTATION_MODE (4).
    return state.value in (2, 3, 4)


def process_alive(pid: int) -> bool:
    """Whether a PID names a live process (Windows has no /proc)."""
    if pid <= 0:
        return False
    if not IS_WINDOWS:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE for WaitForSingleObject
    if not handle:
        return False
    try:
        # WAIT_TIMEOUT (258) means still running; anything else has exited.
        return kernel32.WaitForSingleObject(handle, 0) == 0x102
    finally:
        kernel32.CloseHandle(handle)


def terminate_process(pid: int) -> bool:
    """Terminate a process (the Windows stand-in for SIGTERM)."""
    if pid <= 0:
        return False
    if not IS_WINDOWS:
        import signal as signal_module
        try:
            os.kill(pid, signal_module.SIGTERM)
        except OSError:
            return False
        return True
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 15))
    finally:
        kernel32.CloseHandle(handle)


def process_argv(pid: int) -> tuple[str, ...]:
    """Best-effort command line; empty on Windows where /proc is absent."""
    if IS_WINDOWS:
        return ()
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ()
    return tuple(part.decode("utf-8", "replace") for part in raw.split(b"\0") if part)
