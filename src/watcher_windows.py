#!/usr/bin/env python3
"""Idle watcher for Windows.

The GNOME and KDE watchers are native C/C++ services on Linux. Windows has
neither Mutter's IdleMonitor nor KIdleTime, so this process polls the system
idle clock (GetLastInputInfo) once a second and starts the renderer after the
configured delay, mirroring the native watchers' policy:

* stop the renderer when the session locks or the watcher is disabled,
* do not start over fullscreen or inhibited apps,
* never run two renderers (the renderer PID file is authoritative),
* single instance through a PID file.

It is started at login from the HKCU Run key and runs under pythonw.exe, so
it has no console window.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402
from platform_support import (  # noqa: E402
    IS_WINDOWS,
    busy_fullscreen,
    display_required,
    idle_seconds,
    session_locked,
)

CONFIG_DIR = Path(
    os.environ.get(
        "ASCII_SAVER_CONFIG_DIR",
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ascii-saver",
    )
)
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ascii-saver"
POLL_SECONDS = 1.0


def log(message: str) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with (CACHE_DIR / "watcher.log").open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


class WindowsWatcher:
    def __init__(self, app_dir: Path | None = None) -> None:
        self.app_dir = app_dir or HERE
        self.renderer: subprocess.Popen | None = None
        self.pid_file: Path | None = None
        self.running = True

    # -- single instance ------------------------------------------------
    def claim_pid_file(self) -> bool:
        try:
            self.pid_file = helpers.write_pid_file(
                helpers.pid_file_path(), os.getpid()
            )
        except (OSError, RuntimeError) as error:
            log(f"not starting: {error}")
            return False
        return True

    def release_pid_file(self) -> None:
        if self.pid_file is None:
            return
        try:
            if self.pid_file.read_text(encoding="ascii").strip() == str(os.getpid()):
                self.pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        self.pid_file = None

    # -- renderer lifecycle ---------------------------------------------
    def _renderer_running(self) -> bool:
        return helpers.current_saver_pid() is not None

    def start_renderer(self) -> None:
        if self.renderer is not None or self._renderer_running():
            return
        script = self.app_dir / "app.py"
        if not script.is_file():
            log(f"renderer script missing: {script}")
            return
        try:
            self.renderer = subprocess.Popen(
                [sys.executable, str(script)],
                cwd=str(Path.home()),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            log(f"renderer started pid {self.renderer.pid}")
        except OSError as error:
            log(f"renderer failed to start: {error}")
            self.renderer = None

    def stop_renderer(self, reason: str) -> None:
        process = self.renderer
        self.renderer = None
        pid = process.pid if process is not None else helpers.current_saver_pid()
        if pid is None:
            return
        from platform_support import terminate_process
        terminate_process(pid)
        log(f"renderer {pid} stopped: {reason}")
        if process is not None:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()

    def _poll_renderer(self) -> None:
        if self.renderer is not None and self.renderer.poll() is not None:
            self.renderer = None

    # -- policy ----------------------------------------------------------
    def read_config(self) -> dict:
        return helpers.load_config(CONFIG_DIR / "config.json")

    def should_run(self, config: dict) -> tuple[bool, str]:
        """Decide whether the saver may be shown right now.

        Inhibition and fullscreen only gate *starting*: once our own renderer
        is on screen it holds ES_DISPLAY_REQUIRED itself, so re-checking them
        would make the watcher fight its own child.
        """
        if not config.get("enabled", True):
            return False, "disabled"
        if session_locked():
            return False, "session locked"
        delay = int(config.get("idle_delay", 120))
        if idle_seconds() < delay:
            return False, "user active"
        if self.renderer is not None or self._renderer_running():
            return True, "idle"
        if config.get("respect_inhibitors", True) and display_required():
            return False, "inhibited by another application"
        if config.get("ignore_fullscreen", True) and busy_fullscreen():
            return False, "fullscreen application"
        return True, "idle"

    def run(self) -> int:
        if not IS_WINDOWS:
            print("watcher_windows: this watcher is for Windows", file=sys.stderr)
            return 1
        if not self.claim_pid_file():
            return 1
        log("watcher started")
        try:
            while self.running:
                self._poll_renderer()
                config = self.read_config()
                allowed, reason = self.should_run(config)
                if allowed:
                    if self.renderer is None and not self._renderer_running():
                        self.start_renderer()
                elif reason in ("disabled", "session locked", "user active"):
                    if self.renderer is not None or self._renderer_running():
                        self.stop_renderer(reason)
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop_renderer("watcher exiting")
            self.release_pid_file()
            log("watcher stopped")
        return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv:
        print(f"ASCII Saver Windows watcher {helpers.read_version()}")
        return 0
    return WindowsWatcher().run()


if __name__ == "__main__":
    raise SystemExit(main())
