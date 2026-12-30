"""File and directory operations."""

from __future__ import annotations

import logging
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("client.files")

MAX_LISTING_ENTRIES = 500
MAX_READ_BYTES = 2 * 1024 * 1024
TEXT_SAMPLE_BYTES = 8192


class FileOperationError(RuntimeError):
    pass


def resolve_path(raw: str, must_exist: bool = True) -> Path:
    """Expand and resolve a user-supplied path."""
    if not raw or not raw.strip():
        raise FileOperationError("A path is required.")
    try:
        path = Path(os.path.expandvars(raw.strip())).expanduser()
        if not path.is_absolute():
            # Resolve relative paths against the user's home directory, not the
            # agent's working directory. People expect "Downloads" or
            # "Documents" to mean the ones in their home folder, not ones under
            # wherever the agent process happens to run.
            path = Path.home() / path
        resolved = path.resolve()
    except (OSError, RuntimeError) as exc:
        raise FileOperationError(f"Invalid path {raw!r}: {exc}") from exc

    if must_exist and not resolved.exists():
        raise FileOperationError(f"Path does not exist: {resolved}")
    return resolved


def _modified_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except OSError:
        return ""


def list_directory(raw_path: str = "~", show_hidden: bool = False) -> dict:
    path = resolve_path(raw_path)
    if not path.is_dir():
        raise FileOperationError(f"Not a directory: {path}")

    entries = []
    total = 0
    try:
        with os.scandir(path) as scanner:
            for entry in scanner:
                if not show_hidden and entry.name.startswith("."):
                    continue
                total += 1
                if len(entries) >= MAX_LISTING_ENTRIES:
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                    entries.append(
                        {
                            "name": entry.name,
                            "is_dir": entry.is_dir(follow_symlinks=False),
                            "is_symlink": entry.is_symlink(),
                            "size": stat.st_size,
                            "modified": datetime.fromtimestamp(stat.st_mtime, tz=UTC).strftime(
                                "%Y-%m-%d %H:%M"
                            ),
                        }
                    )
                except OSError:
                    entries.append(
                        {
                            "name": entry.name,
                            "is_dir": False,
                            "is_symlink": False,
                            "size": 0,
                            "modified": "",
                        }
                    )
    except PermissionError as exc:
        raise FileOperationError(
            f"Permission denied reading {path}. On macOS the agent may also "
            f"need Full Disk Access for this location."
        ) from exc

    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))

    return {
        "resolved_path": str(path),
        "entries": entries,
        "total_count": total,
        "truncated": total > len(entries),
    }


def create_folder(raw_path: str, parents: bool = True) -> dict:
    if not raw_path or not raw_path.strip():
        raise FileOperationError("A path is required.")
    path = resolve_path(raw_path, must_exist=False)
    if path.exists():
        raise FileOperationError(f"Path already exists: {path}")
    try:
        path.mkdir(parents=parents, exist_ok=False)
    except FileNotFoundError as exc:
        raise FileOperationError(
            f"The parent directory of {path} does not exist. Pass parents:True to create it."
        ) from exc
    except PermissionError as exc:
        raise FileOperationError(f"Permission denied creating {path}") from exc
    except OSError as exc:
        raise FileOperationError(f"Could not create {path}: {exc}") from exc

    return {"resolved_path": str(path), "created": True}


def delete_path(raw_path: str, recursive: bool = False) -> dict:
    path = resolve_path(raw_path)

    # Refuse paths whose loss would break the machine or the user account.
    _guard_critical_path(path)

    removed = 0
    try:
        if path.is_dir() and not path.is_symlink():
            if recursive:
                removed = sum(1 for _ in path.rglob("*")) + 1
                shutil.rmtree(path)
            else:
                try:
                    path.rmdir()
                    removed = 1
                except OSError as exc:
                    raise FileOperationError(
                        f"Directory is not empty: {path}. "
                        f"Pass recursive:True to delete it and its contents."
                    ) from exc
        else:
            path.unlink()
            removed = 1
    except FileOperationError:
        raise
    except PermissionError as exc:
        raise FileOperationError(f"Permission denied deleting {path}") from exc
    except OSError as exc:
        raise FileOperationError(f"Could not delete {path}: {exc}") from exc

    return {"resolved_path": str(path), "removed_count": removed}


# Deleting any of these would break the operating system or the account.
# Both the literal and the symlink-resolved form are listed, because on macOS
# /etc, /var and /tmp are symlinks into /private.
_CRITICAL_PATHS = {
    "/",
    "/System",
    "/Library",
    "/usr",
    "/usr/bin",
    "/usr/local",
    "/bin",
    "/sbin",
    "/etc",
    "/var",
    "/tmp",
    "/opt",
    "/dev",
    "/Applications",
    "/private",
    "/private/etc",
    "/private/var",
    "/private/tmp",
    "/Users",
    "/Volumes",
    "/home",
    "/root",
    "/boot",
    "/proc",
    "/sys",
    "C:\\",
    "C:\\Windows",
    "C:\\Windows\\System32",
    "C:\\Program Files",
    "C:\\Program Files (x86)",
    "C:\\Users",
    "C:\\ProgramData",
}


def _guard_critical_path(path: Path) -> None:
    """Refuse deletion of paths that would break the OS or the user account."""
    resolved = path.resolve()

    if resolved == Path(resolved.anchor):
        raise FileOperationError(
            "Refusing to delete a filesystem root. Run this physically at the "
            "machine if you truly intend it."
        )

    # Check the path as given and as resolved: a symlink such as /etc must be
    # refused both by its own name and by its /private/etc target.
    candidates = {str(resolved), str(path)}
    try:
        candidates.add(str(Path(os.path.abspath(os.path.expanduser(str(path))))))
    except (OSError, ValueError):
        pass

    for candidate in candidates:
        normalised = candidate.rstrip("/\\") or "/"
        if normalised in _CRITICAL_PATHS or candidate in _CRITICAL_PATHS:
            raise FileOperationError(f"Refusing to delete the protected system path {candidate}.")

    for home in {Path.home().resolve(), Path.home()}:
        if resolved == home or path == home:
            raise FileOperationError("Refusing to delete the entire home directory.")

    # Refuse the top level of the user's own library and system folders too.
    home = Path.home().resolve()
    for name in ("Library", "Desktop", "Documents", "Downloads"):
        if resolved == home / name:
            raise FileOperationError(
                f"Refusing to delete the whole {name} folder. Delete its "
                f"contents individually if that is really intended."
            )


def move_path(raw_source: str, raw_destination: str, overwrite: bool = False) -> dict:
    source = resolve_path(raw_source)
    destination = resolve_path(raw_destination, must_exist=False)

    # Moving into an existing directory keeps the original file name.
    if destination.is_dir():
        destination = destination / source.name

    if destination.exists():
        if not overwrite:
            raise FileOperationError(
                f"Destination already exists: {destination}. Pass overwrite:True to replace it."
            )
        _remove_existing(destination)

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.move(str(source), str(destination))
    except (OSError, shutil.Error) as exc:
        raise FileOperationError(f"Could not move {source}: {exc}") from exc

    return {"source": str(source), "destination": str(destination)}


def copy_path(raw_source: str, raw_destination: str, overwrite: bool = False) -> dict:
    source = resolve_path(raw_source)
    destination = resolve_path(raw_destination, must_exist=False)

    if destination.is_dir() and source.is_file():
        destination = destination / source.name

    if destination.exists():
        if not overwrite:
            raise FileOperationError(
                f"Destination already exists: {destination}. Pass overwrite:True to replace it."
            )
        _remove_existing(destination)

    if destination.is_relative_to(source) and source.is_dir():
        raise FileOperationError(
            "Refusing to copy a directory into itself, which would recurse until the disk filled."
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        if source.is_dir():
            shutil.copytree(source, destination)
            size = _directory_size(destination)[0]
        else:
            shutil.copy2(source, destination)
            size = destination.stat().st_size
    except (OSError, shutil.Error) as exc:
        raise FileOperationError(f"Could not copy {source}: {exc}") from exc

    return {"source": str(source), "destination": str(destination), "size": size}


def _remove_existing(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def read_text_file(raw_path: str, max_lines: int = 500) -> dict:
    path = resolve_path(raw_path)
    if path.is_dir():
        raise FileOperationError(f"{path} is a directory, not a file.")

    size = path.stat().st_size
    if size > MAX_READ_BYTES:
        raise FileOperationError(
            f"File is {size:,} bytes; the limit for /read_file is "
            f"{MAX_READ_BYTES:,}. Use /terminal with head or tail instead."
        )

    if _looks_binary(path):
        raise FileOperationError(
            f"{path.name} appears to be a binary file. Only text files can be "
            f"read with this command."
        )

    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = []
            truncated = False
            for line in f:
                if len(lines) >= max_lines:
                    # Iterating the file fills a read-ahead buffer, so probing
                    # with readline() here would wrongly report end-of-file.
                    truncated = True
                    break
                lines.append(line.rstrip("\n"))
    except PermissionError as exc:
        raise FileOperationError(
            f"Permission denied reading {path}. On macOS the agent may need "
            f"Full Disk Access for this location."
        ) from exc
    except OSError as exc:
        raise FileOperationError(f"Could not read {path}: {exc}") from exc

    return {
        "resolved_path": str(path),
        "filename": path.name,
        "content": "\n".join(lines),
        "line_count": len(lines),
        "size": size,
        "truncated": truncated,
    }


def _looks_binary(path: Path) -> bool:
    """A NUL byte in the first few KB is a reliable binary marker."""
    try:
        with open(path, "rb") as f:
            return b"\x00" in f.read(TEXT_SAMPLE_BYTES)
    except OSError:
        return False


def path_size(raw_path: str) -> dict:
    path = resolve_path(raw_path)

    if path.is_dir():
        size, file_count, dir_count = _directory_size(path)
        return {
            "resolved_path": str(path),
            "is_dir": True,
            "size": size,
            "file_count": file_count,
            "dir_count": dir_count,
            "modified": _modified_iso(path),
        }

    return {
        "resolved_path": str(path),
        "is_dir": False,
        "size": path.stat().st_size,
        "modified": _modified_iso(path),
    }


def _directory_size(path: Path) -> tuple[int, int, int]:
    total = 0
    files = 0
    directories = 0
    for root, dirnames, filenames in os.walk(path, onerror=lambda _: None):
        directories += len(dirnames)
        for name in filenames:
            files += 1
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                continue
    return total, files, directories
