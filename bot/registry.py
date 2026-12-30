"""Persistent registry of known devices and their online state."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from shared.config import get_config_dir

# A device is considered offline if no heartbeat arrived within this window.
OFFLINE_THRESHOLD_SECONDS = 90


@dataclass
class RegisteredDevice:
    device_id: str
    device_name: str
    os_type: str
    os_version: str
    architecture: str
    app_version: str
    hostname: str
    last_seen: float = 0.0
    first_registered: float = 0.0
    enabled: bool = True
    selected_monitor: int = 0

    @property
    def is_online(self) -> bool:
        return (
            self.enabled
            and self.last_seen > 0
            and (time.time() - self.last_seen) < OFFLINE_THRESHOLD_SECONDS
        )

    @property
    def status_text(self) -> str:
        if not self.enabled:
            return "Disabled"
        return "Online" if self.is_online else "Offline"

    @property
    def last_seen_iso(self) -> str:
        if self.last_seen <= 0:
            return "never"
        return datetime.fromtimestamp(self.last_seen, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    def to_dict(self) -> dict:
        return asdict(self)


class DeviceRegistry:
    """Thread-safe, file-backed device registry."""

    def __init__(self, path: Path | None = None):
        self._path = path or (get_config_dir() / "devices.json")
        self._lock = threading.RLock()
        self._devices: dict[str, RegisteredDevice] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self._path.exists():
                self._devices = {}
                return
            try:
                with open(self._path, encoding="utf-8") as f:
                    raw = json.load(f)
            except (json.JSONDecodeError, OSError):
                self._devices = {}
                return
            devices = {}
            for device_id, data in raw.items():
                known = set(RegisteredDevice.__dataclass_fields__)
                devices[device_id] = RegisteredDevice(
                    **{k: v for k, v in data.items() if k in known}
                )
            self._devices = devices

    def save(self) -> None:
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {d.device_id: d.to_dict() for d in self._devices.values()},
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            tmp.replace(self._path)

    def register(self, info: dict) -> RegisteredDevice:
        """Create or refresh a device entry from a REGISTER payload."""
        with self._lock:
            device_id = info["device_id"]
            existing = self._devices.get(device_id)
            now = time.time()
            if existing:
                # A rename made through the bot wins over the agent's local name.
                existing.os_type = info.get("os_type", existing.os_type)
                existing.os_version = info.get("os_version", existing.os_version)
                existing.architecture = info.get("architecture", existing.architecture)
                existing.app_version = info.get("app_version", existing.app_version)
                existing.hostname = info.get("hostname", existing.hostname)
                existing.last_seen = now
                device = existing
            else:
                device = RegisteredDevice(
                    device_id=device_id,
                    device_name=info.get("device_name", device_id[:8]),
                    os_type=info.get("os_type", "Unknown"),
                    os_version=info.get("os_version", "Unknown"),
                    architecture=info.get("architecture", "unknown"),
                    app_version=info.get("app_version", "0.0.0"),
                    hostname=info.get("hostname", "unknown"),
                    last_seen=now,
                    first_registered=now,
                )
                self._devices[device_id] = device
            self.save()
            return device

    def heartbeat(self, device_id: str, app_version: str | None = None) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return False
            device.last_seen = time.time()
            if app_version:
                device.app_version = app_version
            # Heartbeats are frequent; persist without rewriting on every beat.
            return True

    def get(self, device_id: str) -> RegisteredDevice | None:
        with self._lock:
            return self._devices.get(device_id)

    def get_by_name(self, name: str) -> RegisteredDevice | None:
        with self._lock:
            lowered = name.strip().lower()
            for device in self._devices.values():
                if device.device_name.lower() == lowered:
                    return device
            # Fall back to a device_id prefix match.
            for device in self._devices.values():
                if device.device_id.lower().startswith(lowered):
                    return device
            return None

    def resolve(self, identifier: str) -> RegisteredDevice | None:
        """Resolve a device by exact id, then by name."""
        return self.get(identifier) or self.get_by_name(identifier)

    def all(self) -> list[RegisteredDevice]:
        with self._lock:
            return sorted(self._devices.values(), key=lambda d: d.device_name.lower())

    def online(self) -> list[RegisteredDevice]:
        return [d for d in self.all() if d.is_online]

    def rename(self, device_id: str, new_name: str) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return False
            if self.get_by_name(new_name) not in (None, device):
                raise ValueError(f"A device named '{new_name}' already exists")
            device.device_name = new_name
            self.save()
            return True

    def set_monitor(self, device_id: str, monitor: int) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return False
            device.selected_monitor = monitor
            self.save()
            return True

    def set_enabled(self, device_id: str, enabled: bool) -> bool:
        with self._lock:
            device = self._devices.get(device_id)
            if device is None:
                return False
            device.enabled = enabled
            self.save()
            return True

    def remove(self, device_id: str) -> bool:
        with self._lock:
            if device_id not in self._devices:
                return False
            del self._devices[device_id]
            self.save()
            return True

    def persist_heartbeats(self) -> None:
        """Flush heartbeat timestamps to disk (called periodically)."""
        self.save()
