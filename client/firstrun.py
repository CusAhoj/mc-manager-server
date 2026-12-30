"""First-run permission setup.

Walks the person at the machine through every permission the agent needs,
triggering the real operating-system prompts and opening the exact settings
pane for anything still missing, then re-checking until it is granted.

No permission can be granted from code: macOS TCC and the Windows privacy
settings exist precisely to stop that, and working around them is out of
scope for this project. What this module does is make granting them as short
a path as possible, and refuse to pretend a capability works when it does not.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from shared.config import get_config_dir
from shared.platform_utils import OSType, get_os_type

log = logging.getLogger("client.firstrun")

FIRST_RUN_MARKER = "first_run_completed"

# Deep links straight to the relevant settings pane.
_MACOS_PANES = {
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "camera": "x-apple.systempreferences:com.apple.preference.security?Privacy_Camera",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "disk": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
}
_WINDOWS_PANES = {
    "camera": "ms-settings:privacy-webcam",
    "microphone": "ms-settings:privacy-microphone",
}


@dataclass
class PermissionCheck:
    key: str
    title: str
    why: str
    granted: bool = False
    optional: bool = False
    detail: str = ""
    instructions: list[str] = field(default_factory=list)


# -- probes ----------------------------------------------------------------


def _core_graphics():
    path = ctypes.util.find_library("CoreGraphics")
    if not path:
        return None
    with contextlib.suppress(OSError):
        return ctypes.cdll.LoadLibrary(path)
    return None


def check_screen_recording() -> tuple[bool, str]:
    """True if screen capture is permitted. Never prompts."""
    if get_os_type() is not OSType.MACOS:
        return True, "No permission is required on this platform."

    library = _core_graphics()
    if library is None:
        return True, "Could not load CoreGraphics; assuming it is allowed."

    preflight = getattr(library, "CGPreflightScreenCaptureAccess", None)
    if preflight is None:
        return True, "This macOS version has no screen-capture permission API."

    preflight.restype = ctypes.c_bool
    granted = bool(preflight())
    return granted, (
        "Screen Recording is granted."
        if granted
        else "Screen Recording is NOT granted; /screen would return only the wallpaper."
    )


def request_screen_recording() -> bool:
    """Ask macOS to show its Screen Recording prompt. Shows it only once."""
    if get_os_type() is not OSType.MACOS:
        return True

    library = _core_graphics()
    if library is None:
        return False

    request = getattr(library, "CGRequestScreenCaptureAccess", None)
    if request is None:
        return False

    request.restype = ctypes.c_bool
    return bool(request())


def check_camera() -> tuple[bool, str]:
    """Probe the camera. This triggers the OS prompt the first time."""
    try:
        import cv2
    except ImportError:
        return False, (
            "OpenCV is not installed, so /camera cannot work. "
            "Install it with: pip install -r requirements-media.txt"
        )

    capture = None
    try:
        capture = cv2.VideoCapture(0)
        if not capture.isOpened():
            return False, (
                "No camera could be opened. Either permission is missing, "
                "another application is using it, or there is no camera."
            )
        ok, _ = capture.read()
        if not ok:
            return False, "The camera opened but returned no frame."
        return True, "The camera is accessible."
    except Exception as exc:  # noqa: BLE001 - probing must never crash setup
        return False, f"Camera probe failed: {exc}"
    finally:
        if capture is not None:
            with contextlib.suppress(Exception):
                capture.release()


def check_microphone() -> tuple[bool, str]:
    """Probe the microphone. This triggers the OS prompt the first time."""
    try:
        import sounddevice as sd
    except ImportError:
        return False, (
            "sounddevice is not installed, so /audio cannot work. "
            "Install it with: pip install -r requirements-media.txt"
        )

    try:
        inputs = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
        if not inputs:
            return False, "No input device was found."
        # A very short recording is enough to trigger the permission prompt.
        recording = sd.rec(256, samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        return recording is not None, f"The microphone is accessible ({inputs[0]['name']})."
    except Exception as exc:  # noqa: BLE001 - probing must never crash setup
        return False, f"Microphone probe failed: {exc}"


def check_full_disk_access() -> tuple[bool, str]:
    """Heuristic: can the agent read a TCC-protected location?"""
    if get_os_type() is not OSType.MACOS:
        return True, "No equivalent restriction on this platform."

    for candidate in (Path.home() / "Desktop", Path.home() / "Documents"):
        if not candidate.exists():
            continue
        try:
            list(candidate.iterdir())
            return True, f"{candidate.name} is readable."
        except PermissionError:
            return False, (
                f"{candidate.name} is not readable. Grant Full Disk Access if "
                f"you want to browse protected folders remotely."
            )
    return True, "No protected folder was available to test."


def check_media_libraries() -> tuple[bool, str]:
    from client.modules.media import media_available

    available = media_available()
    if all(available.values()):
        return True, "Camera and microphone libraries are installed."
    missing = [name for name, ok in available.items() if not ok]
    return False, (
        f"Missing support for: {', '.join(missing)}. "
        f"Install with: pip install -r requirements-media.txt"
    )


# -- settings panes --------------------------------------------------------


def open_settings_pane(key: str) -> bool:
    """Open the settings page for a permission."""
    os_type = get_os_type()
    try:
        if os_type is OSType.MACOS:
            url = _MACOS_PANES.get(key)
            if not url:
                return False
            subprocess.run(["open", url], capture_output=True, timeout=10, check=False)
            return True
        if os_type is OSType.WINDOWS:
            url = _WINDOWS_PANES.get(key)
            if not url:
                return False
            subprocess.run(
                ["cmd", "/c", "start", "", url],
                capture_output=True,
                timeout=10,
                check=False,
            )
            return True
    except (OSError, subprocess.SubprocessError):
        log.debug("Could not open the settings pane for %s", key, exc_info=True)
    return False


# -- the full sweep --------------------------------------------------------


def run_all_checks(probe_hardware: bool = True) -> list[PermissionCheck]:
    """Check every permission. Hardware probes trigger the OS prompts."""
    os_type = get_os_type()
    checks: list[PermissionCheck] = []

    granted, detail = check_screen_recording()
    screen = PermissionCheck(
        key="screen",
        title="Screen Recording",
        why="Required for /screen, /screens and /screen_monitor.",
        granted=granted,
        detail=detail,
    )
    if os_type is OSType.MACOS:
        screen.instructions = [
            "System Settings -> Privacy & Security -> Screen Recording",
            "Enable the entry for the program that runs the agent",
            "(Terminal if you start it by hand, Python if it runs at login)",
            "Then restart the agent: macOS only re-reads this at process start.",
        ]
    elif os_type is OSType.WINDOWS:
        screen.instructions = [
            "No permission is needed, but the agent must run in your",
            "interactive session. A Windows service runs in session 0 and",
            "cannot see the desktop, so use the Task Scheduler entry.",
        ]
    checks.append(screen)

    libs_ok, libs_detail = check_media_libraries()
    checks.append(
        PermissionCheck(
            key="media_libs",
            title="Camera and microphone libraries",
            why="Optional Python packages needed by /camera and /audio.",
            granted=libs_ok,
            optional=True,
            detail=libs_detail,
            instructions=["pip install -r requirements-media.txt"],
        )
    )

    if libs_ok and probe_hardware:
        granted, detail = check_camera()
        camera = PermissionCheck(
            key="camera",
            title="Camera",
            why="Required for /camera. Every capture also needs local approval.",
            granted=granted,
            optional=True,
            detail=detail,
        )
        camera.instructions = (
            ["System Settings -> Privacy & Security -> Camera"]
            if os_type is OSType.MACOS
            else ["Settings -> Privacy & security -> Camera", "Allow desktop apps"]
        )
        checks.append(camera)

        granted, detail = check_microphone()
        mic = PermissionCheck(
            key="microphone",
            title="Microphone",
            why="Required for /audio. Every recording also needs local approval.",
            granted=granted,
            optional=True,
            detail=detail,
        )
        mic.instructions = (
            ["System Settings -> Privacy & Security -> Microphone"]
            if os_type is OSType.MACOS
            else ["Settings -> Privacy & security -> Microphone", "Allow desktop apps"]
        )
        checks.append(mic)

    granted, detail = check_full_disk_access()
    disk = PermissionCheck(
        key="disk",
        title="Full Disk Access",
        why="Only needed to browse Desktop, Documents and similar remotely.",
        granted=granted,
        optional=True,
        detail=detail,
    )
    if os_type is OSType.MACOS:
        disk.instructions = ["System Settings -> Privacy & Security -> Full Disk Access"]
    checks.append(disk)

    return checks


def _print_report(checks: list[PermissionCheck]) -> None:
    for check in checks:
        if check.granted:
            marker = "[ OK ]"
        elif check.optional:
            marker = "[ -- ]"
        else:
            marker = "[FAIL]"
        tag = " (optional)" if check.optional and not check.granted else ""
        print(f"  {marker}  {check.title}{tag}")
        print(f"          {check.detail}")


def interactive_setup(force: bool = False) -> bool:
    """Guide the user through granting everything. Returns True when ready."""
    os_type = get_os_type()

    print()
    print("=" * 68)
    print("  Remote PC Manager - first-run permission setup")
    print("=" * 68)
    print()
    print("  Checking what this machine will let the agent do.")
    print("  Camera and microphone probes will make the operating system")
    print("  show its own permission prompts - approve them when they appear.")
    print()

    if os_type is OSType.MACOS:
        print("  Asking macOS for Screen Recording access...")
        request_screen_recording()
        time.sleep(1)

    checks = run_all_checks(probe_hardware=True)
    print()
    _print_report(checks)

    outstanding = [c for c in checks if not c.granted]
    if not outstanding:
        print("\n  Everything is granted. The agent has full functionality.\n")
        return True

    for check in outstanding:
        print()
        print("-" * 68)
        label = "Optional" if check.optional else "Required"
        print(f"  {label}: {check.title}")
        print(f"  {check.why}")
        print(f"  {check.detail}")
        if check.instructions:
            print()
            for line in check.instructions:
                print(f"    {line}")

        if check.key == "media_libs":
            print(
                "\n  Install the packages, then run this setup again:\n"
                "      python -m client.firstrun"
            )
            continue

        print()
        answer = input("  Open the settings page now? [Y/n]: ").strip().lower()
        if answer in ("", "y", "yes"):
            if open_settings_pane(check.key):
                print("  Opened. Grant the permission, then come back here.")
            else:
                print("  Could not open it automatically; follow the path above.")
            input("  Press Enter once you have granted it... ")

            recheck = {
                "screen": check_screen_recording,
                "camera": check_camera,
                "microphone": check_microphone,
                "disk": check_full_disk_access,
            }.get(check.key)
            if recheck:
                granted, detail = recheck()
                if granted:
                    print(f"  Confirmed: {detail}")
                else:
                    print(f"  Still not granted: {detail}")
                    if check.key == "screen" and os_type is OSType.MACOS:
                        print(
                            "  macOS applies Screen Recording only at process\n"
                            "  start, so restart the agent and check again with:\n"
                            "      python -m client.firstrun --check"
                        )

    print()
    print("=" * 68)
    final = run_all_checks(probe_hardware=False)
    _print_report(final)

    required_missing = [c for c in final if not c.granted and not c.optional]
    if required_missing:
        print(
            "\n  Some required permissions are still missing. The agent will\n"
            "  run, but the matching commands will report a clear error\n"
            "  rather than returning something useless.\n"
        )
        return False

    print("\n  Setup complete.\n")
    return True


def marker_path() -> Path:
    return get_config_dir() / FIRST_RUN_MARKER


def has_run_before() -> bool:
    return marker_path().exists()


def mark_completed() -> None:
    path = marker_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"Completed at {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Delete this file to run the permission setup again.\n",
        encoding="utf-8",
    )


def maybe_run_on_startup() -> None:
    """Run the setup once, the first time the agent starts interactively."""
    if has_run_before():
        return
    if not sys.stdin or not sys.stdin.isatty():
        # Running headless or as a LaunchAgent: log the gaps instead of
        # blocking startup on a prompt nobody can answer.
        checks = run_all_checks(probe_hardware=False)
        missing = [c.title for c in checks if not c.granted]
        if missing:
            log.warning(
                "First run with permissions still missing: %s. "
                "Run 'python -m client.firstrun' in a terminal to grant them.",
                ", ".join(missing),
            )
        mark_completed()
        return

    try:
        interactive_setup()
    except (KeyboardInterrupt, EOFError):
        print("\n  Skipped. Run it later with: python -m client.firstrun\n")
    mark_completed()


def main() -> int:
    args = set(sys.argv[1:])

    if "--help" in args or "-h" in args:
        print(__doc__)
        print(
            "Usage:\n"
            "  python -m client.firstrun            run the interactive setup\n"
            "  python -m client.firstrun --check    report status and exit\n"
            "  python -m client.firstrun --reset    forget that setup has run\n"
        )
        return 0

    if "--reset" in args:
        marker_path().unlink(missing_ok=True)
        print("The first-run marker was removed; setup will run again.")
        return 0

    if "--check" in args:
        print("\nPermission status\n")
        checks = run_all_checks(probe_hardware="--probe" in args)
        _print_report(checks)
        print()
        return 0 if all(c.granted or c.optional for c in checks) else 1

    ready = interactive_setup()
    mark_completed()
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
