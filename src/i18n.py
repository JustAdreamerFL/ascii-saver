"""Gettext setup shared by every user-facing module.

English stays the source language: the msgid is the English text and a
missing catalog simply returns it unchanged. The language is resolved once
from the explicit setting, then the usual locale environment variables, so
``ASCII_SAVER_LANG=sk`` can force one language for a test without touching
the desktop locale.

This module deliberately imports only the standard library. Every other
module, including ``ctl`` and the renderer helpers, may import ``_`` from it
without creating an import cycle.
"""
from __future__ import annotations

import gettext
import os
from pathlib import Path

DOMAIN = "ascii-saver"
# Language names offered by the Preferences selector. "system" follows the
# desktop locale instead of forcing one.
LANGUAGE_CHOICES = ("system", "en", "sk")

_translation: gettext.NullTranslations | None = None
_language: str | None = None


def current_language() -> str | None:
    """Language code bound by the last load_language() call."""
    return _language


def locale_dir() -> Path:
    """Directory holding ``<lang>/LC_MESSAGES/<domain>.mo``."""
    override = os.environ.get("ASCII_SAVER_LOCALE_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "locale"


def resolve_language(configured: str | None = None) -> str:
    """Pick one language code without changing the process locale.

    Precedence: ASCII_SAVER_LANG (tests, troubleshooting), the saved
    setting, then LANGUAGE/LC_ALL/LANG from the desktop session.
    """
    forced = os.environ.get("ASCII_SAVER_LANG")
    if forced:
        return forced
    if configured and configured != "system":
        return configured
    for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable)
        if value:
            return value.split(":")[0].split(".")[0] or "en"
    return "en"


def load_language(configured: str | None = None):
    """Bind the translation used by ``_`` and return it."""
    global _translation, _language
    language = resolve_language(configured)
    _language = language
    try:
        _translation = gettext.translation(
            DOMAIN, localedir=str(locale_dir()), languages=[language], fallback=True)
    except OSError:
        # An unreadable catalog must never stop the application.
        _translation = gettext.NullTranslations()
    return _translation


def _(message: str) -> str:
    """Translate one English UI string, initializing lazily when needed."""
    translation = _translation
    if translation is None:
        translation = load_language()
    return translation.gettext(message)


def N_(message: str) -> str:
    """Mark a string for extraction when it is translated later with _().

    Module-level constants such as the page titles must stay English until the
    window is built, because the language is only known at startup.
    """
    return message


_LANGUAGE_LABELS = {"system": N_("System language"), "en": N_("English"), "sk": N_("Slovenčina")}


def language_labels() -> list[str]:
    """Translated selector labels, in LANGUAGE_CHOICES order."""
    return [_(_LANGUAGE_LABELS[code]) for code in LANGUAGE_CHOICES]
