"""Camera and microphone capture, gated behind local consent.

Every entry point here calls request_consent() first and refuses to touch the
hardware without an explicit grant, and keeps a visible indicator on screen
while the device is in use.
"""

from __future__ import annotations

import io
import logging
import wave

from client.modules.consent import ActiveIndicator, request_consent
from shared.platform_utils import OSType, get_os_type

log = logging.getLogger("client.media")

MAX_AUDIO_SECONDS = 60
AUDIO_SAMPLE_RATE = 44100


class MediaError(RuntimeError):
    pass


class ConsentDeniedError(MediaError):
    """The person at the machine refused, or did not answer."""


async def capture_camera(
    camera_index: int = 0,
    reason: str = "",
    requested_by: str = "unknown",
    quality: int = 85,
) -> tuple[bytes, dict]:
    """Take one camera frame after explicit local approval."""
    consent = await request_consent("camera", reason, requested_by)
    if not consent.granted:
        raise ConsentDeniedError(consent.reason)

    try:
        import cv2
    except ImportError as exc:
        raise MediaError(
            "Camera support needs OpenCV: pip install -r requirements-media.txt"
        ) from exc

    with ActiveIndicator("Camera"):
        capture = cv2.VideoCapture(camera_index)
        try:
            if not capture.isOpened():
                raise MediaError(
                    f"Could not open camera {camera_index}. " + _camera_permission_hint()
                )

            # The first frames from most webcams are black while the sensor
            # adjusts exposure, so a few are discarded.
            frame = None
            for _ in range(8):
                ok, candidate = capture.read()
                if ok:
                    frame = candidate

            if frame is None:
                raise MediaError(
                    "The camera opened but returned no frame. " + _camera_permission_hint()
                )

            ok, encoded = cv2.imencode(
                ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, max(1, min(95, quality))]
            )
            if not ok:
                raise MediaError("Could not encode the camera frame as JPEG.")

            height, width = frame.shape[:2]
            data = encoded.tobytes()
        finally:
            capture.release()

    return data, {
        "camera_index": camera_index,
        "width": width,
        "height": height,
        "filename": "camera.jpg",
        "consent_granted": True,
        "consent_reason": consent.reason,
        "size_bytes": len(data),
    }


async def record_audio(
    duration: int = 10,
    reason: str = "",
    requested_by: str = "unknown",
    sample_rate: int = AUDIO_SAMPLE_RATE,
) -> tuple[bytes, dict]:
    """Record a short clip after explicit local approval."""
    duration = max(1, min(MAX_AUDIO_SECONDS, duration))

    consent = await request_consent("microphone", reason, requested_by)
    if not consent.granted:
        raise ConsentDeniedError(consent.reason)

    try:
        import numpy as np
        import sounddevice as sd
    except ImportError as exc:
        raise MediaError(
            "Microphone support needs sounddevice and numpy: pip install -r requirements-media.txt"
        ) from exc

    with ActiveIndicator("Microphone"):
        try:
            recording = sd.rec(
                int(duration * sample_rate),
                samplerate=sample_rate,
                channels=1,
                dtype="int16",
            )
            sd.wait()
        except Exception as exc:  # noqa: BLE001 - PortAudio raises many types
            raise MediaError(f"Recording failed: {exc}. " + _microphone_permission_hint()) from exc

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(np.asarray(recording, dtype="int16").tobytes())
    data = buffer.getvalue()

    return data, {
        "duration": duration,
        "sample_rate": sample_rate,
        "channels": 1,
        "filename": "recording.wav",
        "consent_granted": True,
        "consent_reason": consent.reason,
        "size_bytes": len(data),
    }


def _camera_permission_hint() -> str:
    if get_os_type() is OSType.MACOS:
        return (
            "On macOS, System Settings -> Privacy & Security -> Camera must "
            "list and enable the program running the agent."
        )
    if get_os_type() is OSType.WINDOWS:
        return (
            "On Windows, Settings -> Privacy & security -> Camera must allow "
            "desktop apps to access the camera."
        )
    return "Check the operating system's camera permissions."


def _microphone_permission_hint() -> str:
    if get_os_type() is OSType.MACOS:
        return (
            "On macOS, System Settings -> Privacy & Security -> Microphone "
            "must list and enable the program running the agent."
        )
    if get_os_type() is OSType.WINDOWS:
        return (
            "On Windows, Settings -> Privacy & security -> Microphone must "
            "allow desktop apps to access the microphone."
        )
    return "Check the operating system's microphone permissions."


def media_available() -> dict:
    """Report which optional media backends are installed."""
    available = {"camera": False, "microphone": False}
    try:
        import cv2  # noqa: F401

        available["camera"] = True
    except ImportError:
        pass
    try:
        import sounddevice  # noqa: F401

        available["microphone"] = True
    except ImportError:
        pass
    return available
