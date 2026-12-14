"""Update preferences stored next to config.json.

The choices in this file are about ASCII Saver itself, not playback, so they
stay out of config.json and out of the Preferences save/discard cycle. The
model mirrors the nonsteam games updater settings: an automatic-check flag,
the outcome of the last check, and one capped message line for failures.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


SETTINGS_FILE = "updates.json"

UP_TO_DATE = "up_to_date"
AVAILABLE = "available"
FAILED = "failed"
RESULTS = (UP_TO_DATE, AVAILABLE, FAILED)


def settings_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_home / "ascii-saver" / SETTINGS_FILE


KNOWN_FIELDS = ("auto", "checked_at", "last_result", "offered_version", "message")


class UpdateSettings:
    """Last-check record plus the automatic-check choice.

    A missing or unreadable file keeps automatic checks on, matching the
    behaviour before this setting existed, instead of silently turning
    updates off for everyone who never opens Preferences.
    """

    def __init__(
        self,
        auto: bool = True,
        checked_at: int | None = None,
        last_result: str | None = None,
        offered_version: str | None = None,
        message: str | None = None,
        extra: dict | None = None,
    ) -> None:
        self.auto = bool(auto)
        self.checked_at = checked_at
        self.last_result = last_result if last_result in RESULTS else None
        self.offered_version = offered_version or None
        self.message = message or None
        # Fields written by a newer version stay in the file on save instead
        # of being rebuilt from only the fields this version knows.
        self.extra = dict(extra) if isinstance(extra, dict) else {}

    @classmethod
    def parse(cls, text: str | None) -> "UpdateSettings":
        if not text:
            return cls()
        try:
            data = json.loads(text)
        except ValueError:
            return cls()
        if not isinstance(data, dict):
            return cls()
        checked_at = data.get("checked_at")
        if isinstance(checked_at, bool) or not isinstance(checked_at, int):
            checked_at = None
        offered = data.get("offered_version")
        message = data.get("message")
        return cls(
            auto=data.get("auto", True) if isinstance(data.get("auto", True), bool) else True,
            checked_at=checked_at,
            last_result=data.get("last_result"),
            offered_version=offered if isinstance(offered, str) and offered else None,
            message=message if isinstance(message, str) and message else None,
            extra={key: value for key, value in data.items() if key not in KNOWN_FIELDS},
        )

    @classmethod
    def load(cls, path: Path | None = None) -> "UpdateSettings":
        target = settings_path(path)
        try:
            text = target.read_text(encoding="utf-8")
        except OSError:
            return cls()
        return cls.parse(text)

    def to_dict(self) -> dict:
        data = dict(self.extra)
        data.update({
            "auto": self.auto,
            "checked_at": self.checked_at,
            "last_result": self.last_result,
            "offered_version": self.offered_version,
            "message": self.message,
        })
        return data

    def save(self, path: Path | None = None) -> None:
        target = settings_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)

    def set_auto(self, enabled: bool, path: Path | None = None) -> None:
        self.auto = bool(enabled)
        self.save(path)

    def record(
        self,
        result: str,
        version: str | None = None,
        message: str | None = None,
        path: Path | None = None,
    ) -> None:
        self.checked_at = int(time.time())
        self.last_result = result if result in RESULTS else FAILED
        self.offered_version = version or None
        self.message = summarize(message) if message else None
        self.save(path)


def summarize(message: str) -> str:
    """Trim an error to its first line, capped for a one-line subtitle."""
    line = message.splitlines()[0].strip() if message.splitlines() else ""
    if len(line) > 160:
        return line[:160] + "…"
    return line
