"""Update verification, archive safety, backup and rollback."""

from __future__ import annotations

import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from shared.crypto import sha256_file
from updater.github import GitHubUpdater, Release, ReleaseAsset, UpdateError
from updater.installer import (
    _validate_payload,
    apply_payload,
    create_backup,
    extract_archive,
    restore_backup,
    verify_checksum,
)


def _make_payload(root: Path, version: str) -> Path:
    payload = root / f"RemotePC-{version}"
    (payload / "client").mkdir(parents=True)
    (payload / "shared").mkdir()
    (payload / "client" / "__init__.py").write_text(f'__version__ = "{version}"')
    (payload / "shared" / "util.py").write_text("# shared\n")
    return payload


def _zip_payload(payload: Path, archive: Path) -> Path:
    with zipfile.ZipFile(archive, "w") as zf:
        for item in payload.rglob("*"):
            if item.is_file():
                zf.write(item, item.relative_to(payload.parent))
    return archive


class TestRepositoryValidation:
    @pytest.mark.parametrize("repo", ["owner/name", "my-org/my.repo", "a_b/c-d.e"])
    def test_valid_repositories(self, repo):
        assert GitHubUpdater(repo, "1.0.0").repository == repo

    @pytest.mark.parametrize(
        "repo",
        [
            "",
            "noslash",
            "too/many/parts",
            "owner/name; rm -rf x",
            "../../etc/passwd",
            "https://evil.example/owner/name",
            "owner/name?query=1",
        ],
    )
    def test_invalid_repositories_are_refused(self, repo):
        with pytest.raises(UpdateError, match="Invalid GitHub repository"):
            GitHubUpdater(repo, "1.0.0")

    def test_surrounding_slashes_are_trimmed(self):
        assert GitHubUpdater("/owner/name/", "1.0.0").repository == "owner/name"


class TestChecksum:
    def test_matching_checksum_passes(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"payload")
        assert verify_checksum(target, sha256_file(target))

    def test_case_insensitive(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"payload")
        assert verify_checksum(target, sha256_file(target).upper())

    def test_mismatched_checksum_fails(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"payload")
        assert not verify_checksum(target, "0" * 64)

    def test_single_bit_change_is_detected(self, tmp_path):
        target = tmp_path / "f.bin"
        target.write_bytes(b"payload")
        expected = sha256_file(target)
        target.write_bytes(b"payloae")
        assert not verify_checksum(target, expected)


class TestArchiveExtraction:
    def test_extracts_zip(self, tmp_path):
        payload = _make_payload(tmp_path / "src", "1.1.0")
        archive = _zip_payload(payload, tmp_path / "a.zip")
        root = extract_archive(archive, tmp_path / "out")
        assert (root / "client" / "__init__.py").exists()

    def test_extracts_tar_gz(self, tmp_path):
        payload = _make_payload(tmp_path / "src", "1.1.0")
        archive = tmp_path / "a.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(payload, arcname=payload.name)
        root = extract_archive(archive, tmp_path / "out")
        assert (root / "shared" / "util.py").exists()

    def test_unsupported_archive_type(self, tmp_path):
        archive = tmp_path / "a.rar"
        archive.write_bytes(b"not an archive")
        with pytest.raises(UpdateError, match="Unsupported archive type"):
            extract_archive(archive, tmp_path / "out")

    def test_zip_slip_is_blocked(self, tmp_path):
        archive = tmp_path / "evil.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("../../escaped.txt", "pwned")
        with pytest.raises(UpdateError, match="escapes the extraction directory"):
            extract_archive(archive, tmp_path / "out")
        assert not (tmp_path.parent / "escaped.txt").exists()

    def test_absolute_path_in_zip_is_blocked(self, tmp_path):
        archive = tmp_path / "evil.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("/tmp/escaped_abs.txt", "pwned")
        with pytest.raises(UpdateError, match="escapes the extraction directory"):
            extract_archive(archive, tmp_path / "out")

    def test_tar_traversal_is_blocked(self, tmp_path):
        archive = tmp_path / "evil.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("../escaped.txt")
            data = b"pwned"
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        with pytest.raises(UpdateError, match="escapes the extraction directory"):
            extract_archive(archive, tmp_path / "out")

    def test_tar_symlink_escape_is_blocked(self, tmp_path):
        archive = tmp_path / "evil.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "../../../../etc/passwd"
            tf.addfile(info)
        with pytest.raises(UpdateError, match="escapes the extraction directory"):
            extract_archive(archive, tmp_path / "out")


class TestPayloadValidation:
    def test_valid_payload_passes(self, tmp_path):
        _validate_payload(_make_payload(tmp_path, "1.0.0"))

    def test_payload_missing_directories_is_refused(self, tmp_path):
        bogus = tmp_path / "bogus"
        (bogus / "unrelated").mkdir(parents=True)
        with pytest.raises(UpdateError, match="missing expected directories"):
            _validate_payload(bogus)

    def test_empty_payload_is_refused(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(UpdateError):
            _validate_payload(empty)


class TestBackupAndRollback:
    @pytest.fixture
    def install(self, tmp_path) -> Path:
        root = tmp_path / "install"
        (root / "client").mkdir(parents=True)
        (root / "shared").mkdir()
        (root / "client" / "__init__.py").write_text('__version__ = "1.0.0"')
        (root / "keepme.txt").write_text("original")
        return root

    def test_backup_copies_tree(self, install, tmp_path, monkeypatch):
        monkeypatch.setattr("updater.installer.get_backup_dir", lambda: tmp_path / "backups")
        backup = create_backup(install, "1.0.0")
        assert (backup / "client" / "__init__.py").exists()
        assert (backup / "keepme.txt").read_text() == "original"

    def test_backup_excludes_heavy_directories(self, install, tmp_path, monkeypatch):
        monkeypatch.setattr("updater.installer.get_backup_dir", lambda: tmp_path / "backups")
        (install / ".venv").mkdir()
        (install / ".venv" / "big").write_text("x" * 1000)
        (install / "__pycache__").mkdir()
        backup = create_backup(install, "1.0.0")
        assert not (backup / ".venv").exists()
        assert not (backup / "__pycache__").exists()

    def test_apply_payload_replaces_code(self, install, tmp_path):
        payload = _make_payload(tmp_path / "new", "2.0.0")
        apply_payload(payload, install)
        assert "2.0.0" in (install / "client" / "__init__.py").read_text()

    def test_apply_payload_preserves_config(self, install, tmp_path):
        (install / "config").mkdir()
        (install / "config" / "local.yaml").write_text("keep: true")
        payload = _make_payload(tmp_path / "new", "2.0.0")
        (payload / "config").mkdir()
        (payload / "config" / "local.yaml").write_text("overwritten: true")
        apply_payload(payload, install)
        assert (install / "config" / "local.yaml").read_text() == "keep: true"

    def test_rollback_restores_previous_version(self, install, tmp_path, monkeypatch):
        monkeypatch.setattr("updater.installer.get_backup_dir", lambda: tmp_path / "backups")
        backup = create_backup(install, "1.0.0")
        payload = _make_payload(tmp_path / "new", "2.0.0")
        apply_payload(payload, install)
        assert "2.0.0" in (install / "client" / "__init__.py").read_text()

        restore_backup(backup, install)
        assert "1.0.0" in (install / "client" / "__init__.py").read_text()
        assert (install / "keepme.txt").read_text() == "original"

    def test_rollback_from_missing_backup_raises(self, install, tmp_path):
        with pytest.raises(UpdateError, match="Backup directory is missing"):
            restore_backup(tmp_path / "nonexistent", install)

    def test_rollback_removes_files_added_by_the_update(self, install, tmp_path, monkeypatch):
        monkeypatch.setattr("updater.installer.get_backup_dir", lambda: tmp_path / "backups")
        backup = create_backup(install, "1.0.0")
        (install / "added_by_update.txt").write_text("should disappear")
        restore_backup(backup, install)
        assert not (install / "added_by_update.txt").exists()


class TestReleaseSelection:
    def _release(self, version, assets, prerelease=False) -> Release:
        return Release(
            version=version,
            tag=f"v{version}",
            name=version,
            body="notes",
            prerelease=prerelease,
            assets=[
                ReleaseAsset(name=a, download_url=f"https://x/{a}", size=1, content_type="")
                for a in assets
            ],
        )

    def test_finds_platform_asset(self):
        release = self._release(
            "1.0.0",
            ["app-windows-x64.zip", "app-macos-arm64.tar.gz", "app-macos-x64.tar.gz"],
        )
        assert release.find_asset("macos-arm64").name == "app-macos-arm64.tar.gz"
        assert release.find_asset("windows-x64").name == "app-windows-x64.zip"

    def test_missing_platform_asset_returns_none(self):
        release = self._release("1.0.0", ["app-windows-x64.zip"])
        assert release.find_asset("macos-arm64") is None

    def test_manifest_asset_is_found(self):
        release = self._release("1.0.0", ["app-macos-arm64.tar.gz", "manifest.json"])
        assert release.manifest_asset().name == "manifest.json"

    def test_missing_manifest_returns_none(self):
        assert self._release("1.0.0", ["app-macos-arm64.tar.gz"]).manifest_asset() is None


class TestManifestParsing:
    def test_valid_manifest_shape(self):
        manifest = {"version": "1.0.0", "sha256": {"a.zip": "ab" * 32}}
        assert json.loads(json.dumps(manifest))["sha256"]["a.zip"] == "ab" * 32
