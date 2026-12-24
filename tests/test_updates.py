"""Update preferences, staged checks and apply contracts."""
from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _bootstrap import ROOT, read_source

import updater
from update_prefs import AVAILABLE, FAILED, UP_TO_DATE, UpdateSettings


def make_tarball(version: str, members: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in members.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith("install.sh") else 0o644
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def release_payload(version: str, assets: dict[str, int]) -> bytes:
    return json.dumps({
        "tag_name": f"v{version}",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://example.test/{name}",
                "size": size,
            }
            for name, size in assets.items()
        ],
    }).encode("utf-8")


class UpdateSettingsTests(unittest.TestCase):
    def test_missing_and_corrupt_files_keep_automatic_checks_on(self):
        self.assertTrue(UpdateSettings.parse(None).auto)
        self.assertTrue(UpdateSettings.parse("not json at all").auto)
        self.assertEqual(UpdateSettings.parse("not json").last_result, None)

    def test_partial_file_keeps_auto_default(self):
        parsed = UpdateSettings.parse('{"last_result":"up_to_date"}')
        self.assertTrue(parsed.auto)
        self.assertEqual(parsed.last_result, UP_TO_DATE)

    def test_record_keeps_auto_choice_and_caps_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "updates.json"
            settings = UpdateSettings(auto=False)
            settings.record(FAILED, "0.117.0", "first line\nsecond " + "x" * 300, path)
            loaded = UpdateSettings.load(path)
            self.assertFalse(loaded.auto)
            self.assertEqual(loaded.last_result, FAILED)
            self.assertEqual(loaded.offered_version, "0.117.0")
            self.assertNotIn("\n", loaded.message or "")
            self.assertLessEqual(len(loaded.message or ""), 161)
            self.assertIsNotNone(loaded.checked_at)

    def test_round_trip_through_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "updates.json"
            UpdateSettings(auto=False, last_result=AVAILABLE, offered_version="0.117.0").save(path)
            loaded = UpdateSettings.load(path)
            self.assertFalse(loaded.auto)
            self.assertEqual(loaded.last_result, AVAILABLE)
            self.assertEqual(loaded.offered_version, "0.117.0")


class VersionTests(unittest.TestCase):
    def test_versions_compare_as_numbers(self):
        self.assertTrue(updater.is_newer("0.117.0", "0.116.0"))
        self.assertTrue(updater.is_newer("v1.0.0", "0.116.0"))
        self.assertFalse(updater.is_newer("0.116.0", "0.116.0"))
        self.assertFalse(updater.is_newer("0.115.0", "0.116.0"))
        self.assertFalse(updater.is_newer("not-a-version", "0.116.0"))
        self.assertEqual(updater.parse_version("v0.116.0"), (0, 116, 0))

    def test_release_and_checksum_parsing(self):
        version, assets = updater.parse_release(release_payload("0.117.0", {"a.tar.gz": 12}))
        self.assertEqual(version, "0.117.0")
        self.assertEqual(assets["a.tar.gz"]["size"], 12)
        checksums = updater.parse_checksums("AB" * 32 + "  a.tar.gz\nbad line\n")
        self.assertEqual(checksums["a.tar.gz"], "ab" * 32)


class AvailabilityTests(unittest.TestCase):
    def test_packaged_build_is_managed_by_the_package_manager(self):
        with patch.object(updater, "packaged_build", return_value=True):
            found = updater.availability()
        self.assertFalse(found.ready)
        self.assertEqual(found.reason, updater.PACKAGE_MANAGER)

    def test_development_build_does_not_update_itself(self):
        with (
            patch.object(updater, "packaged_build", return_value=False),
            patch.object(updater, "development_build", return_value=True),
        ):
            found = updater.availability()
        self.assertFalse(found.ready)
        self.assertEqual(found.reason, updater.DEVELOPMENT)

    def test_source_checkout_is_not_an_installation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(updater, "packaged_build", return_value=False),
                patch.object(updater, "development_build", return_value=False),
                patch.dict("os.environ", {}, clear=True),
            ):
                found = updater.availability(module_dir=root)
        self.assertFalse(found.ready)
        self.assertEqual(found.reason, updater.PORTABLE)

    def test_user_local_install_root_is_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "VERSION").write_text("0.116.0\n", encoding="utf-8")
            with (
                patch.object(updater, "packaged_build", return_value=False),
                patch.object(updater, "development_build", return_value=False),
                patch.dict("os.environ", {}, clear=True),
            ):
                found = updater.availability(module_dir=root)
        self.assertTrue(found.ready)
        self.assertEqual(found.root, root.resolve())


class CheckTests(unittest.TestCase):
    def test_signed_manifest_must_match_the_pinned_release_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            key = folder / 'key.pem'
            subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', key], check=True)
            public = subprocess.check_output(['openssl', 'pkey', '-in', key, '-pubout'], text=True)
            manifest = folder / 'SHA256SUMS'
            manifest.write_text('a' * 64 + '  test.exe\n')
            subprocess.run(['openssl', 'pkeyutl', '-sign', '-rawin', '-inkey', key,
                            '-in', manifest, '-out', folder / 'SHA256SUMS.sig'], check=True)
            with patch.object(updater, 'PUBLIC_KEY', public):
                self.assertEqual(updater.signed_checksums(folder)['test.exe'], 'a' * 64)
                manifest.write_text('b' * 64 + '  test.exe\n')
                with self.assertRaises(ValueError):
                    updater.signed_checksums(folder)

    def test_windows_uses_installer_with_manual_check_before_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.ready_root(tmp)
            v = '0.117.0'
            name = 'ASCII-Saver-0.117.0-win64-x86_64-installable.exe'
            payload = release_payload(v, {name: 2, 'SHA256SUMS': 100, 'SHA256SUMS.sig': 64})
            state, cache = root / 'state', root / 'cache'
            downloads = []
            def download(url, dest, **kw):
                downloads.append(dest.name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(b'MZ')
            with (patch.dict('os.environ', {'XDG_CONFIG_HOME': tmp}),
                  patch.object(updater, 'WINDOWS', True),
                  patch.object(updater, 'availability', return_value=updater.Availability(True, root)),
                  patch.object(updater, 'fetch_bytes', return_value=payload),
                  patch.object(updater, 'signed_checksums', return_value={name: hashlib.sha256(b'MZ').hexdigest()}),
                  patch.object(updater, 'download_to_file', download)):
                self.assertEqual(updater.check_now(state, cache, stage=False).result, AVAILABLE)
                self.assertNotIn(name, downloads)
                ready = updater.check_now(state, cache)
                self.assertEqual(ready.pending.archive_name, name)
                self.assertEqual(updater.check_now(state, cache).pending, ready.pending)
                self.assertEqual(downloads.count(name), 1)
                Path(ready.pending.archive_path).write_bytes(b'NO')
                with self.assertRaises(ValueError):
                    updater.verified_archive(ready.pending, cache)

    def ready_root(self, tmp: str, version: str = "0.116.0") -> Path:
        root = Path(tmp) / "install"
        root.mkdir(parents=True)
        (root / "VERSION").write_text(version + "\n", encoding="utf-8")
        return root

    def test_up_to_date_check_records_without_downloading(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.ready_root(tmp)
            state = Path(tmp) / "state"
            cache = Path(tmp) / "cache"
            config_home = Path(tmp) / "config"
            payload = release_payload("0.116.0", {})
            downloads = []
            with (
                patch.dict("os.environ", {"XDG_CONFIG_HOME": str(config_home)}, clear=False),
                patch.object(updater, "availability", return_value=updater.Availability(True, root)),
                patch.object(updater, "fetch_bytes", return_value=payload),
                patch.object(updater, "download_to_file", lambda url, dest: downloads.append(url)),
            ):
                report = updater.check_now(directory=state, cache=cache)
            self.assertEqual(report.result, UP_TO_DATE)
            self.assertEqual(report.latest, "0.116.0")
            self.assertEqual(downloads, [])
            recorded = UpdateSettings.load(config_home / "ascii-saver" / "updates.json")
            self.assertEqual(recorded.last_result, UP_TO_DATE)


    def test_newer_release_is_staged_and_second_check_reuses_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.ready_root(tmp)
            state = Path(tmp) / "state"
            cache = Path(tmp) / "cache"
            config_home = Path(tmp) / "config"
            archive_name = "ascii-saver-0.117.0.tar.gz"
            archive_bytes = make_tarball("0.117.0", {
                "ascii-saver-0.117.0/VERSION": "0.117.0\n",
                "ascii-saver-0.117.0/install.sh": "#!/bin/sh\nexit 0\n",
                "ascii-saver-0.117.0/src/updater.py": "# staged\n",
            })
            digest = hashlib.sha256(archive_bytes).hexdigest()
            payload = release_payload("0.117.0", {
                archive_name: len(archive_bytes),
                "SHA256SUMS": 80, "SHA256SUMS.sig": 64,
            })
            fetches = []

            def fake_fetch(url, timeout=30):
                fetches.append(url)
                return payload

            def fake_download(url, destination, timeout=120, **kwargs):
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.name == "SHA256SUMS":
                    destination.write_text(f"{digest}  {archive_name}\n", encoding="utf-8")
                elif destination.name == "SHA256SUMS.sig":
                    destination.write_bytes(b"sig")
                elif destination.name == archive_name:
                    destination.write_bytes(archive_bytes)
                else:
                    raise AssertionError(f"unexpected download {destination}")

            with (
                patch.dict("os.environ", {"XDG_CONFIG_HOME": str(config_home)}, clear=False),
                patch.object(updater, "availability", return_value=updater.Availability(True, root)),
                patch.object(updater, "fetch_bytes", fake_fetch),
                patch.object(updater, "signed_checksums", return_value={archive_name: digest}),
                patch.object(updater, "download_to_file", fake_download),
            ):
                report = updater.check_now(directory=state, cache=cache)
                self.assertEqual(report.result, AVAILABLE)
                self.assertEqual(report.latest, "0.117.0")
                self.assertIsNotNone(report.pending)
                self.assertTrue((Path(report.pending.source_dir) / "install.sh").is_file())
                second = updater.check_now(directory=state, cache=cache)
                self.assertEqual(second.result, AVAILABLE)
                self.assertEqual(second.pending.version, "0.117.0")
            self.assertEqual(len(fetches), 1)
            recorded = UpdateSettings.load(config_home / "ascii-saver" / "updates.json")
            self.assertEqual(recorded.last_result, AVAILABLE)

    def test_checksum_mismatch_refuses_to_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "archive.tar.gz"
            staging = Path(tmp) / "staging"
            fake_archive = make_tarball("0.117.0", {
                "ascii-saver-0.117.0/VERSION": "0.117.0\n",
                "ascii-saver-0.117.0/install.sh": "#!/bin/sh\nexit 0\n",
            })

            def fake_download(url, path, timeout=120):
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.name == "SHA256SUMS":
                    path.write_text("0" * 64 + "  ascii-saver-0.117.0.tar.gz\n", encoding="utf-8")
                else:
                    path.write_bytes(fake_archive)

            assets = {
                "ascii-saver-0.117.0.tar.gz": {"url": "https://example.test/a", "size": len(fake_archive)},
                "SHA256SUMS": {"url": "https://example.test/sums", "size": 80},
            }
            with patch.object(updater, "download_to_file", fake_download):
                with self.assertRaises(ValueError):
                    updater.stage_release(
                        "0.117.0", assets, "0.116.0",
                        directory=staging / "state", cache=staging,
                    )
            self.assertFalse(destination.exists())

    def test_failed_fetch_is_recorded_as_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.ready_root(tmp)
            config_home = Path(tmp) / "config"
            with (
                patch.dict("os.environ", {"XDG_CONFIG_HOME": str(config_home)}, clear=False),
                patch.object(updater, "availability", return_value=updater.Availability(True, root)),
                patch.object(updater, "fetch_bytes", side_effect=OSError("network is down\nwelp")),
            ):
                report = updater.check_now(directory=Path(tmp) / "state", cache=Path(tmp) / "cache")
            self.assertEqual(report.result, FAILED)
            settings = UpdateSettings.load(config_home / "ascii-saver" / "updates.json")
            self.assertEqual(settings.last_result, FAILED)
            self.assertIsNotNone(settings.message)
            self.assertNotIn("\n", settings.message)

    def test_archive_with_parent_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive_path = Path(tmp) / "evil.tar.gz"
            archive_path.write_bytes(make_tarball("0.117.0", {
                "../evil-root/VERSION": "0.117.0\n",
                "../evil-root/install.sh": "#!/bin/sh\nexit 0\n",
            }))
            with self.assertRaises(ValueError):
                updater.extract_source_archive(archive_path, Path(tmp) / "out")
            self.assertFalse((Path(tmp) / "evil-root").exists())


class ApplyTests(unittest.TestCase):
    def staged_pending(self, tmp: str, installer_body: str) -> updater.Pending:
        root = Path(tmp)
        source = root / "cache" / "staging" / "0.117.0" / "extracted" / "ascii-saver-0.117.0"
        source.mkdir(parents=True)
        (source / "VERSION").write_text("0.117.0\n", encoding="utf-8")
        installer = source / "install.sh"
        installer.write_text(installer_body, encoding="utf-8")
        installer.chmod(0o755)
        archive = root / "cache" / "staging" / "0.117.0" / "ascii-saver-0.117.0.tar.gz"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(make_tarball("0.117.0", {
            "ascii-saver-0.117.0/VERSION": "0.117.0\n", "ascii-saver-0.117.0/install.sh": installer_body}))
        signed = patch.object(updater, "signed_checksums", return_value={archive.name: updater.sha256_file(archive)})
        signed.start()
        self.addCleanup(signed.stop)
        return updater.Pending(
            version="0.117.0",
            archive_name=archive.name,
            archive_path=str(archive),
            source_dir=str(source),
            sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
            size=archive.stat().st_size,
        )

    def test_successful_apply_installs_clears_pending_and_restarts(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "applied.txt"
            pending = self.staged_pending(tmp, f"#!/bin/sh\nprintf done > {marker}\n")
            state = Path(tmp) / "state"
            cache = Path(tmp) / "cache"
            config_home = Path(tmp) / "config"
            updater.save_pending(pending, directory=state)
            (state / updater.RELAUNCH_FLAG).write_text("1\n", encoding="utf-8")
            restarted = []
            with (
                patch.dict("os.environ", {"XDG_CONFIG_HOME": str(config_home)}, clear=False),
                patch.object(updater, "spawn_settings", lambda: restarted.append(True) or True),
            ):
                result = updater.apply_pending(directory=state, cache=cache, restart=True)
            self.assertEqual(result, 0)
            self.assertEqual(marker.read_text(encoding="utf-8"), "done")
            self.assertIsNone(updater.load_pending(directory=state))
            self.assertFalse((state / updater.RELAUNCH_FLAG).exists())
            self.assertEqual(restarted, [True])
            recorded = UpdateSettings.load(config_home / "ascii-saver" / "updates.json")
            self.assertEqual(recorded.last_result, UP_TO_DATE)

    def test_failed_installer_keeps_pending_but_consumes_restart_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            pending = self.staged_pending(tmp, "#!/bin/sh\nexit 3\n")
            state = Path(tmp) / "state"
            cache = Path(tmp) / "cache"
            config_home = Path(tmp) / "config"
            updater.save_pending(pending, directory=state)
            (state / updater.RELAUNCH_FLAG).write_text("1\n", encoding="utf-8")
            with patch.dict("os.environ", {"XDG_CONFIG_HOME": str(config_home)}, clear=False):
                result = updater.apply_pending(directory=state, cache=cache, restart=True)
            self.assertEqual(result, 1)
            self.assertIsNotNone(updater.load_pending(directory=state))
            self.assertFalse((state / updater.RELAUNCH_FLAG).exists())
            recorded = UpdateSettings.load(config_home / "ascii-saver" / "updates.json")
            self.assertEqual(recorded.last_result, FAILED)

    def test_capped_log_never_exceeds_two_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = updater.CappedLog(Path(tmp) / "state")
            for index in range(3000):
                log.write("INFO", f"line {index} " + "x" * 40)
            active = Path(tmp) / "state" / updater.LOG_FILE
            old = Path(tmp) / "state" / updater.LOG_OLD_FILE
            self.assertLessEqual(active.stat().st_size, updater.MAX_LOG_FILE)
            self.assertLessEqual(old.stat().st_size, updater.MAX_LOG_FILE)


class GuiContractTests(unittest.TestCase):
    def test_tools_page_builds_updates_group(self):
        pages = read_source("preferences_pages.py")
        self.assertIn("self._layout_updates(tools)", pages)
        ui = read_source("updates_ui.py")
        for marker in (
            "Adw.ExpanderRow",
            "Check for updates automatically",
            "Installs when the app closes.",
            "Check now",
            "Install and restart",
            "This build does not update itself",
            "request_install_and_restart",
            "Save or discard your Preferences changes before installing the update.",
        ):
            self.assertIn(marker, ui)

    def test_update_switch_is_not_part_of_preferences_dirty_state(self):
        state = read_source("preferences_state.py")
        self.assertNotIn("update_auto_row", state)
        self.assertNotIn("updates_expander", state)

    def test_settings_schedules_the_background_check(self):
        settings = read_source("settings.py")
        self.assertIn("UpdatesUiMixin", settings)
        self.assertIn("GLib.timeout_add(150, self._check_updates_in_background)", settings)

    def test_every_build_reason_has_user_text(self):
        ui = read_source("updates_ui.py")
        for reason in ("updater.FLATPAK", "updater.PACKAGE_MANAGER", "updater.DEVELOPMENT"):
            self.assertIn(reason, ui)

    def test_installer_ships_every_update_module(self):
        installer = (ROOT / "install.sh").read_text(encoding="utf-8")
        for module in ("updates_ui", "updater", "update_prefs"):
            self.assertIn(module, installer)


if __name__ == "__main__":
    unittest.main()
