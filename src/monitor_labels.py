"""Display-count-aware UI labels, independent of GTK for regression testing."""
from i18n import _


def playback_title(count: int) -> str:
    """Label for the currently connected output count."""
    if count == 1:
        return _("Start on this display")
    if count > 1:
        return _("Start on all displays")
    return _("Start screensaver")


def connected_displays(count: int) -> str:
    if count == 1:
        return _("1 display connected")
    return _("{count} displays connected").format(count=max(0, count))
