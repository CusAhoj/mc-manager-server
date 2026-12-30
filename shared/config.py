"""Configuration management with safe secret handling."""

from __future__ import annotations

import copy
import os
import platform
import uuid
from pathlib import Path
from typing import Any

import yaml


def get_config_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif system == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    config_dir = base / "RemotePCManager"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_log_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        log_dir = base / "RemotePCManager" / "logs"
    elif system == "Darwin":
        log_dir = Path.home() / "Library" / "Logs" / "RemotePCManager"
    else:
        log_dir = Path.home() / ".local" / "share" / "RemotePCManager" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def generate_device_id() -> str:
    return str(uuid.uuid4())


DEFAULT_CONFIG: dict[str, Any] = {
    "discord": {
        "bot_token": "",
        "authorized_users": [],
        "command_channel_id": None,
        "control_channel_id": None,
        "status_channel_id": None,
        "status_message_id": None,
    },
    "device": {
        "device_id": "",
        "device_name": platform.node() or "Unknown",
    },
    "github": {
        "repository": "CusAhoj/mc-manager-server",
        "update_channel": "stable",
    },
    "logging": {
        "level": "INFO",
        "max_file_size_mb": 10,
        "max_files": 5,
    },
    "security": {
        "shared_secret": "",
        "rate_limit_commands_per_minute": 30,
        "terminal_timeout_seconds": 300,
        "max_terminal_sessions": 3,
        "blocked_commands": [
            "rm -rf /",
            "format c:",
            "del /f /s /q c:\\*",
            ":(){ :|:& };:",
        ],
    },
}


class Config:
    def __init__(self, config_path: Path | None = None):
        self._path = config_path or (get_config_dir() / "config.yaml")
        self._data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        # Deep-copy the defaults so nested dicts are never shared with the
        # module-level DEFAULT_CONFIG; a shallow copy let one Config mutate the
        # defaults for every other Config in the process.
        defaults = copy.deepcopy(DEFAULT_CONFIG)
        if self._path.exists():
            with open(self._path, encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            self._data = self._deep_merge(defaults, loaded)
        else:
            self._data = defaults
            self._data["device"]["device_id"] = generate_device_id()
            self.save()

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            yaml.dump(self._data, f, default_flow_style=False, allow_unicode=True)

    def get(self, key: str, default: Any = None) -> Any:
        keys = key.split(".")
        value = self._data
        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
                if value is None:
                    return default
            else:
                return default
        return value

    def set(self, key: str, value: Any) -> None:
        keys = key.split(".")
        data = self._data
        for k in keys[:-1]:
            data = data.setdefault(k, {})
        data[keys[-1]] = value
        self.save()

    @property
    def bot_token(self) -> str:
        return os.environ.get("DISCORD_BOT_TOKEN", self.get("discord.bot_token", ""))

    @property
    def authorized_users(self) -> list[int]:
        return self.get("discord.authorized_users", [])

    @property
    def device_id(self) -> str:
        return self.get("device.device_id", "")

    @property
    def device_name(self) -> str:
        return self.get("device.device_name", "Unknown")

    @property
    def shared_secret(self) -> str:
        return os.environ.get("RPCM_SHARED_SECRET", self.get("security.shared_secret", ""))

    @property
    def github_repo(self) -> str:
        return self.get("github.repository", "")

    @property
    def update_channel(self) -> str:
        return self.get("github.update_channel", "stable")

    @staticmethod
    def _deep_merge(base: dict, override: dict) -> dict:
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = Config._deep_merge(result[key], value)
            else:
                result[key] = value
        return result
