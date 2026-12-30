"""Verify that release archives match their manifest and unpack correctly.

    python build/verify_release.py dist

Run in CI before publishing so a broken artifact never reaches a release.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

REQUIRED_PAYLOAD_DIRS = ["client", "shared", "updater"]
REQUIRED_PAYLOAD_FILES = ["client/main.py", "shared/protocol.py", "requirements.txt"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def verify(dist_dir: Path) -> int:
    failures: list[str] = []

    manifest_path = dist_dir / "manifest.json"
    if not manifest_path.exists():
        print(f"FAIL: no manifest.json in {dist_dir}")
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checksums = manifest.get("sha256", {})
    if not checksums:
        print("FAIL: manifest.json lists no checksums")
        return 1

    archives = sorted([p for p in dist_dir.iterdir() if p.suffix in (".zip", ".gz")])
    if not archives:
        print(f"FAIL: no archives found in {dist_dir}")
        return 1

    print(f"Verifying {len(archives)} archive(s) against manifest.json\n")

    for archive in archives:
        print(f"  {archive.name}")

        expected = checksums.get(archive.name)
        if not expected:
            failures.append(f"{archive.name}: missing from the manifest")
            print("    MISSING from manifest")
            continue

        actual = sha256(archive)
        if actual != expected:
            failures.append(f"{archive.name}: checksum mismatch")
            print(f"    CHECKSUM MISMATCH\n      expected {expected}\n      actual   {actual}")
            continue
        print(f"    sha256 ok ({actual[:16]}...)")

        # Unpack into a temporary directory and confirm the payload is usable.
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            try:
                if archive.suffix == ".zip":
                    with zipfile.ZipFile(archive) as zf:
                        zf.extractall(target)
                else:
                    with tarfile.open(archive, "r:gz") as tf:
                        tf.extractall(target, filter="data")
            except (zipfile.BadZipFile, tarfile.TarError, OSError) as exc:
                failures.append(f"{archive.name}: cannot unpack ({exc})")
                print(f"    CANNOT UNPACK: {exc}")
                continue

            roots = [p for p in target.iterdir() if p.is_dir()]
            if len(roots) != 1:
                failures.append(
                    f"{archive.name}: expected one top-level directory, found {len(roots)}"
                )
                print(f"    BAD LAYOUT: {len(roots)} top-level directories")
                continue
            root = roots[0]

            missing_dirs = [d for d in REQUIRED_PAYLOAD_DIRS if not (root / d).is_dir()]
            missing_files = [f for f in REQUIRED_PAYLOAD_FILES if not (root / f).is_file()]
            if missing_dirs or missing_files:
                detail = ", ".join(missing_dirs + missing_files)
                failures.append(f"{archive.name}: missing {detail}")
                print(f"    MISSING FROM PAYLOAD: {detail}")
                continue

            py_files = list(root.rglob("*.py"))
            print(f"    payload ok ({len(py_files)} Python files)")

            # A syntax error here would ship a release that cannot start.
            import py_compile

            for py_file in py_files:
                try:
                    py_compile.compile(str(py_file), doraise=True, quiet=2)
                except py_compile.PyCompileError as exc:
                    failures.append(f"{archive.name}: {py_file.name} fails to compile")
                    print(f"    SYNTAX ERROR in {py_file.relative_to(root)}: {exc}")

    print()
    if failures:
        print(f"FAILED with {len(failures)} problem(s):")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print("All archives verified.")
    return 0


def main() -> int:
    dist_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
    if not dist_dir.is_dir():
        print(f"FAIL: {dist_dir} is not a directory")
        return 1
    return verify(dist_dir)


if __name__ == "__main__":
    sys.exit(main())
