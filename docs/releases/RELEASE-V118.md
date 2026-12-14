# ASCII Saver V118 (0.118.0) | editor window lifetime

**Date:** 2026-12-14.

## User-facing changes

- Performance History and Measured Durations are reused when already open
  instead of stacking a new window on every click, and their references are
  cleared on close.
- Closing Preferences closes transient diagnostics and tool windows
  explicitly instead of leaving them over a destroyed parent.
- Closing Preferences respects the artwork editor. Unsaved artwork edits
  get their own discard confirmation first and Preferences stays open until
  that question is answered.

## Validation

- Offline tests, installer integration tests, static analysis and Xvfb
  smoke construction pass locally.
- Visual QA of every Preferences section at 360px width under Xvfb found no
  clipped or overlapping elements.
- A fresh 80 second idle measurement of the packaged KDE watcher on a live
  desktop showed about 0.02 percent CPU. The historical idle CPU report
  does not reproduce and stays closed.
