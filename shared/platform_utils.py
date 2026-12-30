"""Operating system and architecture detection."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from enum import Enum


class OSType(str, Enum):
    WINDOWS = "Windows"
    MACOS = "macOS"
    LINUX = "Linux"
    UNKNOWN = "Unknown"


class Architecture(str, Enum):
    X64 = "x64"
    ARM64 = "arm64"
    X86 = "x86"
    UNKNOWN = "unknown"


def get_os_type() -> OSType:
    system = platform.system()
    if system == "Windows":
        return OSType.WINDOWS
    if system == "Darwin":
        return OSType.MACOS
    if system == "Linux":
        return OSType.LINUX
    return OSType.UNKNOWN


def get_architecture() -> Architecture:
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        return Architecture.X64
    if machine in ("arm64", "aarch64"):
        return Architecture.ARM64
    if machine in ("i386", "i686", "x86"):
        return Architecture.X86
    return Architecture.UNKNOWN


def is_apple_silicon() -> bool:
    return get_os_type() is OSType.MACOS and get_architecture() is Architecture.ARM64


def is_rosetta() -> bool:
    """True if a native-ARM Mac is running this process under Rosetta 2."""
    if get_os_type() is not OSType.MACOS:
        return False
    try:
        result = subprocess.run(
            ["sysctl", "-n", "sysctl.proc_translated"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() == "1"
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return False


def get_os_version() -> str:
    os_type = get_os_type()
    if os_type is OSType.WINDOWS:
        release = platform.release()
        version = platform.version()
        # Windows 11 reports release "10" with build >= 22000.
        try:
            build = int(version.split(".")[-1])
            if release == "10" and build >= 22000:
                return f"11 (build {build})"
            return f"{release} (build {build})"
        except (ValueError, IndexError):
            return f"{release} ({version})"
    if os_type is OSType.MACOS:
        return platform.mac_ver()[0] or platform.release()
    return platform.release()


def get_platform_tag() -> str:
    """Release-asset tag, e.g. 'windows-x64', 'macos-arm64'."""
    os_type = get_os_type()
    arch = get_architecture()
    prefix = {
        OSType.WINDOWS: "windows",
        OSType.MACOS: "macos",
        OSType.LINUX: "linux",
    }.get(os_type, "unknown")
    return f"{prefix}-{arch.value}"


def get_default_shell() -> list[str]:
    """Shell invocation prefix for one-shot command execution."""
    if get_os_type() is OSType.WINDOWS:
        pwsh = shutil.which("pwsh")
        if pwsh:
            return [pwsh, "-NoProfile", "-NonInteractive", "-Command"]
        return [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
        ]
    zsh = shutil.which("zsh")
    if zsh:
        return [zsh, "-c"]
    return ["/bin/sh", "-c"]


def get_interactive_shell() -> list[str]:
    """Shell invocation for a long-lived interactive session."""
    if get_os_type() is OSType.WINDOWS:
        pwsh = shutil.which("pwsh")
        if pwsh:
            return [pwsh, "-NoProfile", "-NoLogo", "-NonInteractive", "-Command", "-"]
        return [
            "powershell.exe",
            "-NoProfile",
            "-NoLogo",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "-",
        ]
    zsh = shutil.which("zsh")
    if zsh:
        return [zsh, "-i"]
    return ["/bin/sh", "-i"]


def get_python_executable() -> str:
    return sys.executable or "python3"
