"""Maps protocol commands to the client capability modules."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from client.modules import files, media, screen, sysinfo, terminal
from shared.protocol import CommandType

log = logging.getLogger("client.handlers")

# (payload_dict, [(filename, bytes), ...])
HandlerResult = tuple[dict[str, Any], list[tuple[str, bytes]]]


class CommandHandlers:
    """Executes a command and returns its payload plus any attachments."""

    def __init__(self, agent):
        self.agent = agent
        self.sessions = terminal.SessionManager(
            max_sessions=agent.config.get("security.max_terminal_sessions", 3),
            default_idle_timeout=agent.config.get("security.terminal_timeout_seconds", 300),
        )
        self._handlers: dict[CommandType, Callable[..., Awaitable[HandlerResult]]] = {
            CommandType.SYSTEM_INFO: self._system_info,
            CommandType.UPTIME: self._uptime,
            CommandType.CPU_USAGE: self._cpu,
            CommandType.RAM_USAGE: self._ram,
            CommandType.DISK_USAGE: self._disk,
            CommandType.PROCESSES: self._processes,
            CommandType.SCREENSHOT: self._screenshot,
            CommandType.SCREENSHOT_MONITORS: self._monitors,
            CommandType.SCREENSHOT_MONITOR: self._monitor,
            CommandType.TERMINAL_EXEC: self._terminal,
            CommandType.LIST_FILES: self._list_files,
            CommandType.CREATE_FOLDER: self._create_folder,
            CommandType.DELETE_FILE: self._delete_file,
            CommandType.MOVE_FILE: self._move_file,
            CommandType.COPY_FILE: self._copy_file,
            CommandType.READ_FILE: self._read_file,
            CommandType.DISK_USAGE_PATH: self._path_size,
            CommandType.OPEN_APP: self._open_app,
            CommandType.CLOSE_APP: self._close_app,
            CommandType.CAMERA_CAPTURE: self._camera,
            CommandType.AUDIO_SESSION: self._audio,
            CommandType.RESTART_CLIENT: self._restart,
            CommandType.CHECK_UPDATE: self._check_update,
            CommandType.INSTALL_UPDATE: self._install_update,
        }

    async def dispatch(
        self, command: CommandType, params: dict[str, Any]
    ) -> tuple[bool, dict[str, Any], list[tuple[str, bytes]], str | None, float]:
        """Run a command. Returns (success, data, attachments, error, duration)."""
        handler = self._handlers.get(command)
        if handler is None:
            return False, {}, [], f"Unsupported command: {command.value}", 0.0

        started = time.monotonic()
        try:
            data, attachments = await handler(params)
            return True, data, attachments, None, time.monotonic() - started
        except (
            terminal.TerminalError,
            files.FileOperationError,
            screen.ScreenCaptureError,
            media.MediaError,
        ) as exc:
            # Expected, user-facing failures: report the message as-is.
            log.info("Command %s failed: %s", command.value, exc)
            return False, {}, [], str(exc), time.monotonic() - started
        except Exception as exc:  # noqa: BLE001 - an agent must not die on one command
            log.exception("Unexpected error handling %s", command.value)
            return (
                False,
                {},
                [],
                f"{type(exc).__name__}: {exc}",
                time.monotonic() - started,
            )

    async def _system_info(self, params) -> HandlerResult:
        return sysinfo.get_system_info(), []

    async def _uptime(self, params) -> HandlerResult:
        return sysinfo.get_uptime(), []

    async def _cpu(self, params) -> HandlerResult:
        import asyncio

        # cpu_percent blocks for its sample interval; keep the event loop free.
        return await asyncio.to_thread(sysinfo.get_cpu_usage, 1.0), []

    async def _ram(self, params) -> HandlerResult:
        return sysinfo.get_ram_usage(), []

    async def _disk(self, params) -> HandlerResult:
        return sysinfo.get_disk_usage(params.get("path")), []

    async def _processes(self, params) -> HandlerResult:
        import asyncio

        return (
            await asyncio.to_thread(
                sysinfo.get_processes,
                params.get("sort_by", "cpu"),
                params.get("limit", 25),
                params.get("filter"),
            ),
            [],
        )

    async def _screenshot(self, params) -> HandlerResult:
        import asyncio

        data, meta = await asyncio.to_thread(
            screen.capture,
            params.get("monitor", 0),
            params.get("quality", 80),
        )
        return meta, [(meta["filename"], data)]

    async def _monitors(self, params) -> HandlerResult:
        return {"monitors": screen.list_monitors()}, []

    async def _monitor(self, params) -> HandlerResult:
        return screen.get_monitor(int(params.get("monitor", 0))), []

    async def _terminal(self, params) -> HandlerResult:
        mode = params.get("mode", "exec")
        blocklist = self.agent.config.get("security.blocked_commands", [])

        if mode == "session_start":
            result = await self.sessions.start(params["session_id"], params.get("idle_timeout"))
            return result, []
        if mode == "session_send":
            result = await self.sessions.send(
                params["session_id"],
                params.get("input", ""),
                float(params.get("wait", 10)),
            )
            return result, []
        if mode == "session_stop":
            return await self.sessions.stop(params["session_id"]), []

        result = await terminal.execute(
            params["command"],
            timeout=int(params.get("timeout", 60)),
            working_dir=params.get("working_dir"),
            extra_blocklist=blocklist,
        )
        return result, []

    async def _list_files(self, params) -> HandlerResult:
        return (
            files.list_directory(params.get("path", "~"), params.get("show_hidden", False)),
            [],
        )

    async def _create_folder(self, params) -> HandlerResult:
        return files.create_folder(params["path"], params.get("parents", True)), []

    async def _delete_file(self, params) -> HandlerResult:
        return files.delete_path(params["path"], params.get("recursive", False)), []

    async def _move_file(self, params) -> HandlerResult:
        return (
            files.move_path(
                params["source"], params["destination"], params.get("overwrite", False)
            ),
            [],
        )

    async def _copy_file(self, params) -> HandlerResult:
        import asyncio

        return (
            await asyncio.to_thread(
                files.copy_path,
                params["source"],
                params["destination"],
                params.get("overwrite", False),
            ),
            [],
        )

    async def _read_file(self, params) -> HandlerResult:
        return files.read_text_file(params["path"], params.get("max_lines", 500)), []

    async def _path_size(self, params) -> HandlerResult:
        import asyncio

        return await asyncio.to_thread(files.path_size, params["path"]), []

    async def _open_app(self, params) -> HandlerResult:
        return terminal.open_target(params["target"]), []

    async def _close_app(self, params) -> HandlerResult:
        import asyncio

        return (
            await asyncio.to_thread(terminal.close_app, params["name"], params.get("force", False)),
            [],
        )

    async def _camera(self, params) -> HandlerResult:
        try:
            data, meta = await media.capture_camera(
                camera_index=params.get("camera_index", 0),
                reason=params.get("reason", ""),
                requested_by=params.get("requested_by", "unknown"),
            )
        except media.ConsentDeniedError as exc:
            # A refusal is a normal outcome, not an error.
            return {"consent_granted": False, "consent_reason": str(exc)}, []
        return meta, [(meta["filename"], data)]

    async def _audio(self, params) -> HandlerResult:
        try:
            data, meta = await media.record_audio(
                duration=params.get("duration", 10),
                reason=params.get("reason", ""),
                requested_by=params.get("requested_by", "unknown"),
            )
        except media.ConsentDeniedError as exc:
            return {"consent_granted": False, "consent_reason": str(exc)}, []
        return meta, [(meta["filename"], data)]

    async def _restart(self, params) -> HandlerResult:
        self.agent.request_restart()
        return {"restarting": True}, []

    async def _check_update(self, params) -> HandlerResult:
        return await self.agent.check_for_update(), []

    async def _install_update(self, params) -> HandlerResult:
        return await self.agent.install_update(params.get("target_version")), []

    async def shutdown(self) -> None:
        await self.sessions.stop_all()
