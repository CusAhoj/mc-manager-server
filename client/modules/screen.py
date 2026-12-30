"""Screen capture.

macOS requires the Screen Recording permission (System Settings -> Privacy &
Security -> Screen Recording) for whichever binary runs the agent. Without it
macOS returns a desktop-wallpaper-only image rather than an error, so this
module detects that case and reports it instead of returning a useless capture.
"""

from __future__ import annotations

import io
import logging
import platform

from shared.platform_utils import OSType, get_os_type

log = logging.getLogger("client.screen")


class ScreenCaptureError(RuntimeError):
    pass


def _require_deps():
    try:
        import mss
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - import guard
        raise ScreenCaptureError(
            "Screen capture needs the 'mss' and 'Pillow' packages: pip install mss Pillow"
        ) from exc
    return mss, Image


def list_monitors() -> list[dict]:
    """Enumerate monitors. Index 0 is the combined virtual screen."""
    mss, _ = _require_deps()
    monitors = []
    with mss.mss() as sct:
        for index, monitor in enumerate(sct.monitors):
            monitors.append(
                {
                    "index": index,
                    "left": monitor["left"],
                    "top": monitor["top"],
                    "width": monitor["width"],
                    "height": monitor["height"],
                    "is_combined": index == 0,
                }
            )
    return monitors


def get_monitor(index: int) -> dict:
    monitors = list_monitors()
    for monitor in monitors:
        if monitor["index"] == index:
            return monitor
    raise ScreenCaptureError(
        f"Monitor {index} does not exist. Available: {', '.join(str(m['index']) for m in monitors)}"
    )


def capture(monitor: int = 0, quality: int = 80, max_dimension: int = 2560) -> tuple[bytes, dict]:
    """Capture a monitor as JPEG bytes plus metadata.

    Large screens are downscaled to max_dimension so the result stays inside
    Discord's 10 MB attachment limit for a standard (non-boosted) server.
    """
    mss, Image = _require_deps()
    _check_macos_permission()

    with mss.mss() as sct:
        available = len(sct.monitors)
        if monitor < 0 or monitor >= available:
            raise ScreenCaptureError(
                f"Monitor {monitor} does not exist; this device has "
                f"{available - 1} monitor(s) (valid indices 0-{available - 1})"
            )
        target = sct.monitors[monitor]
        raw = sct.grab(target)

    image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    original_size = image.size

    if max(image.size) > max_dimension:
        ratio = max_dimension / max(image.size)
        new_size = (int(image.width * ratio), int(image.height * ratio))
        image = image.resize(new_size, Image.Resampling.LANCZOS)

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=max(1, min(95, quality)), optimize=True)
    data = buffer.getvalue()

    return data, {
        "monitor": monitor,
        "width": original_size[0],
        "height": original_size[1],
        "encoded_width": image.width,
        "encoded_height": image.height,
        "quality": quality,
        "filename": f"screen_{monitor}.jpg",
        "size_bytes": len(data),
    }


_macos_permission_checked = False


def _check_macos_permission() -> None:
    """Fail loudly when macOS has not granted Screen Recording.

    CGPreflightScreenCaptureAccess is the documented check; it never prompts.
    """
    global _macos_permission_checked
    if get_os_type() is not OSType.MACOS or _macos_permission_checked:
        return

    try:
        import ctypes
        import ctypes.util

        path = ctypes.util.find_library("CoreGraphics")
        if not path:
            return
        core_graphics = ctypes.cdll.LoadLibrary(path)
        preflight = getattr(core_graphics, "CGPreflightScreenCaptureAccess", None)
        if preflight is None:
            # Older macOS without the API; let the capture proceed.
            return
        preflight.restype = ctypes.c_bool
        if not preflight():
            raise ScreenCaptureError(
                "macOS has not granted Screen Recording permission to this "
                "agent. Open System Settings -> Privacy & Security -> Screen "
                "Recording, enable the entry for this agent (Terminal, Python "
                "or RemotePCAgent), then restart the agent. Without it macOS "
                "returns only the desktop wallpaper."
            )
        _macos_permission_checked = True
    except ScreenCaptureError:
        raise
    except Exception:  # noqa: BLE001 - permission probing is best effort
        log.debug("Could not probe macOS screen recording permission", exc_info=True)


def permission_hint() -> str:
    os_type = get_os_type()
    if os_type is OSType.MACOS:
        return (
            "macOS: System Settings -> Privacy & Security -> Screen Recording "
            "must list and enable this agent."
        )
    if os_type is OSType.WINDOWS:
        return (
            "Windows: no special permission is needed, but a session running "
            "as a service cannot see the interactive desktop. Run the agent "
            "through Startup or Task Scheduler in the user session."
        )
    return f"{platform.system()}: no documented permission requirement."
