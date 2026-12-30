"""Sends commands to agents over the control channel and awaits their results."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import discord

from shared.crypto import MessageCipher
from shared.protocol import CommandType, Message, MessageType
from shared.transport import (
    PAYLOAD_FILENAME,
    decode_message,
    encode_message,
    expects_attachment,
    is_protocol_message,
)

log = logging.getLogger("bot.dispatcher")

DEFAULT_TIMEOUT = 30.0


class DeviceOfflineError(RuntimeError):
    """The target agent is not currently reachable."""


class CommandTimeoutError(RuntimeError):
    """The agent did not answer within the timeout."""


@dataclass
class AgentResponse:
    """A decoded result from an agent, with any attached binary payload."""

    success: bool
    data: Any = None
    error: str | None = None
    execution_time: float = 0.0
    exit_code: int = 0
    attachments: list[tuple[str, bytes]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.attachments is None:
            self.attachments = []


class CommandDispatcher:
    """Request/response layer over the Discord control channel."""

    def __init__(self, cipher: MessageCipher, bot_device_id: str = "bot"):
        self._cipher = cipher
        self._bot_device_id = bot_device_id
        self._pending: dict[str, asyncio.Future[AgentResponse]] = {}
        self._lock = asyncio.Lock()
        self.control_channel: discord.TextChannel | None = None

    def set_channel(self, channel: discord.TextChannel) -> None:
        self.control_channel = channel

    async def send_command(
        self,
        device_id: str,
        command: CommandType,
        params: dict[str, Any] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> AgentResponse:
        """Dispatch a command and wait for the agent's reply."""
        if self.control_channel is None:
            raise DeviceOfflineError("Control channel is not configured")

        message = Message(
            type=MessageType.COMMAND,
            device_id=device_id,
            payload={
                "command": command.value,
                "params": params or {},
                "auth": self._cipher.device_token(device_id),
            },
        )

        loop = asyncio.get_running_loop()
        future: asyncio.Future[AgentResponse] = loop.create_future()
        async with self._lock:
            self._pending[message.message_id] = future

        try:
            await self._publish(message)
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError as exc:
            raise CommandTimeoutError(f"Device did not respond within {timeout:.0f}s") from exc
        finally:
            async with self._lock:
                self._pending.pop(message.message_id, None)

    async def _publish(self, message: Message) -> None:
        encoded = encode_message(self._cipher, message)
        assert self.control_channel is not None
        if encoded.needs_attachment:
            await self.control_channel.send(
                content=encoded.content,
                file=discord.File(encoded.as_file_object(), filename=PAYLOAD_FILENAME),
            )
        else:
            await self.control_channel.send(content=encoded.content)

    async def handle_incoming(self, discord_message: discord.Message) -> Message | None:
        """Decode an agent message from the control channel.

        Resolves any pending request it answers. Returns the decoded protocol
        message so the caller can also handle registrations and heartbeats,
        or None if the message is not valid protocol traffic.
        """
        content = discord_message.content or ""
        if not is_protocol_message(content):
            return None

        payload_bytes: bytes | None = None
        binary_attachments: list[tuple[str, bytes]] = []
        for attachment in discord_message.attachments:
            data = await attachment.read()
            if attachment.filename == PAYLOAD_FILENAME:
                payload_bytes = data
            else:
                binary_attachments.append((attachment.filename, data))

        if expects_attachment(content) and payload_bytes is None:
            log.warning("Protocol message marked as file payload has no attachment")
            return None

        try:
            message = decode_message(self._cipher, content, payload_bytes)
        except ValueError as exc:
            log.warning("Discarding undecodable control message: %s", exc)
            return None

        if message.type is MessageType.COMMAND_RESULT and message.reply_to:
            await self._resolve(message, binary_attachments)

        return message

    async def _resolve(self, message: Message, attachments: list[tuple[str, bytes]]) -> None:
        async with self._lock:
            future = self._pending.get(message.reply_to or "")
        if future is None or future.done():
            return

        auth = message.payload.get("auth", "")
        if not self._cipher.verify_device_token(message.device_id, auth):
            log.warning("Rejected result with bad device auth for %s", message.device_id)
            future.set_exception(DeviceOfflineError("Agent failed device authentication"))
            return

        future.set_result(
            AgentResponse(
                success=bool(message.payload.get("success", False)),
                data=message.payload.get("data"),
                error=message.payload.get("error"),
                execution_time=float(message.payload.get("execution_time", 0.0)),
                exit_code=int(message.payload.get("exit_code", 0)),
                attachments=attachments,
            )
        )
