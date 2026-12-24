"""One bounded background queue for all displays' content-addressed effect packs."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
from zipfile import BadZipFile

from gi.repository import GLib
from preview_asset import PackedPreview


class ArtworkPacks:
    def __init__(self, binary, ready):
        self.binary = Path(binary)
        self.ready = ready
        self.root = Path(os.environ.get('XDG_CACHE_HOME') or GLib.get_user_cache_dir()) / 'ascii-saver' / 'artwork-previews-v1'
        self.lock = threading.Lock()
        self.pending = {}
        self.running = False
        self.closed = False
        self.keys = {}

    def close(self):
        with self.lock:
            self.closed = True
            self.pending.clear()
            self.ready = None

    def request(self, sources, selected, effects):
        """Queue the chosen display first. Never reuse a filename as an identity."""
        images = {}
        keys = {}
        try:
            renderer = self.binary.stat()
        except OSError:
            return {}
        for display in dict.fromkeys([selected, *sources]):
            try:
                with sources[display].open('rb') as stream:
                    data = stream.read(2_000_001)
            except OSError:
                continue
            if not data.strip() or len(data) > 2_000_000:
                continue
            digest = hashlib.sha256(f'{renderer.st_size}:{renderer.st_mtime_ns}:'.encode() + data).hexdigest()
            images[digest] = data
            keys[display] = digest
        jobs = {(key, effect): data for key, data in images.items() for effect in effects}
        with self.lock:
            if self.closed:
                return {}
            self.keys = keys
            self.pending = jobs
            if jobs and not self.running:
                self.running = True
                threading.Thread(target=self._work, name='artwork-packs', daemon=True).start()
        return keys

    def _deliver(self, key, effect, path):
        if self.ready is not None and key in self.keys.values():
            self.ready(key, effect, path)
        return GLib.SOURCE_REMOVE

    def _work(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.running = False
                    return
                key, effect = next(iter(self.pending))
                data = self.pending.pop((key, effect))
            dest = self.root / key / (effect + '.aspr')
            try:
                if not self._valid(dest):
                    from artwork_preview_pack import generate_pack
                    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                    # Snapshot the input: edits while rendering cannot poison the old key.
                    with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                        artwork = Path(tmp) / 'artwork.txt'
                        artwork.write_bytes(data)
                        generate_pack(self.binary, artwork, effect, dest)
                    if not self._valid(dest):
                        raise ValueError('invalid preview pack')
                GLib.idle_add(self._deliver, key, effect, dest)
                if effect == 'wipe':
                    self._prune()
            except Exception:
                logging.exception('Cannot render %s thumbnail', effect)
                GLib.idle_add(self._deliver, key, effect, None)

    @staticmethod
    def _valid(path):
        try:
            with PackedPreview(path) as pack:
                pack.mask_frame(0)
            return True
        except (OSError, ValueError, BadZipFile, KeyError, RuntimeError):
            return False

    def _prune(self):
        # Never evict another active display, even when it shares the same file.
        try:
            protected = set(self.keys.values())
            old = [p for p in self.root.iterdir() if len(p.name) == 64 and
                   all(c in '0123456789abcdef' for c in p.name) and not p.is_symlink()
                   and p.is_dir() and p.name not in protected]
            for path in sorted(old, key=lambda p: p.stat().st_mtime, reverse=True)[3:]:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass
