# ASCII Saver V117 (0.117.0) | cross-version config safety

**Date:** 2026-12-14.

## User-facing changes

- Harden preferences persistence across versions. Saving Preferences or
  playlists from an older build preserves top-level keys, per-monitor
  fields and playlist entries written by a newer build, including unknown
  effects and order values.
- Playback filters playlists per entry. One entry this version cannot play
  no longer discards the remaining playlists.
- A field that fails validation loads as its default for playback, but an
  untouched field no longer overwrites its raw future value on save.

## Validation

- Offline tests, installer integration tests, static analysis and Xvfb
  smoke construction pass locally.
