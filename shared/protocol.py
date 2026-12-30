"""Communication protocol between bot and client agents.

Uses a simple JSON-based message protocol over Discord's websocket/REST API.
Messages are exchanged via a dedicated Discord text channel as encrypted payloads.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class MessageType(str, Enum):
    HEARTBEAT = "heartbeat"
    HEARTBEAT_ACK = "heartbeat_ack"
    COMMAND = "command"
    COMMAND_RESULT = "command_result"
    REGISTER = "register"
    REGISTER_ACK = "register_ack"
    STATUS_REQUEST = "status_request"
    STATUS_RESPONSE = "status_response"
    UPDATE_AVAILABLE = "update_available"
    UPDATE_STATUS = "update_status"
    TERMINAL_OUTPUT = "terminal_output"
    TERMINAL_INPUT = "terminal_input"
    TERMINAL_START = "terminal_start"
    TERMINAL_STOP = "terminal_stop"
    ERROR = "error"


class CommandType(str, Enum):
    SCREENSHOT = "screenshot"
    SCREENSHOT_MONITORS = "screenshot_monitors"
    SCREENSHOT_MONITOR = "screenshot_monitor"
    CAMERA_CAPTURE = "camera_capture"
    AUDIO_SESSION = "audio_session"
    SYSTEM_INFO = "system_info"
    UPTIME = "uptime"
    CPU_USAGE = "cpu_usage"
    RAM_USAGE = "ram_usage"
    DISK_USAGE = "disk_usage"
    TERMINAL_EXEC = "terminal_exec"
    OPEN_APP = "open_app"
    CLOSE_APP = "close_app"
    LIST_FILES = "list_files"
    CREATE_FOLDER = "create_folder"
    DELETE_FILE = "delete_file"
    MOVE_FILE = "move_file"
    COPY_FILE = "copy_file"
    DISK_USAGE_PATH = "disk_usage_path"
    PROCESSES = "processes"
    READ_FILE = "read_file"
    RESTART_CLIENT = "restart_client"
    CHECK_UPDATE = "check_update"
    INSTALL_UPDATE = "install_update"


@dataclass
class Message:
    type: MessageType
    device_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: float = field(default_factory=time.time)
    reply_to: str | None = None

    def to_json(self) -> str:
        data = asdict(self)
        data["type"] = self.type.value
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Message:
        data = json.loads(raw)
        data["type"] = MessageType(data["type"])
        return cls(**data)


@dataclass
class DeviceInfo:
    device_id: str
    device_name: str
    os_type: str
    os_version: str
    architecture: str
    app_version: str
    hostname: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> DeviceInfo:
        return cls(**data)


@dataclass
class CommandResult:
    success: bool
    data: Any = None
    error: str | None = None
    execution_time: float = 0.0
    exit_code: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
