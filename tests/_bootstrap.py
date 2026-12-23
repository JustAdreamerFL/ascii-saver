"""Expose the application sources to the offline test suite."""
from pathlib import Path
import builtins
import io
import sys
import tokenize
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

SEARCH_ROOTS = (
    SRC,
    ROOT,
    ROOT / "native" / "kde",
    ROOT / "native" / "gnome",
    ROOT / "data",
    ROOT / "docs" / "releases",
    ROOT / "docs" / "planning",
    ROOT / "docs" / "design",
    ROOT / "docs" / "platform",
    ROOT / "docs",
)


def read_source(name: str) -> str:
    """Read a project file by name across the source and documentation trees."""
    for directory in SEARCH_ROOTS:
        path = directory / name
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise FileNotFoundError(name)


def identity_translation(text: str) -> str:
    """English source text is the msgid, so tests need no catalog."""
    return text


# Isolated method snippets are exec'd without the module imports; expose the
# translation helper the same way builtins are exposed to that scope.
builtins._ = identity_translation
builtins.N_ = identity_translation


def strip_translation_markers(source: str) -> str:
    """Remove _()/N_() wrappers so source contracts read the English source.

    Contract tests assert on the literal text a widget is given. The wrapper is
    a presentation detail: in English it returns the same string. Removing it
    before the comparison keeps those tests meaningful without rewriting every
    expected fragment.
    """
    if "_(" not in source and "N_(" not in source:
        return source
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        return source
    lines = source.splitlines(keepends=True)
    removals = []
    index = 0
    while index < len(tokens) - 1:
        token, following = tokens[index], tokens[index + 1]
        if (token.type == tokenize.NAME and token.string in ("_", "N_")
                and following.type == tokenize.OP and following.string == "("):
            depth = 0
            for offset, closing in enumerate(tokens[index + 1:], start=index + 1):
                if closing.type == tokenize.OP and closing.string == "(":
                    depth += 1
                elif closing.type == tokenize.OP and closing.string == ")":
                    depth -= 1
                    if depth == 0:
                        removals.append((token.start[0], token.start[1], following.end[1]))
                        removals.append((closing.start[0], closing.start[1], closing.end[1]))
                        index = offset
                        break
        index += 1
    for line, start, end in sorted(removals, reverse=True):
        text = lines[line - 1]
        lines[line - 1] = text[:start] + text[end:]
    return "".join(lines)


_assert_in = unittest.TestCase.assertIn
_assert_not_in = unittest.TestCase.assertNotIn


def _normalizing_assert_in(self, member, container, msg=None):
    if isinstance(container, str):
        container = strip_translation_markers(container)
    return _assert_in(self, member, container, msg)


def _normalizing_assert_not_in(self, member, container, msg=None):
    if isinstance(container, str):
        container = strip_translation_markers(container)
    return _assert_not_in(self, member, container, msg)


unittest.TestCase.assertIn = _normalizing_assert_in
unittest.TestCase.assertNotIn = _normalizing_assert_not_in
