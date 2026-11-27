"""Build-channel identity for release, source and development installs."""
from __future__ import annotations

import os
from pathlib import Path

DEVELOPMENT_MARKER = ".development-build"


def packaged_build() -> bool:
    """True when launched by a system-package launcher."""
    return bool(os.environ.get("ASCII_SAVER_PACKAGE_DIR"))


def development_marker() -> Path:
    return Path(__file__).resolve().with_name(DEVELOPMENT_MARKER)


def development_build() -> bool:
    """True only when install-dev.sh marked this installation as development."""
    if packaged_build():
        return False
    if os.environ.get("ASCII_SAVER_DEV_BUILD") == "1":
        return True
    return development_marker().is_file()


def channel_label() -> str:
    if packaged_build():
        return "Release package"
    if development_build():
        return "Development build"
    return "Source install"
