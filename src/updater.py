"""Self-update check, staging and apply for user-local installations.

The flow mirrors the nonsteam games updater. A check asks the update feed
what the latest release is, downloads and verifies it into a staging area,
and records a pending update. Applying runs only after the Preferences
process exits, because the running application cannot replace its own files.
A detached helper waits for that exit, runs the staged installer and starts
the new version.

Verification uses the release SHA256SUMS file over HTTPS, the same trust as
install-online.sh. System packages installed under /usr, development builds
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
AUTO_CHECK_INTERVAL = 24 * 60 * 60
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
    if root is None:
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
        return response.read()


def download_to_file(url: str, destination: Path, timeout: float = 120) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"ASCII-Saver/{BUILD_VERSION} (updater)"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        with partial.open("wb") as output:
            shutil.copyfileobj(response, output)
    partial.replace(destination)


def parse_release(payload: bytes) -> tuple[str, dict[str, dict]]:
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("update feed did not return a release object")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or parse_version(tag) is None:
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
    source = Path(pending.source_dir)
    if not (source / "install.sh").is_file():
        return None
    if parse_version(pending.version) is None:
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


def stage_release(
    version: str,
    assets: dict[str, dict],
    current: str,
    directory: Path | None = None,
    cache: Path | None = None,
) -> Pending:
    log = CappedLog(state_dir(directory))
    archive_name = f"ascii-saver-{version}.tar.gz"
    if archive_name not in assets:
        raise ValueError(f"release {version} has no source archive {archive_name}")
    if "SHA256SUMS" not in assets:
        raise ValueError(f"release {version} has no SHA256SUMS manifest")
    staging = cache_dir(cache) / "staging" / version
    downloaded = staging / archive_name
    sums_path = staging / "SHA256SUMS"
    download_to_file(assets["SHA256SUMS"]["url"], sums_path)
    checksums = parse_checksums(sums_path.read_text(encoding="utf-8"))
    expected = checksums.get(archive_name)
    if expected is None:
        raise ValueError(f"SHA256SUMS has no entry for {archive_name}")
    log.write("INFO", f"current {current}, staging {version} from {assets[archive_name]['url']}")
    download_to_file(assets[archive_name]["url"], downloaded)
    actual = sha256_file(downloaded)
    if actual != expected:
        downloaded.unlink(missing_ok=True)
        raise ValueError(f"archive SHA-256 mismatch for {archive_name}")
    expected_size = assets[archive_name].get("size")
    size = downloaded.stat().st_size
    if expected_size is not None and size != expected_size:
        downloaded.unlink(missing_ok=True)
        raise ValueError(f"archive size mismatch for {archive_name}")
    extracted_root = staging / "extracted"
    shutil.rmtree(extracted_root, ignore_errors=True)
    source_dir = extract_source_archive(downloaded, extracted_root)
    staged_version = ""
    try:
        staged_version = (source_dir / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        staged_version = ""
    if staged_version != version:
        raise ValueError("staged archive VERSION does not match the release version")
    if not (source_dir / "install.sh").is_file():
        raise ValueError("staged archive has no install.sh")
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


def check_now(directory: Path | None = None, cache: Path | None = None) -> Report:
    """Blocking check. Callers run this on a worker thread, never on the UI."""
    found = availability()
    if not found.ready or found.root is None:
        return Report(FAILED, BUILD_VERSION, message="This build does not update itself.")
    current = current_version(found.root)
    log = CappedLog(state_dir(directory))
    pending = load_pending(directory)
    if pending is not None and is_newer(pending.version, current):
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
        staged = stage_release(version, assets, current, directory, cache)
    except Exception as error:
        message = f"update failed: {error}"
        log.write("WARN", message)
        settings.record(FAILED, version, message)
        return Report(FAILED, current, version, message=message)
    settings.record(AVAILABLE, version)
    return Report(AVAILABLE, current, version, pending=staged)


def auto_check_due() -> bool:
    if os.environ.get("ASCII_SAVER_NO_UPDATE_CHECK") in ("1", "true", "TRUE", "yes"):
        return False
    settings = UpdateSettings.load()
    if not settings.auto:
        return False
    if not availability().ready:
        return False
    if settings.checked_at is not None and settings.last_result != AVAILABLE:
        if int(time.time()) - settings.checked_at < AUTO_CHECK_INTERVAL:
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
    flag = state_dir(directory) / RELAUNCH_FLAG
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1\n", encoding="utf-8")
    spawn_apply_helper(os.getpid(), directory, cache)


def spawn_apply_helper(wait_pid: int, directory: Path | None = None, cache: Path | None = None) -> None:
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
    source_dir = Path(pending.source_dir)
    installer = source_dir / "install.sh"
    if not installer.is_file():
        log.write("ERROR", f"staged installer missing: {installer}")
        return 1
    archive = Path(pending.archive_path)
    if archive.is_file() and sha256_file(archive) != pending.sha256:
        log.write("ERROR", "staged archive hash changed since the check")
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
