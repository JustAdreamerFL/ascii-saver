#!/usr/bin/env python3
"""Control utility for ASCII Saver."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from screen_lock_backend import select_screen_lock_backend
from component_versions import collect_versions, troubleshooting_report
from gnome_dock import discover as discover_dock, report as dock_report, apply as dock_apply, restore as dock_restore
from helpers import (
    DEFAULT_CONFIG as DEFAULT_CONFIG,
    editor_argv,
    load_config as load_config_file,
    new_config,
    pid_from_file,
    process_matches_saver,
    process_matches_watcher,
    read_version,
    runtime_dir,
    send_signal_if_matches,
)
from i18n import _


home = Path.home()
config_home = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
config_dir = config_home / "ascii-saver"
config_file = config_dir / "config.json"
package_dir = os.environ.get("ASCII_SAVER_PACKAGE_DIR")
data_dir = Path(package_dir).expanduser() if package_dir else data_home / "ascii-saver"


def _packaged_command(name: str) -> Path:
    return Path(shutil.which(name) or f"/usr/bin/{name}")


if package_dir:
    backend = os.environ.get("ASCII_SAVER_BACKEND")
    if not backend:
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
        if "GNOME" in desktop:
            backend = "gnome"
        elif "CINNAMON" in desktop:
            backend = "cinnamon"
        else:
            backend = "kde"
    watcher_default = data_dir / f"ascii-saver-watcher-{backend}"
    ttfx_default = data_dir / "ttfx"
    python_default = Path(shutil.which("python3") or "/usr/bin/python3")
    launcher_default = _packaged_command("ascii-saver")
    settings_default = _packaged_command("ascii-saver-settings")
    autostart_default = Path(
        "/etc/xdg/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop"
    )
else:
    watcher_default = data_dir / "ascii-saver-watcher"
    ttfx_default = data_dir / "venv" / "bin" / "ttfx"
    python_default = data_dir / "venv" / "bin" / "python"
    launcher_default = home / ".local" / "bin" / "ascii-saver"
    settings_default = home / ".local" / "bin" / "ascii-saver-settings"
    autostart_default = (
        config_home / "autostart" / "com.github.justadreamerfl.asciisaver.Watcher.desktop"
    )

if sys.platform == "win32":
    # Windows has no systemd, .desktop autostart or native watcher binary:
    # the watcher is a Python script started through the Run key.
    data_dir = Path(__file__).resolve().parent
    watcher_default = data_dir / "watcher_windows.py"
    ttfx_default = data_dir / "ttfx.exe"
    python_default = Path(sys.executable)
    launcher_default = data_dir.parent / "bin" / "ascii-saver.cmd"
    settings_default = data_dir / "settings.py"

watcher_binary = Path(
    os.environ.get("ASCII_SAVER_WATCHER_BINARY", watcher_default)
)
ttfx_binary = Path(os.environ.get("ASCII_SAVER_TTFX", ttfx_default))
python_binary = Path(os.environ.get("ASCII_SAVER_PYTHON", python_default))
launcher = Path(os.environ.get("ASCII_SAVER_LAUNCHER", launcher_default))
settings_launcher = Path(
    os.environ.get("ASCII_SAVER_SETTINGS_LAUNCHER", settings_default)
)
service = "ascii-saver.service"
user_autostart_file = (
    config_home / "autostart" / "com.github.justadreamerfl.asciisaver.Watcher.desktop"
)
system_autostart_file = Path(
    "/etc/xdg/autostart/com.github.justadreamerfl.asciisaver.Watcher.desktop"
)
autostart_file = Path(
    os.environ.get("ASCII_SAVER_AUTOSTART_FILE", autostart_default)
)
VERSION = read_version()
LAUNCH_TIMEOUT_SECONDS = 3.0
STOP_TIMEOUT_SECONDS = 2.5
STOP_POLL_SECONDS = 0.05


def process_matches_installed_saver(pid: int) -> bool:
    return process_matches_saver(pid, data_dir / "app.py")


def process_matches_installed_watcher(pid: int) -> bool:
    return process_matches_watcher(pid, watcher_binary)


def _uid() -> int:
    """Per-user runtime file suffix; Windows has no getuid."""
    return getattr(os, "getuid", lambda: 0)()


def pid_file() -> Path | None:
    directory = runtime_dir()
    return None if directory is None else directory / f"ascii-saver-{_uid()}.pid"


def watcher_pid_file() -> Path | None:
    directory = runtime_dir()
    return None if directory is None else directory / f"ascii-saver-watcher-{_uid()}.pid"


def systemd_user_available() -> bool:
    executable = shutil.which("systemctl")
    if executable is None:
        return False
    return subprocess.run(
        [executable, "--user", "show-environment"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode == 0


def service_loaded() -> bool:
    if not systemd_user_available():
        return False
    completed = subprocess.run(
        ["systemctl", "--user", "show", "-p", "LoadState", "--value", service],
        text=True,
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip() not in ("", "not-found")


def service_active() -> bool:
    if not service_loaded():
        return False
    return subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", service], check=False
    ).returncode == 0


def service_enabled() -> bool:
    if not service_loaded():
        return False
    completed = subprocess.run(
        ["systemctl", "--user", "is-enabled", service],
        text=True,
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip() in ("enabled", "enabled-runtime")


def watcher_service_error() -> str:
    """Last service error for diagnosing a watcher that exits immediately."""
    try:
        completed = subprocess.run(
            ["journalctl", "--user", "-u", service, "-n", "1", "--no-pager", "-o", "cat"],
            text=True,
            capture_output=True,
            check=False,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    lines = (completed.stdout or completed.stderr).strip().splitlines()
    return lines[-1][:200] if lines else ""


def wait_for_current_watcher(timeout: float = 3.0) -> bool:
    """Wait until a PID file proves this installation's watcher is running."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if current_watcher_pid() is not None:
            return True
        time.sleep(0.05)
    return current_watcher_pid() is not None


def wait_for_active_service(timeout: float = 3.0) -> bool:
    """Wait until both systemd and the watcher PID confirm the unit is alive."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if current_watcher_pid() is not None and service_active():
            return True
        time.sleep(0.05)
    return current_watcher_pid() is not None and service_active()


def autostart_hidden(path: Path) -> bool:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(
        line.strip().lower() in ("hidden=true", "x-gnome-autostart-enabled=false")
        for line in lines
    )


def autostart_configured() -> bool:
    if sys.platform == "win32":
        return windows_autostart_configured()
    if system_autostart_file.is_file():
        return not (user_autostart_file.is_file() and autostart_hidden(user_autostart_file))
    return autostart_file.is_file() and not autostart_hidden(autostart_file)


WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOWS_RUN_VALUE = "ASCII Saver Watcher"


def _windows_autostart_command() -> str:
    return subprocess.list2cmdline([str(python_binary), str(watcher_binary)])


def windows_autostart_configured() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            value, _kind = winreg.QueryValueEx(key, WINDOWS_RUN_VALUE)
    except OSError:
        return False
    return bool(value)


def set_windows_autostart(enabled: bool) -> None:
    """Start the watcher at login through the per-user Run key."""
    import winreg
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            winreg.SetValueEx(
                key, WINDOWS_RUN_VALUE, 0, winreg.REG_SZ, _windows_autostart_command()
            )
        else:
            try:
                winreg.DeleteValue(key, WINDOWS_RUN_VALUE)
            except OSError:
                pass


def _spawn_argv(argv: list[str]) -> list[str]:
    """Run .cmd/.bat launchers through cmd.exe; CreateProcess cannot."""
    if sys.platform == "win32" and argv and Path(argv[0]).suffix.lower() in (".cmd", ".bat"):
        return ["cmd.exe", "/c", *argv]
    return argv


def _write_autostart(path: Path, *, hidden: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if hidden:
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=ASCII Saver idle watcher\n"
            "Hidden=true\n"
        )
    else:
        body = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=ASCII Saver idle watcher\n"
            f"Exec={watcher_binary}\n"
            "Terminal=false\n"
            "NoDisplay=true\n"
            "X-GNOME-Autostart-enabled=true\n"
        )
    temporary = path.with_suffix(".tmp")
    temporary.write_text(body, encoding="utf-8")
    temporary.replace(path)


def watcher_state() -> tuple[bool, str]:
    """Return (running, state id).

    The id is stable for callers that branch on it; watcher_state_text()
    returns the translated label.
    """
    if current_watcher_pid() is not None:
        return True, "running"
    if service_active():
        return True, "systemd"
    if service_enabled() or autostart_configured():
        return False, "login"
    return False, "disabled"


def watcher_state_text(state: str) -> str:
    return {
        "running": _("running"),
        "systemd": _("systemd user service active"),
        "login": _("inactive (starts at next login)"),
        "disabled": _("disabled"),
    }.get(state, state)


def _start_watcher() -> bool:
    if not watcher_binary.is_file():
        return False
    log_dir = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "ascii-saver"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log = (log_dir / "watcher.log").open("ab")
    except OSError:
        log = subprocess.DEVNULL
    try:
        command = [str(watcher_binary)]
        extra = {}
        if sys.platform == "win32":
            command = [str(python_binary), str(watcher_binary)]
            extra = {
                "creationflags": getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            }
        subprocess.Popen(
            command,
            start_new_session=True,
            stdout=log,
            stderr=log,
            **extra,
        )
    except OSError:
        return False
    finally:
        if log is not subprocess.DEVNULL:
            log.close()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if current_watcher_pid() is not None:
            return True
        time.sleep(0.05)
    return current_watcher_pid() is not None


def _stop_watcher() -> None:
    pid = current_watcher_pid()
    if pid is None:
        return
    try:
        send_signal_if_matches(pid, signal.SIGTERM, process_matches_installed_watcher)
    except PermissionError:
        return
    deadline = time.monotonic() + 2.0
    while process_matches_installed_watcher(pid) and time.monotonic() < deadline:
        time.sleep(0.05)


def set_watcher_enabled(enabled: bool) -> tuple[bool, str]:
    if sys.platform == "win32":
        return _set_watcher_enabled_windows(enabled)
    if enabled:
        if package_dir:
            # A removed development install can leave an ascii-saver.service
            # pointing at a deleted ~/.local/bin watcher. Use the packaged
            # autostart path instead of resurrecting that stale unit.
            if service_loaded():
                subprocess.run(
                    ["systemctl", "--user", "disable", "--now", service],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            if user_autostart_file.exists():
                user_autostart_file.unlink()
            if not _start_watcher() and not autostart_configured():
                return False, _("Could not start the idle watcher")
        else:
            if service_loaded():
                if system_autostart_file.is_file() and not (
                    user_autostart_file.is_file() and autostart_hidden(user_autostart_file)
                ):
                    # The distro package's login entry must not compete with
                    # this source install for the per-user watcher lock.
                    _write_autostart(user_autostart_file, hidden=True)
                subprocess.run(
                    ["systemctl", "--user", "reset-failed", service],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                completed = subprocess.run(
                    ["systemctl", "--user", "enable", "--now", service],
                    text=True,
                    capture_output=True,
                    check=False,
                )
                if completed.returncode != 0:
                    detail = (completed.stderr or completed.stdout).strip().splitlines()
                    return False, detail[-1] if detail else _("Could not enable the watcher service")
                if not wait_for_active_service():
                    detail = watcher_service_error()
                    return False, (_("The idle watcher service exited: {detail}").format(detail=detail)
                                   if detail else _("The idle watcher service exited."))
            else:
                if autostart_file.exists() and autostart_hidden(autostart_file):
                    autostart_file.unlink()
                if not autostart_file.exists():
                    _write_autostart(autostart_file, hidden=False)
                if not _start_watcher():
                    return False, _("Could not start the idle watcher")
        return True, _("Idle watcher enabled")
    if package_dir:
        if service_loaded():
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", service],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        _stop_watcher()
        _write_autostart(user_autostart_file, hidden=True)
    else:
        if service_loaded():
            completed = subprocess.run(
                ["systemctl", "--user", "disable", "--now", service],
                text=True,
                capture_output=True,
                check=False,
            )
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout).strip().splitlines()
                return False, detail[-1] if detail else _("Could not disable the watcher service")
        else:
            _stop_watcher()
            if autostart_file.exists():
                _write_autostart(autostart_file, hidden=True)
    return True, _("Idle watcher disabled")


def _set_watcher_enabled_windows(enabled: bool) -> tuple[bool, str]:
    """Enable or disable the watcher through the Run key and a live process."""
    if enabled:
        set_windows_autostart(True)
        if not _start_watcher() and not windows_autostart_configured():
            return False, _("Could not start the idle watcher")
        return True, _("Idle watcher enabled")
    _stop_watcher()
    set_windows_autostart(False)
    return True, _("Idle watcher disabled")


def set_activation_enabled(enabled: bool) -> tuple[bool, str]:
    """Keep the activation preference and the watcher lifecycle in agreement.

    Preferences expose automatic activation as one switch, so enabling it must
    also persist the policy the watcher reads, and disabling it must stop the
    watcher instead of leaving a process that ignores the saved preference.
    """
    if enabled:
        update_config_values({"enabled": True})
        ok, message = set_watcher_enabled(True)
        if not ok:
            return ok, message
        return True, _("Automatic activation enabled")
    update_config_values({"enabled": False})
    return set_watcher_enabled(False)


def load_config() -> dict:
    return load_config_file(config_file)


def load_raw_config() -> dict:
    """The config file as written, without validated defaults applied.

    Save paths use this so values a newer version wrote, including keys and
    nested fields this version does not know or cannot validate, survive a
    round trip through this version instead of being rebuilt from defaults.
    """
    try:
        loaded = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def preserve_unmodified_values(updates: dict, validated: dict, raw: dict) -> dict:
    """Drop updates that only restate the validated in-memory value.

    A form loaded from a newer config shows defaults for values this version
    rejects, such as a future enum or an out-of-range number. Saving the
    form would then overwrite those future values with the defaults even
    though the user never touched the field. Dropping an update whose value
    equals the validated loaded value, while the file holds a different raw
    value, keeps the raw value when update_config_values merges the file.
    A deliberate change to any other value still wins.
    """
    kept = {}
    for key, value in updates.items():
        if (
            key in raw
            and key in validated
            and value == validated[key]
            and raw[key] != validated[key]
        ):
            continue
        kept[key] = value
    return kept


def save_config(config: dict) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".config.json.", suffix=".tmp", dir=config_dir
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(config_file)
    finally:
        temporary.unlink(missing_ok=True)


def update_config_values(updates: dict) -> None:
    """Merge settings into config.json without clobbering an unreadable file."""
    if config_file.exists():
        try:
            loaded = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SystemExit(
                f"ascii-saverctl: config.json is unreadable ({exc}); refusing to overwrite it"
            ) from exc
        if not isinstance(loaded, dict):
            raise SystemExit(
                "ascii-saverctl: config.json is not a JSON object; refusing to overwrite it"
            )
    else:
        loaded = {}
    config = new_config()
    config.update(loaded)
    config.update(updates)
    save_config(config)


def update_config(key: str, value) -> None:
    update_config_values({key: value})


def current_pid() -> int | None:
    path = pid_file()
    return None if path is None else pid_from_file(path, process_matches_installed_saver)


def is_windowed_preview(pid: int | None = None) -> bool:
    """Only the validated running saver can be treated as a preview.

    Proc cmdline is used to distinguish --windowed from fullscreen without
    relying on window titles or a second control PID file.
    """
    if pid is None:
        pid = current_pid()
    if not pid or not process_matches_installed_saver(pid):
        return False
    if sys.platform == "win32":
        try:
            return pid_file().with_suffix(".preview").read_text(encoding="ascii").strip() == str(pid)
        except OSError:
            return False
    try:
        return b"--windowed" in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")
    except OSError:
        return False


def current_watcher_pid() -> int | None:
    path = watcher_pid_file()
    return None if path is None else pid_from_file(path, process_matches_installed_watcher)


def watcher_processes() -> list[tuple[int, str]]:
    """Live native watcher processes owned by this user, regardless of origin."""
    processes: list[tuple[int, str]] = []
    if sys.platform == "win32":
        # No /proc on Windows; the watcher is single-instance by PID file.
        return processes
    try:
        entries = os.listdir("/proc")
    except OSError:
        return processes
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        executable = Path(f"/proc/{pid}/exe")
        try:
            if executable.stat().st_uid != os.getuid():
                continue
            path = os.readlink(executable).removesuffix(" (deleted)")
        except OSError:
            continue
        if Path(path).name.startswith("ascii-saver-watcher"):
            processes.append((pid, path))
    return processes


def _matches_installed_watcher(executable: str) -> bool:
    try:
        return os.path.samefile(executable, watcher_binary)
    except OSError:
        return os.path.realpath(executable) == os.path.realpath(watcher_binary)


def watcher_conflicts(*, include_latent: bool = True) -> list[str]:
    """Describe another installation's watcher processes or login integration."""
    conflicts = []
    for pid, executable in watcher_processes():
        if not _matches_installed_watcher(executable):
            conflicts.append(f"{executable} (PID {pid})")
    if not include_latent:
        return conflicts
    if package_dir:
        if service_loaded() and (service_enabled() or service_active()):
            conflicts.append(f"source-install systemd user service {service}")
    elif system_autostart_file.is_file() and not (
        user_autostart_file.is_file() and autostart_hidden(user_autostart_file)
    ):
        conflicts.append(f"distro package autostart {system_autostart_file}")
    return conflicts


def resolve_watcher_conflicts() -> tuple[bool, str]:
    """Make this installation's idle watcher authoritative.

    A source install and a distro package share one per-user watcher lock.
    Stop a foreign watcher, hide its login integration when it is not ours,
    then start and verify this installation's watcher.
    """
    stopped = []
    for pid, executable in watcher_processes():
        if _matches_installed_watcher(executable):
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and Path(f"/proc/{pid}").exists():
            time.sleep(0.05)
        stopped.append(f"{Path(executable).name} (PID {pid})")

    notes = []
    if package_dir:
        if service_loaded():
            subprocess.run(
                ["systemctl", "--user", "disable", "--now", service],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            notes.append("disabled the source-install user service")
    elif service_loaded() and system_autostart_file.is_file():
        # Keep the distro package's login entry from starting a second watcher.
        _write_autostart(user_autostart_file, hidden=True)
        notes.append("disabled the packaged login autostart")

    path = watcher_pid_file()
    if path is not None and path.exists() and current_watcher_pid() is None:
        path.unlink(missing_ok=True)

    ok, message = set_watcher_enabled(True)
    if not ok:
        return False, message
    verified = (wait_for_active_service() if not package_dir and service_loaded()
                else wait_for_current_watcher())
    if not verified:
        detail = watcher_service_error()
        return False, "The idle watcher did not stay active" + (
            f": {detail}" if detail else ".")
    if stopped:
        notes.insert(0, "stopped " + ", ".join(stopped))
    notes.append("this installation's idle watcher is active")
    return True, "; ".join(notes)


def playback_argv() -> list[str]:
    if sys.platform == "win32" and not os.environ.get("ASCII_SAVER_LAUNCHER"):
        return [str(python_binary), str(Path(__file__).resolve().with_name("app.py"))]
    return [str(launcher), "play"]


def command_start(windowed: bool = False) -> bool:
    active_pid = current_pid()
    if active_pid:
        preview_active = is_windowed_preview(active_pid)
        if preview_active != windowed:
            existing = "preview" if preview_active else "fullscreen screensaver"
            requested = "preview" if windowed else "fullscreen screensaver"
            print(
                f"Cannot start {requested}: the {existing} is already running. "
                "Stop it first; the active session was left untouched."
            )
            return False
        print("ASCII Saver preview is already open" if windowed
              else "ASCII Saver fullscreen screensaver is already running")
        return True
    # The public launcher opens the dashboard by default as of V105.
    # Explicit play keeps watcher/status PID semantics unchanged.
    args = playback_argv()
    if windowed:
        args.append("--windowed")
    # Keep diagnostics from the entire renderer lifetime, not just the first
    # three seconds. A failure after an effect starts otherwise vanishes with
    # the temporary file while the user only sees the window disappear.
    log_dir = Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "ascii-saver"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        # The previous session is kept for post-mortem debugging.
        log_path = log_dir / "renderer.log"
        previous = log_dir / "renderer.previous.log"
        if log_path.exists():
            log_path.replace(previous)
        fd = os.open(log_path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    except OSError as error:
        print(f"Could not open renderer diagnostic log: {error}")
        return False
    with os.fdopen(fd, "w+b") as diagnostics:
        try:
            process = subprocess.Popen(
                _spawn_argv(args),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=diagnostics,
            )
        except OSError as error:
            print(f"Could not start ASCII Saver: {error}")
            return False

        deadline = time.monotonic() + LAUNCH_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if current_pid():
                print("Started ASCII Saver preview" if windowed else "Started ASCII Saver")
                return True
            returncode = process.poll()
            if returncode is not None:
                diagnostics.seek(0)
                detail = diagnostics.read().decode("utf-8", errors="replace").strip()
                message = f"ASCII Saver exited during startup (status {returncode})"
                print(f"{message}: {detail}" if detail else message)
                return False
            time.sleep(0.05)

    try:
        process.terminate()
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
    except OSError:
        pass
    print(
        "ASCII Saver did not finish initializing within "
        f"{LAUNCH_TIMEOUT_SECONDS:g} seconds and was stopped"
    )
    return False


def wait_for_renderer_exit(pid: int, timeout: float = STOP_TIMEOUT_SECONDS) -> bool:
    """Verify the identified renderer exited; never signal an unrelated process.

    The watcher may own the renderer, so there is no Popen object to wait on.
    Verify its original PID against our installed app path rather than merely
    waiting for a potentially stale PID file to disappear. Never force-kill.
    """
    deadline = time.monotonic() + timeout
    while process_matches_installed_saver(pid):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(STOP_POLL_SECONDS, remaining))
    return True


def command_stop() -> bool:
    pid = current_pid()
    if not pid:
        print("ASCII Saver is not running")
        return True
    try:
        signaled = send_signal_if_matches(pid, signal.SIGTERM, process_matches_installed_saver)
    except PermissionError:
        print("Could not stop ASCII Saver: permission denied")
        return False
    if not signaled:
        print("ASCII Saver is no longer running")
        return True
    if not wait_for_renderer_exit(pid):
        print("ASCII Saver is still shutting down. No force-kill was sent; "
              "check `ascii-saverctl status` or the renderer log.")
        return False
    print("Stopped ASCII Saver")
    return True


def command_edit() -> bool:
    from artwork_selection import default_artwork_path
    logo = default_artwork_path(load_config(), config_dir, config_dir / "logo.txt")
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if editor:
        argv = editor_argv(editor)
        if argv:
            subprocess.run([*argv, str(logo)], check=False)
            return True
    return open_path(logo)


def open_path(path: Path) -> bool:
    try:
        subprocess.Popen(
            ["xdg-open", str(path)],
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        print(f"Could not open {path}: {error}")
        return False
    return True


def integration_status() -> str:
    if current_watcher_pid() is not None:
        return "XDG session autostart (active)"
    if service_active():
        return "systemd user service (active)"
    if service_enabled():
        return "systemd user service (enabled, inactive)"
    if autostart_configured():
        return "XDG session autostart (starts next login)"
    return "unavailable"


def command_watcher(action: str) -> int:
    if action == "status":
        active, detail = watcher_state()
        configured = service_enabled() or autostart_configured()
        print(f"idle watcher: {watcher_state_text(detail)}")
        print(f"active now: {'yes' if active else 'no'}")
        print(f"start at login: {'yes' if configured else 'no'}")
        return 0
    ok, message = set_watcher_enabled(action == "on")
    print(message)
    if ok:
        _active, detail = watcher_state()
        print(f"idle watcher: {watcher_state_text(detail)}")
    return 0 if ok else 1


def command_status() -> None:
    config = load_config()
    integration = integration_status()
    pid = current_pid()
    state = ("preview" if is_windowed_preview(pid) else "fullscreen") if pid else "stopped"
    print(f"running: {'yes' if pid else 'no'}")
    print(f"playback mode: {state}")
    print(f"automatic: {'enabled' if config.get('enabled', True) else 'disabled'}")
    print(f"idle delay: {config.get('idle_delay', 120)} seconds")
    print(f"Idle integration: {integration or 'unavailable'}")
    from artwork_selection import default_artwork_path
    print(f"logo: {default_artwork_path(load_config(), config_dir, config_dir / 'logo.txt')}")


def command_settings() -> bool:
    try:
        subprocess.Popen(
            ([str(python_binary), str(settings_launcher)] if settings_launcher.suffix == ".py"
             else _spawn_argv([str(settings_launcher)])),
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        print(f"Could not open ASCII Saver settings: {error}")
        return False
    return True


def collect_diagnostics() -> list[tuple[str, bool, str]]:
    checks: list[tuple[str, bool, str]] = []

    required_files = (
        data_dir / "app.py",
        data_dir / "settings.py",
        data_dir / "helpers.py",
        watcher_binary,
    )
    missing = [path.name for path in required_files if not path.is_file()]
    checks.append(
        (
            "application files",
            not missing,
            "installed" if not missing else f"missing: {', '.join(missing)}",
        )
    )

    if package_dir:
        stale = [
            path for path in (
                data_home / "ascii-saver",
                home / ".local" / "bin" / "ascii-saver",
                home / ".local" / "bin" / "ascii-saver-settings",
                home / ".local" / "share" / "applications"
                / "com.github.justadreamerfl.asciisaver.desktop",
            ) if path.exists()
        ]
        checks.append(
            (
                "development install",
                not stale,
                "clean"
                if not stale
                else "stale user-local files shadow the package: "
                + ", ".join(str(path) for path in stale),
            )
        )

    python = python_binary if python_binary.is_file() else Path(shutil.which("python3") or "python3")
    namespace_check = """
import gi
for namespace, version in (("Gtk", "4.0"), ("Vte", "3.91")):
    gi.require_version(namespace, version)
from gi.repository import Gtk, Vte
"""
    if python.is_file() and os.access(python, os.X_OK):
        completed = subprocess.run(
            [str(python), "-c", namespace_check],
            text=True,
            capture_output=True,
            check=False,
        )
        detail = completed.stderr.strip().splitlines()
        checks.append(
            (
                "GTK 4 and VTE",
                completed.returncode == 0,
                "available"
                if completed.returncode == 0
                else (detail[-1] if detail else "unavailable"),
            )
        )
    else:
        checks.append(("GTK 4 and VTE", False, "application Python environment is missing"))

    tte = ttfx_binary
    if tte.is_file() and os.access(tte, os.X_OK):
        completed = subprocess.run(
            [str(tte), "--version"], text=True, capture_output=True, check=False
        )
        version = (completed.stdout or completed.stderr).strip().splitlines()
        checks.append(
            (
                "Rust ttfx",
                completed.returncode == 0,
                version[-1] if version else "installed",
            )
        )
    else:
        checks.append(("Rust ttfx", False, "ttfx binary is missing"))

    try:
        raw_config = json.loads(config_file.read_text(encoding="utf-8"))
        config_ok = isinstance(raw_config, dict)
        config_detail = "valid JSON object" if config_ok else "top-level value is not an object"
    except (OSError, ValueError) as error:
        config_ok = False
        config_detail = str(error)
    checks.append(("configuration", config_ok, config_detail))

    lock = select_screen_lock_backend()
    gdbus = shutil.which("gdbus")
    if gdbus is None:
        checks.append((f"{lock.name} D-Bus", False, "gdbus command is unavailable"))
    else:
        try:
            completed = subprocess.run(
                [
                    gdbus,
                    "call",
                    "--session",
                    "--dest",
                    lock.destination,
                    "--object-path",
                    lock.path,
                    "--method",
                    f"{lock.interface}.GetActive",
                ],
                text=True,
                capture_output=True,
                check=False,
                timeout=3,
            )
            detail = (completed.stdout or completed.stderr).strip().splitlines()
            checks.append(
                (
                    f"{lock.name} D-Bus",
                    completed.returncode == 0,
                    detail[-1] if detail else "no response",
                )
            )
        except subprocess.TimeoutExpired:
            checks.append((f"{lock.name} D-Bus", False, "query timed out"))
        except OSError as error:
            checks.append((f"{lock.name} D-Bus", False, str(error)))

    watcher = current_watcher_pid()
    integration = integration_status()
    conflicts = watcher_conflicts(include_latent=False)
    integration_ok = watcher is not None or integration == "systemd user service (active)"
    detail = "conflict: " + ", ".join(conflicts) if conflicts else integration
    checks.append(("idle watcher", integration_ok and not conflicts, detail))
    return checks


def command_doctor() -> bool:
    checks = collect_diagnostics()
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    passed = all(ok for _name, ok, _detail in checks)
    print("All checks passed." if passed else "One or more checks failed.")
    return passed


def command_uninstall() -> None:
    if package_dir:
        raise SystemExit(
            "ascii-saverctl: this is a system package installation; "
            "remove it with your distribution package manager"
        )
    installed_uninstaller = data_dir / "uninstall.sh"
    if not installed_uninstaller.is_file() or not os.access(installed_uninstaller, os.X_OK):
        raise SystemExit(
            "ascii-saverctl: the hardened uninstaller is missing; "
            "reinstall ASCII Saver or run uninstall.sh from a trusted source checkout"
        )
    completed = subprocess.run(
        [str(installed_uninstaller), "--non-interactive"],
        check=False,
    )
    if completed.returncode:
        raise SystemExit(
            f"ascii-saverctl: uninstaller exited with status {completed.returncode}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Control ASCII Saver")
    parser.add_argument("--version", action="version", version=f"ASCII Saver {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start")
    sub.add_parser("preview")
    sub.add_parser("stop")
    sub.add_parser("edit")
    sub.add_parser("prefs")
    sub.add_parser("config")
    sub.add_parser("enable")
    sub.add_parser("disable")
    delay_parser = sub.add_parser("delay")
    delay_parser.add_argument("seconds", type=int)
    sub.add_parser("status")
    sub.add_parser("doctor")
    sub.add_parser("components")
    dock = sub.add_parser("dock", help="Check or explicitly configure GNOME Dash to Dock fullscreen behavior")
    dock.add_argument("action", choices=("status", "apply", "restore"), nargs="?", default="status")
    watcher = sub.add_parser("watcher", help="Inspect or start/stop the idle watcher")
    watcher.add_argument("action", choices=("status", "on", "off"), nargs="?", default="status")
    sub.add_parser("uninstall")
    args = parser.parse_args()

    if args.command == "start":
        return 0 if command_start() else 1
    elif args.command == "preview":
        return 0 if command_start(windowed=True) else 1
    elif args.command == "stop":
        return 0 if command_stop() else 1
    elif args.command == "edit":
        return 0 if command_edit() else 1
    elif args.command == "prefs":
        return 0 if command_settings() else 1
    elif args.command == "config":
        return 0 if open_path(config_file) else 1
    elif args.command in ("enable", "disable"):
        update_config("enabled", args.command == "enable")
        print(f"Automatic screensaver {args.command}d")
    elif args.command == "delay":
        if not 10 <= args.seconds <= 86400:
            parser.error("delay must be between 10 and 86400 seconds")
        update_config("idle_delay", args.seconds)
        print(f"Idle delay set to {args.seconds} seconds")
    elif args.command == "status":
        command_status()
    elif args.command == "watcher":
        return command_watcher(args.action)
    elif args.command == "doctor":
        return 0 if command_doctor() else 1
    elif args.command == "components":
        print(troubleshooting_report(collect_versions()))
    elif args.command == "dock":
        if args.action == "status":
            print(dock_report())
        else:
            settings = discover_dock()
            if settings is None:
                print("Dash to Dock schema unavailable. No settings changed.")
                return 1
            try:
                if args.action == "apply":
                    print(dock_apply(settings))
                else:
                    print(dock_restore(settings))
            except (OSError, RuntimeError, ValueError) as error:
                print(f"Could not manage dock preferences: {error}")
                return 1
    elif args.command == "uninstall":
        command_uninstall()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
