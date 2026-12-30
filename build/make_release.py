"""Build a release archive and its SHA-256 manifest.

    python build/make_release.py --version 1.2.0 --platform macos-arm64

The manifest is what the updater verifies downloads against, so it is
produced here alongside the archive and published with it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# Everything a machine needs at runtime, and nothing else. "bot" is included
# so one machine can host the Discord bot and an agent together (run_service);
# agent-only machines simply never start the bot half.
INCLUDE_DIRS = ["bot", "client", "shared", "updater", "installer"]
INCLUDE_FILES = [
    "run_service.py",
    "requirements.txt",
    "requirements-media.txt",
    "README.md",
    "LICENSE",
]
EXCLUDE_PATTERNS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    ".git",
    ".DS_Store",
    "logs",
    "backups",
    "config.yaml",
}

VALID_PLATFORMS = {"windows-x64", "macos-x64", "macos-arm64", "linux-x64"}


def _should_include(path: Path) -> bool:
    return not any(part in EXCLUDE_PATTERNS for part in path.parts)


def collect_files() -> list[tuple[Path, Path]]:
    """Return (absolute_source, archive_relative) pairs."""
    collected: list[tuple[Path, Path]] = []

    for directory in INCLUDE_DIRS:
        source_dir = PROJECT_ROOT / directory
        if not source_dir.is_dir():
            continue
        for item in sorted(source_dir.rglob("*")):
            if not item.is_file():
                continue
            relative = item.relative_to(PROJECT_ROOT)
            if not _should_include(relative):
                continue
            if item.suffix in (".pyc", ".pyo"):
                continue
            collected.append((item, relative))

    for name in INCLUDE_FILES:
        candidate = PROJECT_ROOT / name
        if candidate.is_file():
            collected.append((candidate, Path(name)))

    return collected


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def build_archive(version: str, platform_tag: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"mc-manager-server-{version}-{platform_tag}"
    top_level = f"mc-manager-server-{version}"
    files = collect_files()

    if not files:
        raise SystemExit("No files were collected; is the project layout intact?")

    # Windows gets a zip because it unpacks natively; the rest get tar.gz.
    if platform_tag.startswith("windows"):
        archive_path = output_dir / f"{stem}.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for source, relative in files:
                zf.write(source, Path(top_level) / relative)
    else:
        archive_path = output_dir / f"{stem}.tar.gz"
        with tarfile.open(archive_path, "w:gz") as tf:
            for source, relative in files:
                tf.add(source, arcname=str(Path(top_level) / relative))

    print(
        f"Built {archive_path.name} from {len(files)} files ({archive_path.stat().st_size:,} bytes)"
    )
    return archive_path


def write_manifest(version: str, archives: list[Path], output_dir: Path) -> Path:
    manifest_path = output_dir / "manifest.json"

    existing: dict = {}
    if manifest_path.exists():
        # Each platform job appends its own entry to a shared manifest.
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}

    checksums = dict(existing.get("sha256", {}))
    for archive in archives:
        checksums[archive.name] = sha256(archive)

    manifest = {
        "version": version,
        "generated_at": datetime.now(UTC).isoformat(),
        "algorithm": "sha256",
        "sha256": checksums,
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    print(f"\nmanifest.json now lists {len(checksums)} artifact(s):")
    for name, digest in sorted(checksums.items()):
        print(f"  {digest}  {name}")
    return manifest_path


def sync_version(version: str) -> None:
    """Write the release version into the client and bot sources."""
    base = version.split("-")[0].split("+")[0]

    client_init = PROJECT_ROOT / "client" / "__init__.py"
    client_init.write_text(
        f'"""Remote PC Manager client agent."""\n\n__version__ = "{base}"\n',
        encoding="utf-8",
    )

    bot_module = PROJECT_ROOT / "bot" / "bot.py"
    if bot_module.exists():
        text = bot_module.read_text(encoding="utf-8")
        import re

        text = re.sub(
            r'^APP_VERSION = "[^"]*"$',
            f'APP_VERSION = "{base}"',
            text,
            count=1,
            flags=re.MULTILINE,
        )
        bot_module.write_text(text, encoding="utf-8")

    print(f"Version set to {base} in client/__init__.py and bot/bot.py")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Release version, e.g. 1.2.0")
    parser.add_argument(
        "--platform",
        required=True,
        help=f"Platform tag: {', '.join(sorted(VALID_PLATFORMS))}",
    )
    parser.add_argument("--output", default="dist", help="Output directory")
    parser.add_argument(
        "--no-version-sync",
        action="store_true",
        help="Do not rewrite the version in the sources",
    )
    args = parser.parse_args()

    if args.platform not in VALID_PLATFORMS:
        parser.error(
            f"Unknown platform {args.platform!r}. "
            f"Choose one of: {', '.join(sorted(VALID_PLATFORMS))}"
        )

    output_dir = PROJECT_ROOT / args.output

    if not args.no_version_sync:
        sync_version(args.version)

    archive = build_archive(args.version, args.platform, output_dir)
    write_manifest(args.version, [archive], output_dir)

    print(f"\nArtifacts are in {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
