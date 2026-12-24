"""Self-update check, staging and apply for user-local installations.

The flow mirrors the nonsteam games updater. A check asks the update feed
what the latest release is, downloads and verifies it into a staging area,
and records a pending update. Applying runs only after the Preferences
process exits, because the running application cannot replace its own files.
A detached helper waits for that exit, runs the staged installer and starts
the new version.

Verification uses a pinned Ed25519 key over the release checksum manifest. System packages installed under /usr, development builds
and plain source checkouts do not update themselves. Their Preferences row
says so instead of a generic failure.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


from build_channel import development_build, packaged_build
from build_info import BUILD_VERSION
from update_prefs import AVAILABLE, FAILED, UP_TO_DATE, UpdateSettings


DEFAULT_REPOSITORY = "JustAdreamerFL/ascii-saver"
RELAUNCH_FLAG = "relaunch-after-update"
PENDING_FILE = "pending.json"
LOG_FILE = "updater.log"
LOG_OLD_FILE = "updater.log.1"
MAX_LOG_FILE = 32 * 1024
MAX_ARCHIVE_MEMBERS = 10_000
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
WINDOWS = sys.platform == "win32"
PUBLIC_KEY = '-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEA7TwqndcVJ1rIw2LVoFftX6ortwRUtp+RRJl8gO/Px44=\n-----END PUBLIC KEY-----\n'
_CHECK_LOCK = threading.Lock()
VERSION_PATTERN = re.compile(r"^v?([0-9]+)\.([0-9]+)\.([0-9]+)(?:[-+.].*)?$")

FLATPAK = "flatpak"
PACKAGE_MANAGER = "package_manager"
DEVELOPMENT = "development"
PORTABLE = "portable"


@dataclass
class Availability:
    ready: bool
    root: Path | None = None
    reason: str | None = None


@dataclass
class Pending:
    version: str
    archive_name: str
    archive_path: str
    source_dir: str
    sha256: str
    size: int

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "archive_name": self.archive_name,
            "archive_path": self.archive_path,
            "source_dir": self.source_dir,
            "sha256": self.sha256,
            "size": self.size,
        }

    @classmethod
    def from_dict(cls, data: object) -> "Pending | None":
        if not isinstance(data, dict):
            return None
        fields = ("version", "archive_name", "archive_path", "source_dir", "sha256")
        if not all(isinstance(data.get(name), str) and data.get(name) for name in fields):
            return None
        size = data.get("size")
        if isinstance(size, bool) or not isinstance(size, int):
            return None
        return cls(
            version=str(data["version"]),
            archive_name=str(data["archive_name"]),
            archive_path=str(data["archive_path"]),
            source_dir=str(data["source_dir"]),
            sha256=str(data["sha256"]),
            size=size,
        )


@dataclass
class Report:
    result: str
    current: str
    latest: str | None = None
    message: str | None = None
    pending: Pending | None = None


def repository() -> str:
    return (
        os.environ.get("ASCII_SAVER_REPOSITORY")
        or os.environ.get("KDE_ASCII_SAVER_REPOSITORY")
        or DEFAULT_REPOSITORY
    )


def latest_release_url() -> str:
    override = os.environ.get("ASCII_SAVER_UPDATE_URL")
    if override:
        return override
    return f"https://api.github.com/repos/{repository()}/releases/latest"


def state_dir(path: Path | None = None) -> Path:
    if path is not None:
        return path
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return state_home / "ascii-saver" / "updates"


def cache_dir(path: Path | None = None) -> Path:
    if path is not None:
        return path
    cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return cache_home / "ascii-saver" / "updates"


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = VERSION_PATTERN.match(text.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer(latest: str, current: str) -> bool:
    latest_parts = parse_version(latest)
    current_parts = parse_version(current)
    if latest_parts is None or current_parts is None:
        return False
    return latest_parts > current_parts


def installed_root(module_dir: Path | None = None) -> Path | None:
    """The user-local install root this process runs from, if any.

    A user-local install keeps VERSION next to the flat Python modules, so a
    directory with a readable VERSION marks a real installation. A source
    checkout keeps its modules in src/ without a VERSION file there, and a
    packaged build is rejected before this point.
    """
    env_root = os.environ.get("ASCII_SAVER_INSTALL_DIR")
    candidates: list[Path] = []
    if env_root:
        candidates.append(Path(env_root).expanduser())
    candidates.append((module_dir or Path(__file__).resolve().parent))
    for candidate in candidates:
        version_file = candidate / "VERSION"
        try:
            text = version_file.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if parse_version(text):
            return candidate.resolve()
    return None


def current_version(root: Path | None = None) -> str:
    if root is not None:
        try:
            text = (root / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if parse_version(text):
            return text
    return BUILD_VERSION


def availability(module_dir: Path | None = None) -> Availability:
    if Path("/.flatpak-info").exists():
        return Availability(False, reason=FLATPAK)
    if packaged_build():
        return Availability(False, reason=PACKAGE_MANAGER)
    if development_build():
        return Availability(False, reason=DEVELOPMENT)
    root = installed_root(module_dir)
    if root is None or (WINDOWS and not (root.parent / "windows" / "apply-update.ps1").is_file()):
        return Availability(False, reason=PORTABLE)
    return Availability(True, root=root)


class CappedLog:
    """Two 32 KiB files, updater.log and updater.log.1, as in nonsteam games."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def write(self, level: str, message: str) -> None:
        line = f"{int(time.time())} {level:<5} {' '.join(message.splitlines())}\n"
        data = line.encode("utf-8", "replace")
        if len(data) > MAX_LOG_FILE:
            data = data[:MAX_LOG_FILE]
        with self.lock:
            active = self.directory / LOG_FILE
            old = self.directory / LOG_OLD_FILE
            try:
                size = active.stat().st_size
            except OSError:
                size = 0
            if size + len(data) > MAX_LOG_FILE and active.is_file():
                old.unlink(missing_ok=True)
                active.rename(old)
            try:
                with active.open("ab") as handle:
                    handle.write(data)
            except OSError:
                return


def fetch_bytes(url: str, timeout: float = 30) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"ASCII-Saver/{BUILD_VERSION} (updater)",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("Oversized release metadata")
        return data


def download_to_file(url: str, destination: Path, timeout: float = 120, *, progress=None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"ASCII-Saver/{BUILD_VERSION} (updater)"},
    )
    limit = 1024 * 1024 if destination.name.startswith("SHA256SUMS") else 512 * 1024 * 1024
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, partial.open("wb") as output:
            total = int(response.headers.get("Content-Length") or 0)
            received = 0
            while chunk := response.read(256 * 1024):
                received += len(chunk)
                if received > limit:
                    raise ValueError("Download exceeds size limit")
                output.write(chunk)
                if progress:
                    progress(received, total)
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def parse_release(payload: bytes) -> tuple[str, dict[str, dict]]:
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("update feed did not return a release object")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("update feed release has no valid tag_name")
    version = tag[1:] if tag.startswith("v") else tag
    assets: dict[str, dict] = {}
    raw_assets = data.get("assets")
    if isinstance(raw_assets, list):
        for asset in raw_assets:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            url = asset.get("browser_download_url")
            if isinstance(name, str) and isinstance(url, str):
                size = asset.get("size")
                assets[name] = {
                    "url": url,
                    "size": size if isinstance(size, int) and not isinstance(size, bool) else None,
                }
    return version, assets


def parse_checksums(text: str) -> dict[str, str]:
    checksums: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            checksums[parts[1].lstrip("*")] = parts[0].lower()
    return checksums


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pending_path(directory: Path | None = None) -> Path:
    return state_dir(directory) / PENDING_FILE


def load_pending(directory: Path | None = None) -> Pending | None:
    path = pending_path(directory)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pending = Pending.from_dict(data)
    if pending is None:
        return None
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", pending.version):
        return None
    if pending.archive_name != release_name(pending.version) or not Path(pending.archive_path).is_file():
        return None
    return pending


def pending_version(directory: Path | None = None) -> str | None:
    root = installed_root()
    current = current_version(root)
    pending = load_pending(directory)
    if pending is not None and is_newer(pending.version, current):
        return pending.version
    return None


def save_pending(pending: Pending, directory: Path | None = None) -> None:
    path = pending_path(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(pending.to_dict(), indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def remove_pending(directory: Path | None = None) -> None:
    pending_path(directory).unlink(missing_ok=True)


def extract_source_archive(archive: Path, destination: Path) -> Path:
    """Extract a release tarball with the install-online.sh safety rules."""
    destination.mkdir(parents=True, exist_ok=True)
    roots: set[str] = set()
    with tarfile.open(archive, "r:gz") as release:
        members = release.getmembers()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError("release archive has too many members")
        if sum(member.size for member in members) > MAX_ARCHIVE_BYTES:
            raise ValueError("release archive exceeds the size limit")
        for member in members:
            parts = PurePosixPath(member.name).parts
            if not parts or PurePosixPath(member.name).is_absolute() or ".." in parts:
                raise ValueError(f"unsafe archive member: {member.name}")
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"unsupported archive member: {member.name}")
            roots.add(parts[0])
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                target.chmod(0o755)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = release.extractfile(member)
            if source is None:
                raise ValueError(f"could not read archive member: {member.name}")
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output)
            target.chmod(0o755 if member.mode & 0o111 else 0o644)
    if len(roots) != 1:
        raise ValueError("release archive does not contain one top-level directory")
    return destination / roots.pop()


def release_name(version: str) -> str:
    if WINDOWS:
        return f"ASCII-Saver-{version}-win64-x86_64-installable.exe"
    return f"ascii-saver-{version}.tar.gz"


def signed_checksums(folder: Path) -> dict[str, str]:
    executable = Path(__file__).resolve().parent.parent / "bin" / "openssl.exe" if WINDOWS else "openssl"
    manifest = folder / "SHA256SUMS"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        public_key = Path(temp) / "key.pem"
        public_key.write_text(PUBLIC_KEY, encoding="ascii")
        checked = subprocess.run([executable, "pkeyutl", "-verify", "-pubin", "-inkey", public_key,
                                  "-rawin", "-in", manifest, "-sigfile", folder / "SHA256SUMS.sig"],
                                 capture_output=True, timeout=15,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if checked.returncode:
            raise ValueError("Invalid release signature")
    return parse_checksums(manifest.read_text(encoding="utf-8"))


def verified_archive(pending: Pending, cache: Path | None = None) -> Path:
    folder = cache_dir(cache) / "staging" / pending.version
    archive = folder / release_name(pending.version)
    if (archive != Path(pending.archive_path) or archive.stat().st_size != pending.size
            or signed_checksums(folder).get(archive.name) != pending.sha256
            or sha256_file(archive) != pending.sha256):
        raise ValueError("The staged update changed since download")
    return archive


def unpack_update(archive: Path, version: str) -> Path:
    extracted = archive.parent / "extracted"
    shutil.rmtree(extracted, ignore_errors=True)
    source = extract_source_archive(archive, extracted)
    if (source / "VERSION").read_text(encoding="utf-8").strip() != version:
        raise ValueError("Staged VERSION does not match the release")
    if not (source / "install.sh").is_file():
        raise ValueError("Staged archive has no install.sh")
    return source


def stage_release(
    version: str,
    assets: dict[str, dict],
    current: str,
    directory: Path | None = None,
    cache: Path | None = None,
    *, stage=True, progress=None,
) -> Pending | None:
    log = CappedLog(state_dir(directory))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) or not is_newer(version, current):
        raise ValueError("Invalid update version")
    archive_name = release_name(version)
    if archive_name not in assets:
        raise ValueError(f"release {version} has no {archive_name}")
    staging = cache_dir(cache) / "staging" / version
    downloaded = staging / archive_name
    for name in ("SHA256SUMS", "SHA256SUMS.sig"):
        if name not in assets:
            raise ValueError(f"release {version} has no {name}")
        download_to_file(assets[name]["url"], staging / name)
    expected = signed_checksums(staging).get(archive_name)
    if expected is None:
        raise ValueError(f"SHA256SUMS has no entry for {archive_name}")
    if not stage:
        return None
    log.write("INFO", f"current {current}, staging {version}")
    download_to_file(assets[archive_name]["url"], downloaded, progress=progress)
    actual = sha256_file(downloaded)
    if actual != expected:
        downloaded.unlink(missing_ok=True)
        raise ValueError(f"archive SHA-256 mismatch for {archive_name}")
    expected_size = assets[archive_name].get("size")
    size = downloaded.stat().st_size
    if expected_size is not None and size != expected_size:
        downloaded.unlink(missing_ok=True)
        raise ValueError(f"archive size mismatch for {archive_name}")
    source_dir = staging if WINDOWS else unpack_update(downloaded, version)
    pending = Pending(
        version=version,
        archive_name=archive_name,
        archive_path=str(downloaded),
        source_dir=str(source_dir),
        sha256=actual,
        size=size,
    )
    save_pending(pending, directory)
    log.write("INFO", f"staged {version} at {source_dir}")
    return pending


def check_now(directory: Path | None = None, cache: Path | None = None, *, stage=True, progress=None) -> Report:
    with _CHECK_LOCK:
        return _check(directory, cache, stage, progress)


def _check(directory, cache, stage, progress) -> Report:
    """Blocking check. Callers run this on a worker thread, never on the UI."""
    found = availability()
    if not found.ready or found.root is None:
        return Report(FAILED, BUILD_VERSION, message="This build does not update itself.")
    current = current_version(found.root)
    log = CappedLog(state_dir(directory))
    pending = load_pending(directory)
    if pending is not None and is_newer(pending.version, current):
        try:
            verified_archive(pending, cache)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            log.write("WARN", f"discarding unverified update: {error}")
            remove_pending(directory)
        else:
            UpdateSettings.load().record(AVAILABLE, pending.version)
            return Report(AVAILABLE, current, pending.version, pending=pending)
    settings = UpdateSettings.load()
    try:
        version, assets = parse_release(fetch_bytes(latest_release_url()))
    except Exception as error:
        message = f"update check failed: {error}"
        log.write("WARN", message)
        settings.record(FAILED, None, message)
        return Report(FAILED, current, message=message)
    if not is_newer(version, current):
        log.write("INFO", f"current {current}, latest {version} (up to date)")
        if pending is not None:
            remove_pending(directory)
        settings.record(UP_TO_DATE, version)
        return Report(UP_TO_DATE, current, version)
    try:
        staged = stage_release(version, assets, current, directory, cache, stage=stage, progress=progress)
    except Exception as error:
        message = f"update failed: {error}"
        log.write("WARN", message)
        settings.record(FAILED, version, message)
        return Report(FAILED, current, version, message=message)
    UpdateSettings.load().record(AVAILABLE, version)
    return Report(AVAILABLE, current, version, pending=staged)


def auto_check_due() -> bool:
    if os.environ.get("ASCII_SAVER_NO_UPDATE_CHECK") in ("1", "true", "TRUE", "yes"):
        return False
    settings = UpdateSettings.load()
    if not settings.auto:
        return False
    if not availability().ready:
        return False
    return True


def check_in_background(directory: Path | None = None, cache: Path | None = None) -> None:
    """Silent startup check. The result lands in updates.json for Preferences."""
    if not auto_check_due():
        return

    def run() -> None:
        check_now(directory, cache)

    threading.Thread(target=run, daemon=True).start()


def request_install_and_restart(directory: Path | None = None, cache: Path | None = None) -> None:
    if WINDOWS:
        launch_windows_update(directory, cache, restart=True)
        return
    flag = state_dir(directory) / RELAUNCH_FLAG
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1\n", encoding="utf-8")
    spawn_apply_helper(os.getpid(), directory, cache)


def launch_windows_update(directory=None, cache=None, *, restart=False):
    pending = load_pending(directory)
    found = availability()
    if not found.ready or pending is None or not is_newer(pending.version, current_version(found.root)):
        raise ValueError("No newer update is ready")
    path = verified_archive(pending, cache)
    root = found.root.parent
    state = state_dir(directory)
    system = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    command = [str(system), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
               str(root / "windows" / "apply-update.ps1"), "-ParentId", str(os.getpid()),
               "-Root", str(root), "-Installer", str(path), "-ExpectedHash", pending.sha256,
               "-Version", pending.version, "-State", str(state)]
    if restart:
        command.append("-Restart")
    subprocess.Popen(command, cwd=state, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def install_on_exit():
    if not availability().ready or not pending_version() or (state_dir() / "apply-failed").exists():
        return
    if WINDOWS:
        launch_windows_update()
    else:
        spawn_apply_helper(os.getpid(), restart=False)


def spawn_apply_helper(wait_pid: int, directory: Path | None = None, cache: Path | None = None, *, restart=True) -> None:
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "apply",
        "--wait-pid",
        str(wait_pid),
        "--state-dir",
        str(state_dir(directory)),
        "--cache-dir",
        str(cache_dir(cache)),
    ]
    if not restart:
        command.append("--no-restart")
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def wait_for_exit(pid: int, timeout: float = 120) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return True
        time.sleep(0.2)
    return False


def settings_launcher() -> Path | None:
    candidate = Path.home() / ".local" / "bin" / "ascii-saver-settings"
    if candidate.is_file():
        return candidate
    root = installed_root()
    if root is not None and (root / "settings.py").is_file() and (root / "venv" / "bin" / "python").is_file():
        return root / "venv" / "bin" / "python"
    return None


def spawn_settings() -> bool:
    launcher = settings_launcher()
    if launcher is None:
        return False
    root = installed_root()
    if launcher.name.startswith("python") and root is not None:
        command = [str(launcher), str(root / "settings.py")]
    else:
        command = [str(launcher)]
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    return True


def apply_pending(
    wait_pid: int | None = None,
    directory: Path | None = None,
    cache: Path | None = None,
    restart: bool = True,
) -> int:
    """Apply a staged update after the waiting process exits.

    Consumes the relaunch flag before touching anything, so a failed apply
    cannot leave a restart request behind for a later ordinary exit.
    """
    state = state_dir(directory)
    log = CappedLog(state)
    flag = state / RELAUNCH_FLAG
    relaunch = restart and flag.is_file()
    flag.unlink(missing_ok=True)
    if wait_pid is not None and wait_pid > 0:
        if not wait_for_exit(wait_pid):
            log.write("ERROR", f"timed out waiting for process {wait_pid} to exit")
            return 1
    pending = load_pending(directory)
    if pending is None:
        log.write("WARN", "apply requested but no staged update exists")
        return 1
    try:
        if WINDOWS:
            raise ValueError("Use the external Windows update helper")
        archive = verified_archive(pending, cache)
        source_dir = unpack_update(archive, pending.version)
        installer = source_dir / "install.sh"
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        log.write("ERROR", f"could not verify update: {error}")
        remove_pending(directory)
        return 1
    log.write("INFO", f"applying staged update {pending.version}")
    cache_root = cache_dir(cache)
    log_path = state / LOG_FILE
    try:
        with log_path.open("ab") as log_handle:
            result = subprocess.run(
                [str(installer), "--non-interactive"],
                cwd=str(source_dir),
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                check=False,
            )
    except OSError as error:
        log.write("ERROR", f"could not start installer: {error}")
        return 1
    if result.returncode != 0:
        log.write("ERROR", f"installer failed with exit code {result.returncode}")
        UpdateSettings.load().record(
            FAILED,
            pending.version,
            f"Installing version {pending.version} failed. See the update log.",
        )
        return 1
    log.write("INFO", f"applied {pending.version}")
    remove_pending(directory)
    shutil.rmtree(cache_root / "staging" / pending.version, ignore_errors=True)
    UpdateSettings.load().record(UP_TO_DATE, pending.version)
    if relaunch and spawn_settings():
        log.write("INFO", "started the new version")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ASCII Saver updater")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check", help="check the feed and stage any update")
    subparsers.add_parser("pending", help="print the staged update, if any")
    apply_parser = subparsers.add_parser("apply", help="apply a staged update")
    apply_parser.add_argument("--wait-pid", type=int, default=0)
    apply_parser.add_argument("--state-dir", type=Path, default=None)
    apply_parser.add_argument("--cache-dir", type=Path, default=None)
    apply_parser.add_argument("--no-restart", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "check":
        report = check_now()
        print(json.dumps({
            "result": report.result,
            "current": report.current,
            "latest": report.latest,
            "message": report.message,
            "pending_version": report.pending.version if report.pending else None,
        }, indent=2))
        return 0 if report.result != FAILED else 1
    if args.command == "pending":
        pending = load_pending()
        print(json.dumps(pending.to_dict() if pending else None, indent=2))
        return 0
    return apply_pending(
        wait_pid=args.wait_pid or None,
        directory=args.state_dir,
        cache=args.cache_dir,
        restart=not args.no_restart,
    )


if __name__ == "__main__":
    raise SystemExit(main())
