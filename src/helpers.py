#!/usr/bin/env python3
"""Pure helpers shared by the renderer, controller, and unit tests."""

from __future__ import annotations

import json
from copy import deepcopy
import os
import signal
import shlex
import shutil
import sys
from collections.abc import Callable, Mapping
from pathlib import Path


DEFAULT_CONFIG = {
    "enabled": True,
    "language": "system",
    "respect_inhibitors": True,
    "ignore_fullscreen": True,
    "inhibit_lock": False,
    "idle_delay": 120,
    "font": "Monospace 18",
    "background": "#000000",
    "frame_rate": 60,
    "exclude_effects": ["bouncyballs", "overflow"],
    "per_monitor": False,
    "monitor_fps": {},
    "shared_effect": False,
    "per_monitor_visuals": False,
    "monitor_visuals": {},
    "palette": ["#F2F2F2", "#94D2BD", "#EE9B00"],
    "cycle_palette": True,
    "palette_mode": "cycle",
    "override_effect_colors": True,
    "palette_ping_pong": False,
    "palette_steps": 1,
    "speed": 1.0,
    "duration_factor": 1.0,
    "time_scale": 1.0,
    "simulation_hold": 1,
    "monitor_artwork": {},
    "effect_hold_seconds": 3.0,
    "auto_fit_artwork": True,
    "playlist_mode": False,
    "effect_preview_mode": "window",
    "playlists": [],
}
# Same waitpid-aware budget as gnome-ascii-saver: five failures, uncapped delays.
TTE_SUCCESS_RESTART_MS = 80
TTE_MAX_FAILURES = 5
FALLBACK_VERSION = "0.1.0"
MAX_FRAME_RATE = 240


def _warn(message: str) -> None:
    print(f"ascii-saver: {message}", file=sys.stderr)


def new_config() -> dict:
    return deepcopy(DEFAULT_CONFIG)


def read_version(here: Path | None = None) -> str:
    root = Path(__file__).resolve().parent if here is None else here
    try:
        version = (root / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return FALLBACK_VERSION
    return version or FALLBACK_VERSION


def valid_color(value: object) -> bool:
    """Return whether *value* works in both GDK and TTE.

    TTE accepts six-digit RGB values while GDK expects the leading ``#``.
    Restricting the shared setting to their intersection keeps a bad config
    from putting the renderer into its child-process failure loop.
    """
    if not isinstance(value, str):
        return False
    text = value.strip()
    digits = text[1:] if text.startswith("#") else ""
    return len(digits) == 6 and all(char in "0123456789abcdefABCDEF" for char in digits)


def preview_chrome_colors(config: Mapping) -> tuple[str, str]:
    """Return CSS background and readable header text for preview chrome.

    The preview titlebar deliberately matches the configured ttfx background
    instead of a fixed gray, while its foreground follows that color so
    libadwaita title buttons remain visible under either GTK theme.
    """
    raw = config.get("background", "#000000")
    text = raw.strip() if isinstance(raw, str) else ""
    digits = text[1:] if text.startswith("#") else text
    if len(digits) != 6 or not all(char in "0123456789abcdefABCDEF" for char in digits):
        digits = "000000"
    background = "#" + digits.upper()

    def linear(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(int(digits[index:index + 2], 16)) for index in (0, 2, 4))
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return background, "#111111" if luminance > 0.179 else "#F2F2F2"


def _apply_config(config: dict, loaded: dict, origin: Path) -> dict:
    for key in ("respect_inhibitors", "ignore_fullscreen", "inhibit_lock"):
        if key in loaded and isinstance(loaded[key], bool):
            config[key] = loaded[key]

    if "language" in loaded:
        from i18n import LANGUAGE_CHOICES
        language = loaded["language"]
        if language in LANGUAGE_CHOICES:
            config["language"] = language
        else:
            _warn(f"{origin}: ignoring invalid language {language!r}")

    if "enabled" in loaded:
        enabled = loaded["enabled"]
        if isinstance(enabled, bool):
            config["enabled"] = enabled
        else:
            _warn(f"{origin}: ignoring invalid enabled {enabled!r}")

    if "idle_delay" in loaded:
        delay = loaded["idle_delay"]
        if isinstance(delay, bool) or not isinstance(delay, int) or not 10 <= delay <= 86400:
            _warn(f"{origin}: ignoring invalid idle_delay {delay!r}; using {config['idle_delay']}")
        else:
            config["idle_delay"] = delay

    font = loaded.get("font", config["font"])
    if isinstance(font, str) and font.strip():
        config["font"] = font
    elif "font" in loaded:
        _warn(f"{origin}: ignoring invalid font {font!r}")

    background = loaded.get("background", config["background"])
    if valid_color(background):
        config["background"] = str(background).strip()
    elif "background" in loaded:
        _warn(f"{origin}: ignoring invalid background color {background!r}")

    if "frame_rate" in loaded:
        frame_rate = loaded["frame_rate"]
        if (
            isinstance(frame_rate, bool)
            or not isinstance(frame_rate, int)
            or not 1 <= frame_rate <= MAX_FRAME_RATE
        ):
            _warn(
                f"{origin}: ignoring invalid frame_rate {frame_rate!r}; "
                f"expected 1-{MAX_FRAME_RATE}, using {config['frame_rate']}"
            )
        else:
            config["frame_rate"] = frame_rate

    if "exclude_effects" in loaded:
        excluded = loaded["exclude_effects"]
        if not isinstance(excluded, list):
            _warn(f"{origin}: exclude_effects must be a list of names; using defaults")
        else:
            cleaned: list[str] = []
            for item in excluded:
                if not isinstance(item, str) or not item:
                    _warn(f"{origin}: ignoring invalid exclude_effects entry {item!r}")
                    continue
                if item.startswith("-"):
                    _warn(
                        f"{origin}: ignoring exclude_effects entry {item!r} because it starts with '-'"
                    )
                    continue
                cleaned.append(item)
            config["exclude_effects"] = cleaned
    if isinstance(loaded.get("per_monitor"), bool):
        config["per_monitor"] = loaded["per_monitor"]
    if isinstance(loaded.get("shared_effect"), bool):
        config["shared_effect"] = loaded["shared_effect"]
    if isinstance(loaded.get("monitor_fps"), dict):
        config["monitor_fps"] = {
            str(k): v for k, v in loaded["monitor_fps"].items()
            if isinstance(k, str) and type(v) is int and 1 <= v <= MAX_FRAME_RATE
        }
    if isinstance(loaded.get("auto_fit_artwork"), bool):
        config["auto_fit_artwork"] = loaded["auto_fit_artwork"]
    if isinstance(loaded.get("per_monitor_visuals"), bool):
        config["per_monitor_visuals"] = loaded["per_monitor_visuals"]
    if isinstance(loaded.get("override_effect_colors"), bool):
        config["override_effect_colors"] = loaded["override_effect_colors"]
    if isinstance(loaded.get("palette_ping_pong"), bool):
        config["palette_ping_pong"] = loaded["palette_ping_pong"]
    # V105 and earlier saved cycle_palette=False as a default even when the
    # user had configured three colors. Migrate this ambiguous legacy default
    # to automatic cycling, but retain any explicit V106 static selection.
    mode = loaded.get("palette_mode")
    if mode in ("cycle", "static"):
        config["palette_mode"] = mode
        config["cycle_palette"] = mode == "cycle"
    elif loaded.get("cycle_palette") is True:
        config["cycle_palette"] = True
    # Old False and missing keys take the new default (cycle).
    if type(loaded.get("palette_steps")) is int and 1 <= loaded["palette_steps"] <= 120:
        config["palette_steps"] = loaded["palette_steps"]
    if type(loaded.get("speed")) in (float, int) and 0.1 <= loaded["speed"] <= 2:
        config["speed"] = float(loaded["speed"])
    time_scale = loaded.get("time_scale", 1.0)
    if type(time_scale) in (float, int) and 0.1 <= time_scale <= 2.0:
        config["time_scale"] = float(time_scale)
    elif "time_scale" in loaded:
        _warn(f"{origin}: invalid time_scale; using default")

    simulation_hold = loaded.get("simulation_hold", 1)
    if type(simulation_hold) is int and 1 <= simulation_hold <= 10:
        config["simulation_hold"] = simulation_hold
    else:
        _warn(f"{origin}: invalid simulation_hold; using default")

    duration_factor = loaded.get("duration_factor")
    if type(duration_factor) in (float, int) and 0.5 <= duration_factor <= 10.0:
        config["duration_factor"] = float(duration_factor)
    elif "duration_factor" in loaded:
        _warn(f"{origin}: invalid duration_factor; using default")
    def palette_ok(value):
        return isinstance(value, list) and 1 <= len(value) <= 8 and all(valid_color(c) for c in value)
    if palette_ok(loaded.get("palette")):
        config["palette"] = loaded["palette"]
    if isinstance(loaded.get("monitor_visuals"), dict):
        visuals = {}
        for name, values in loaded["monitor_visuals"].items():
            if not isinstance(name, str) or not isinstance(values, dict):
                continue
            if palette_ok(values.get("palette")):
                visuals[name] = {"palette": values["palette"]}
            if valid_color(values.get("background")):
                visuals.setdefault(name, {})["background"] = values["background"].strip().upper()
        config["monitor_visuals"] = visuals
    from artwork_library import valid_artwork_reference
    if valid_artwork_reference(loaded.get("default_artwork")):
        config["default_artwork"] = loaded["default_artwork"]
    if isinstance(loaded.get("monitor_artwork"), dict):
        config["monitor_artwork"] = {k: v for k, v in loaded["monitor_artwork"].items()
              if isinstance(k, str) and valid_artwork_reference(v)}
    hold = loaded.get("effect_hold_seconds")
    if type(hold) in (int, float) and 0 <= hold <= 120:
        config["effect_hold_seconds"] = float(hold)
    if loaded.get("effect_preview_mode") in ("window", "inline"):
        config["effect_preview_mode"] = loaded["effect_preview_mode"]
    elif "effect_preview_mode" in loaded:
        _warn(f"{origin}: invalid effect_preview_mode; using default")
    if isinstance(loaded.get("playlist_mode"), bool):
        config["playlist_mode"] = loaded["playlist_mode"]
    if isinstance(loaded.get("playlists"), list):
        try:
            from playlist_engine import sanitize
            config["playlists"] = sanitize(loaded["playlists"])
        except (ValueError, ImportError) as error:
            _warn(f"invalid playlists: {error}")
    return config


def load_config(path: Path) -> dict:
    config = new_config()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return config
    except OSError as error:
        _warn(f"could not read {path}: {error}")
        return config
    except ValueError as error:
        _warn(f"invalid JSON in {path}: {error}")
        return config
    if not isinstance(loaded, dict):
        _warn(f"{path} must contain a JSON object")
        return config
    return _apply_config(config, loaded, path)


def tte_exit_ok(status: int) -> bool:
    """True when a TTE child finished an effect successfully.

    VTE reports a waitpid-style status. A decoded exit code of 0 is also
    treated as success. A raw `status == 0` check is not enough: exit code 1
    is encoded as `1 << 8`.

    On Windows the child status is already the plain process exit code, and
    the os.W* helpers do not exist.
    """
    if sys.platform == "win32":
        return status == 0
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status) == 0
    if os.WIFSIGNALED(status):
        return False
    return status == 0


def tte_failure_delay_ms(consecutive_failures: int) -> int | None:
    """Exponential backoff after a failed TTE child, or None to give up."""
    if consecutive_failures < 1:
        raise ValueError("consecutive_failures must be >= 1")
    if consecutive_failures >= TTE_MAX_FAILURES:
        return None
    return TTE_SUCCESS_RESTART_MS * (2 ** (consecutive_failures - 1))


def tte_restart_after(status: int, failures: int) -> tuple[int, int] | None:
    """Return (delay_ms, updated_failures) or None to stop the saver."""
    if tte_exit_ok(status):
        return TTE_SUCCESS_RESTART_MS, 0
    failures += 1
    delay = tte_failure_delay_ms(failures)
    if delay is None:
        return None
    return delay, failures


def runtime_dir(env: Mapping[str, str] | None = None) -> Path | None:
    """Return $XDG_RUNTIME_DIR, or None. Never fall back to /tmp.

    Windows has no XDG runtime directory; per-user local app data is the
    equivalent private location, created on demand.
    """
    source = os.environ if env is None else env
    value = source.get("XDG_RUNTIME_DIR")
    if value:
        return Path(value).expanduser()
    if sys.platform == "win32":
        base = source.get("LOCALAPPDATA") or source.get("TEMP") or str(Path.home())
        path = Path(base) / "ascii-saver"
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return path
    return None


def pid_file_path(
    env: Mapping[str, str] | None = None,
    *,
    uid: int | None = None,
) -> Path:
    directory = runtime_dir(env)
    if directory is None:
        raise RuntimeError("XDG_RUNTIME_DIR is unset; refusing to use a world-writable PID path")
    resolved_uid = (getattr(os, "getuid", lambda: 0)() if uid is None else uid)
    return directory / f"ascii-saver-{resolved_uid}.pid"


def _process_argv(pid: int) -> tuple[bytes, ...]:
    if pid <= 0 or sys.platform == "win32":
        # /proc does not exist on Windows; identity checks fall back to a
        # live-process check in process_matches_saver.
        return ()
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ()
    return tuple(argument for argument in cmdline.split(b"\0") if argument)


def process_matches_saver(pid: int, expected_script: Path | None = None) -> bool:
    """Match the renderer's exact Python script argument.

    A substring check can confuse the renderer with the controller, watcher,
    or an unrelated command whose argument happens to mention the project.
    Both supported launch paths invoke Python with an absolute ``app.py`` as
    argv[1], so compare that complete argument instead.

    Windows has no /proc, so there the check is that the PID is alive.
    """
    if sys.platform == "win32":
        from platform_support import process_alive
        return process_alive(pid)
    argv = _process_argv(pid)
    script = (
        Path(__file__).resolve().with_name("app.py")
        if expected_script is None
        else expected_script
    )
    if len(argv) < 2:
        return False
    try:
        actual_script = Path(os.fsdecode(argv[1])).resolve(strict=False)
    except UnicodeError:
        return False
    return actual_script == script.resolve(strict=False)


def process_matches_watcher(pid: int, expected_executable: Path | None = None) -> bool:
    """Match the watcher's exact executable, following ``/proc/PID/exe``."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        from platform_support import process_alive
        return process_alive(pid)
    executable = (
        Path(__file__).resolve().with_name("ascii-saver-watcher")
        if expected_executable is None
        else expected_executable
    )
    try:
        actual = Path(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return False
    if actual == executable.resolve(strict=False):
        return True
    # GNOME's lightweight watcher is a Python script, so /proc/PID/exe is
    # python3 rather than the installed script. Match the *complete* argv[1].
    argv = _process_argv(pid)
    if len(argv) < 2 or not actual.name.startswith("python"):
        return False
    return Path(os.fsdecode(argv[1])).resolve(strict=False) == executable.resolve(strict=False)


def pid_from_file(path: Path, matches: Callable[[int], bool]) -> int | None:
    try:
        pid = int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    return pid if matches(pid) else None


def send_signal_if_matches(pid: int, signum: int, matches: Callable[[int], bool]) -> bool:
    """Signal a matching process, using a pidfd where Python supports it.

    Opening the pidfd before the second identity check prevents PID reuse from
    redirecting the eventual signal to an unrelated process. The fallback is
    retained for Python/platform combinations without pidfd support.

    On Windows os.kill with a POSIX signal number is not a signal at all, so
    the matched process is terminated through the Win32 API instead.
    """
    if sys.platform == "win32":
        from platform_support import terminate_process
        return terminate_process(pid) if matches(pid) else False
    pidfd_open = getattr(os, "pidfd_open", None)
    pidfd_send_signal = getattr(signal, "pidfd_send_signal", None)
    if pidfd_open is not None and pidfd_send_signal is not None:
        try:
            descriptor = pidfd_open(pid)
        except ProcessLookupError:
            return False
        try:
            if not matches(pid):
                return False
            try:
                pidfd_send_signal(descriptor, signum)
            except ProcessLookupError:
                return False
            return True
        finally:
            os.close(descriptor)

    if not matches(pid):
        return False
    try:
        os.kill(pid, signum)
    except ProcessLookupError:
        return False
    return True


def pid_file_is_stale(path: Path) -> bool:
    try:
        pid = int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return True
    return not process_matches_saver(pid)


def write_pid_file(path: Path, pid: int) -> Path:
    """Claim a PID file with O_EXCL / 0600, replacing only a stale file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        if not pid_file_is_stale(path):
            raise RuntimeError(f"pid file {path} is already claimed") from None
        path.unlink(missing_ok=True)
        fd = os.open(path, flags, 0o600)
    try:
        os.write(fd, f"{pid}\n".encode("ascii"))
    finally:
        os.close(fd)
    return path


def current_saver_pid(path: Path | None = None) -> int | None:
    try:
        pid_path = path if path is not None else pid_file_path()
    except RuntimeError:
        return None
    return pid_from_file(pid_path, process_matches_saver)


def editor_argv(editor: str) -> list[str]:
    """Turn $EDITOR / $VISUAL into argv without a naive split on every space."""
    editor = editor.strip()
    if not editor:
        return []
    if " " not in editor:
        found = shutil.which(editor)
        return [found if found else editor]
    return shlex.split(editor)
