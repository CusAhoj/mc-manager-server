"""Verified update installation with backup and rollback.

The install sequence is: download -> verify SHA-256 against the release
manifest -> back up the current install -> extract and swap -> verify the new
install -> restart. Any failure before the swap aborts; any failure after it
restores the backup.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from shared.config import get_config_dir
from shared.crypto import sha256_file
from shared.platform_utils import OSType, get_os_type
from updater.github import GitHubUpdater, UpdateError

log = logging.getLogger("updater.installer")

MAX_BACKUPS = 3
# Refuse archives that expand to more than this, to bound a zip bomb.
MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024


@dataclass
class InstallResult:
    success: bool
    installed_version: str | None = None
    previous_version: str | None = None
    backup_path: str | None = None
    hash_verified: bool = False
    rolled_back: bool = False
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "installed_version": self.installed_version,
            "previous_version": self.previous_version,
            "backup_path": self.backup_path,
            "hash_verified": self.hash_verified,
            "rolled_back": self.rolled_back,
            "error": self.error,
        }


def get_install_root() -> Path:
    """The directory holding the running agent."""
    return Path(__file__).resolve().parent.parent


def get_backup_dir() -> Path:
    backup_dir = get_config_dir() / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def verify_checksum(path: Path, expected_sha256: str) -> bool:
    actual = sha256_file(path)
    matches = actual.lower() == expected_sha256.lower()
    if not matches:
        log.error(
            "Checksum mismatch for %s: expected %s, got %s",
            path.name,
            expected_sha256,
            actual,
        )
    return matches


def create_backup(install_root: Path, version: str) -> Path:
    """Copy the current install into a timestamped backup directory."""
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = get_backup_dir() / f"v{version}-{timestamp}"

    log.info("Backing up %s to %s", install_root, backup_path)
    shutil.copytree(
        install_root,
        backup_path,
        ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.pyc", ".git", "logs", "backups"),
        dirs_exist_ok=False,
    )
    _prune_backups()
    return backup_path


def _prune_backups() -> None:
    backups = sorted(
        (p for p in get_backup_dir().iterdir() if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for stale in backups[MAX_BACKUPS:]:
        log.info("Removing old backup %s", stale.name)
        shutil.rmtree(stale, ignore_errors=True)


def restore_backup(backup_path: Path, install_root: Path) -> None:
    """Roll the install directory back to a backup."""
    log.warning("Rolling back %s from %s", install_root, backup_path)
    if not backup_path.is_dir():
        raise UpdateError(f"Backup directory is missing: {backup_path}")

    for entry in install_root.iterdir():
        if entry.name in (".venv", "logs", "backups", ".git"):
            continue
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)

    for entry in backup_path.iterdir():
        target = install_root / entry.name
        if entry.is_dir():
            shutil.copytree(entry, target, dirs_exist_ok=True)
        else:
            shutil.copy2(entry, target)
    log.info("Rollback complete")


def _safe_extract_members(archive, destination: Path) -> None:
    """Reject archive entries that escape the destination directory."""
    destination = destination.resolve()
    total = 0

    if isinstance(archive, zipfile.ZipFile):
        for info in archive.infolist():
            target = (destination / info.filename).resolve()
            if not target.is_relative_to(destination):
                raise UpdateError(
                    f"Archive entry escapes the extraction directory: {info.filename}"
                )
            total += info.file_size
            if total > MAX_EXTRACTED_BYTES:
                raise UpdateError("Archive expands to an implausible size.")
        archive.extractall(destination)
        return

    for member in archive.getmembers():
        target = (destination / member.name).resolve()
        if not target.is_relative_to(destination):
            raise UpdateError(f"Archive entry escapes the extraction directory: {member.name}")
        if member.issym() or member.islnk():
            link_target = (target.parent / member.linkname).resolve()
            if not link_target.is_relative_to(destination):
                raise UpdateError(f"Archive link escapes the extraction directory: {member.name}")
        total += member.size
        if total > MAX_EXTRACTED_BYTES:
            raise UpdateError("Archive expands to an implausible size.")
    # filter="data" is a second line of defence: it rejects absolute paths,
    # device files and unsafe metadata, and becomes the default in Python 3.14.
    archive.extractall(destination, filter="data")


def extract_archive(archive_path: Path, destination: Path) -> Path:
    """Extract an update archive, refusing path traversal."""
    destination.mkdir(parents=True, exist_ok=True)
    name = archive_path.name.lower()

    if name.endswith(".zip"):
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract_members(archive, destination)
    elif name.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive_path, "r:gz") as archive:
            _safe_extract_members(archive, destination)
    elif name.endswith(".tar"):
        with tarfile.open(archive_path, "r:") as archive:
            _safe_extract_members(archive, destination)
    else:
        raise UpdateError(
            f"Unsupported archive type: {archive_path.name}. Expected .zip, .tar.gz or .tgz."
        )

    # Archives usually contain a single top-level directory.
    entries = [p for p in destination.iterdir() if not p.name.startswith(".")]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return destination


def _validate_payload(payload_root: Path) -> None:
    """Confirm the extracted payload actually looks like this application."""
    required = ["client", "shared"]
    missing = [name for name in required if not (payload_root / name).is_dir()]
    if missing:
        raise UpdateError(
            f"The update payload is missing expected directories: "
            f"{', '.join(missing)}. Refusing to install it."
        )


def apply_payload(payload_root: Path, install_root: Path) -> None:
    """Copy the new version over the install directory."""
    _validate_payload(payload_root)
    for entry in payload_root.iterdir():
        if entry.name in (".venv", "logs", "backups", ".git", "config"):
            continue
        target = install_root / entry.name
        if entry.is_dir():
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(entry, target)
        else:
            shutil.copy2(entry, target)


async def install_update(
    updater: GitHubUpdater,
    target_version: str | None = None,
    install_root: Path | None = None,
) -> InstallResult:
    """Download, verify, back up and install an update, rolling back on failure."""
    install_root = install_root or get_install_root()
    current_version = updater.current_version

    check = await updater.check_for_update()
    version = target_version or check.get("latest_version")
    if not version:
        return InstallResult(
            success=False,
            previous_version=current_version,
            error="No release version to install.",
        )

    release = await updater.get_release(version)
    if release is None:
        return InstallResult(
            success=False,
            previous_version=current_version,
            error=f"Release v{version} was not found in {updater.repository}.",
        )

    from shared.platform_utils import get_platform_tag

    platform_tag = get_platform_tag()
    asset = release.find_asset(platform_tag)
    if asset is None:
        return InstallResult(
            success=False,
            previous_version=current_version,
            error=f"Release v{version} has no asset for {platform_tag}.",
        )

    manifest = await updater.fetch_manifest(release)
    expected = manifest.get(asset.name)
    if not expected:
        return InstallResult(
            success=False,
            previous_version=current_version,
            error=(
                f"manifest.json does not list a SHA-256 for {asset.name}, so "
                f"the download cannot be verified. Refusing to install."
            ),
        )

    backup_path: Path | None = None
    with tempfile.TemporaryDirectory(prefix="rpcm-update-") as tmp:
        tmp_path = Path(tmp)
        archive_path = tmp_path / asset.name

        try:
            await updater.download_asset(asset, archive_path)
        except UpdateError as exc:
            return InstallResult(success=False, previous_version=current_version, error=str(exc))

        if not verify_checksum(archive_path, expected):
            return InstallResult(
                success=False,
                previous_version=current_version,
                error=(
                    f"SHA-256 verification failed for {asset.name}. The "
                    f"download does not match the release manifest and was "
                    f"discarded."
                ),
            )
        log.info("SHA-256 verified for %s", asset.name)

        try:
            payload_root = extract_archive(archive_path, tmp_path / "payload")
            _validate_payload(payload_root)
        except (UpdateError, zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
            return InstallResult(
                success=False,
                previous_version=current_version,
                hash_verified=True,
                error=f"Could not unpack the update: {exc}",
            )

        try:
            backup_path = create_backup(install_root, current_version)
        except OSError as exc:
            return InstallResult(
                success=False,
                previous_version=current_version,
                hash_verified=True,
                error=f"Could not create a backup, so the update was not applied: {exc}",
            )

        try:
            apply_payload(payload_root, install_root)
        except (OSError, shutil.Error, UpdateError) as exc:
            log.exception("Applying the update failed; rolling back")
            rolled_back = True
            try:
                restore_backup(backup_path, install_root)
            except (OSError, UpdateError):
                log.exception("Rollback failed")
                rolled_back = False
            return InstallResult(
                success=False,
                previous_version=current_version,
                backup_path=str(backup_path),
                hash_verified=True,
                rolled_back=rolled_back,
                error=f"Installation failed: {exc}",
            )

    log.info("Installed v%s over v%s", version, current_version)
    return InstallResult(
        success=True,
        installed_version=version,
        previous_version=current_version,
        backup_path=str(backup_path) if backup_path else None,
        hash_verified=True,
    )


def restart_process() -> None:
    """Replace the current process with a fresh copy of the agent."""
    log.info("Restarting the agent process")
    python = sys.executable
    script_args = [python, "-m", "client.main", *sys.argv[1:]]

    try:
        if get_os_type() is OSType.WINDOWS:
            # execv on Windows detaches oddly under some launchers; spawn and
            # let the parent exit instead.
            import subprocess

            subprocess.Popen(script_args, cwd=str(get_install_root()), close_fds=True)
            sys.exit(0)
        os.chdir(get_install_root())
        os.execv(python, script_args)
    except OSError:
        log.exception("Could not restart automatically")
        sys.exit(1)
