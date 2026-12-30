"""The client agent: connects to Discord and serves commands for this device."""

from __future__ import annotations

import asyncio
import logging
import time

import discord

from client import __version__ as CLIENT_VERSION
from client.handlers import CommandHandlers
from client.modules import sysinfo
from shared.config import Config
from shared.crypto import MessageCipher
from shared.protocol import CommandType, Message, MessageType
from shared.transport import (
    PAYLOAD_FILENAME,
    decode_message,
    encode_message,
    expects_attachment,
    is_protocol_message,
)

log = logging.getLogger("client.agent")

HEARTBEAT_INTERVAL = 30
REGISTER_RETRY_INTERVAL = 60
# While no control channel is known yet, poll this often for one to appear.
# The bot on this same machine provisions it automatically on first run.
CHANNEL_POLL_INTERVAL = 10


class RemotePCAgent(discord.Client):
    """A Discord client that answers commands addressed to this device."""

    def __init__(self, config: Config, shared_secret: str):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)

        self.config = config
        self.device_id = config.device_id
        self.device_name = config.device_name
        self.cipher = MessageCipher(shared_secret)
        self.handlers = CommandHandlers(self)

        self.control_channel_id: int | None = config.get("discord.control_channel_id")
        self.control_channel: discord.TextChannel | None = None

        self._restart_requested = False
        self._registered = False
        self._heartbeat_task: asyncio.Task | None = None
        self._housekeeping_task: asyncio.Task | None = None
        self._channel_watch_task: asyncio.Task | None = None
        self._processing: set[str] = set()
        self.started_at = time.time()

    # -- lifecycle ---------------------------------------------------------

    async def on_ready(self) -> None:
        log.info(
            "Agent connected to Discord as %s | device '%s' (%s)",
            self.user,
            self.device_name,
            self.device_id,
        )

        if await self._attach_control_channel():
            await self.register()
        else:
            log.warning(
                "No control channel yet. If this machine also hosts the bot it "
                "creates one automatically on first run; otherwise run "
                "/setup_server in Discord. Waiting for it to appear."
            )

        if self._heartbeat_task is None or self._heartbeat_task.done():
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        if self._housekeeping_task is None or self._housekeeping_task.done():
            self._housekeeping_task = asyncio.create_task(self._housekeeping_loop())
        if self.control_channel is None and (
            self._channel_watch_task is None or self._channel_watch_task.done()
        ):
            self._channel_watch_task = asyncio.create_task(self._channel_watch_loop())

    async def _attach_control_channel(self) -> bool:
        """Resolve and remember the control channel.

        Re-reads the configuration from disk when no id is known yet, so an
        agent that started before the bot provisioned the channel picks up the
        id the bot saved to the shared config file. Returns True once a usable
        text channel is attached. Safe to call repeatedly.
        """
        if self.control_channel_id is None:
            # The bot on this machine may have written the id after we started.
            try:
                self.config.load()
            except Exception:  # noqa: BLE001 - a bad reload must not kill the agent
                log.exception("Could not reload the configuration file")
            self.control_channel_id = self.config.get("discord.control_channel_id")
        if self.control_channel_id is None:
            return False

        channel = self.get_channel(self.control_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return False
        if self.control_channel is None:
            log.info("Using control channel #%s", channel.name)
        self.control_channel = channel
        return True

    async def _channel_watch_loop(self) -> None:
        """Wait for the control channel to appear, then register once."""
        await self.wait_until_ready()
        while not self.is_closed() and self.control_channel is None:
            try:
                await asyncio.sleep(CHANNEL_POLL_INTERVAL)
                if await self._attach_control_channel():
                    await self.register()
                    return
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("Error while waiting for the control channel")

    async def on_resumed(self) -> None:
        log.info("Gateway session resumed")
        await self.register()

    async def on_disconnect(self) -> None:
        # discord.py reconnects on its own with exponential backoff; the agent
        # only has to re-register once the session is live again.
        log.warning("Disconnected from Discord; awaiting automatic reconnect")
        self._registered = False

    async def register(self) -> None:
        """Announce this device to the bot."""
        if self.control_channel is None:
            return
        info = sysinfo.get_device_info(self.device_id, self.device_name)
        message = Message(
            type=MessageType.REGISTER,
            device_id=self.device_id,
            payload={"info": info, "auth": self.cipher.device_token(self.device_id)},
        )
        try:
            await self._publish(message)
            self._registered = True
            log.info("Registered with the bot as '%s'", self.device_name)
        except discord.HTTPException:
            log.exception("Registration failed; will retry on the next heartbeat")

    async def _publish(self, message: Message) -> None:
        """Encode a protocol message and post it to the control channel."""
        if self.control_channel is None:
            return
        encoded = encode_message(self.cipher, message)
        files = []
        if encoded.needs_attachment:
            files.append(discord.File(encoded.as_file_object(), filename=PAYLOAD_FILENAME))
        await self.control_channel.send(content=encoded.content, files=files)

    async def _heartbeat_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await asyncio.sleep(HEARTBEAT_INTERVAL)
                if self.control_channel is None:
                    continue
                if not self._registered:
                    await self.register()
                    continue
                message = Message(
                    type=MessageType.HEARTBEAT,
                    device_id=self.device_id,
                    payload={
                        "app_version": CLIENT_VERSION,
                        "auth": self.cipher.device_token(self.device_id),
                        "info": sysinfo.get_device_info(self.device_id, self.device_name),
                    },
                )
                await self._publish(message)
            except asyncio.CancelledError:
                raise
            except discord.HTTPException as exc:
                log.warning("Heartbeat failed: %s", exc)
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("Unexpected error in the heartbeat loop")

    async def _housekeeping_loop(self) -> None:
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                await asyncio.sleep(60)
                await self.handlers.sessions.housekeeping()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop must survive anything
                log.exception("Housekeeping failed")

    # -- command handling --------------------------------------------------

    async def on_message(self, discord_message: discord.Message) -> None:
        if self.control_channel_id is None or discord_message.channel.id != self.control_channel_id:
            return
        # The bot and every agent share one bot account, so all control
        # traffic appears to come from this user; filtering happens on the
        # decoded device_id below.
        if self.user is None or discord_message.author.id != self.user.id:
            return
        if not is_protocol_message(discord_message.content or ""):
            return

        payload_bytes = None
        if expects_attachment(discord_message.content):
            for attachment in discord_message.attachments:
                if attachment.filename == PAYLOAD_FILENAME:
                    payload_bytes = await attachment.read()
                    break
            if payload_bytes is None:
                return

        try:
            message = decode_message(self.cipher, discord_message.content, payload_bytes)
        except ValueError:
            # Traffic for a different deployment, or an expired payload.
            return

        if message.type is not MessageType.COMMAND:
            return
        if message.device_id != self.device_id:
            return
        if message.message_id in self._processing:
            return

        if not self.cipher.verify_device_token(self.device_id, message.payload.get("auth", "")):
            log.warning("Rejected a command with an invalid device token")
            return

        self._processing.add(message.message_id)
        asyncio.create_task(self._run_command(message))

    async def _run_command(self, message: Message) -> None:
        raw_command = message.payload.get("command", "")
        params = message.payload.get("params", {}) or {}

        try:
            command = CommandType(raw_command)
        except ValueError:
            await self._reply(message, False, {}, [], f"Unknown command: {raw_command}", 0.0)
            return

        log.info("Executing %s", command.value)
        success, data, attachments, error, duration = await self.handlers.dispatch(command, params)

        try:
            await self._reply(message, success, data, attachments, error, duration)
        finally:
            self._processing.discard(message.message_id)

        if command is CommandType.RESTART_CLIENT and self._restart_requested:
            # Give the reply time to reach Discord before the process exits.
            await asyncio.sleep(2)
            await self.perform_restart()

    async def _reply(
        self,
        request: Message,
        success: bool,
        data: dict,
        attachments: list[tuple[str, bytes]],
        error: str | None,
        duration: float,
    ) -> None:
        if self.control_channel is None:
            return

        response = Message(
            type=MessageType.COMMAND_RESULT,
            device_id=self.device_id,
            reply_to=request.message_id,
            payload={
                "success": success,
                "data": data,
                "error": error,
                "execution_time": duration,
                "exit_code": data.get("exit_code", 0) if isinstance(data, dict) else 0,
                "auth": self.cipher.device_token(self.device_id),
            },
        )

        encoded = encode_message(self.cipher, response)
        files = [discord.File(_as_buffer(payload), filename=name) for name, payload in attachments]
        if encoded.needs_attachment:
            files.insert(
                0,
                discord.File(encoded.as_file_object(), filename=PAYLOAD_FILENAME),
            )

        try:
            await self.control_channel.send(content=encoded.content, files=files)
        except discord.HTTPException as exc:
            log.error("Could not send the command result: %s", exc)
            # Retry without attachments so the caller at least learns why.
            if files:
                fallback = Message(
                    type=MessageType.COMMAND_RESULT,
                    device_id=self.device_id,
                    reply_to=request.message_id,
                    payload={
                        "success": False,
                        "data": {},
                        "error": f"The result could not be uploaded to Discord: {exc}",
                        "execution_time": duration,
                        "exit_code": 0,
                        "auth": self.cipher.device_token(self.device_id),
                    },
                )
                try:
                    await self.control_channel.send(
                        content=encode_message(self.cipher, fallback).content
                    )
                except discord.HTTPException:
                    log.exception("Fallback error reply also failed")

    # -- updates and restart ----------------------------------------------

    def request_restart(self) -> None:
        self._restart_requested = True

    async def perform_restart(self) -> None:
        log.info("Restarting the agent on request")
        await self.handlers.shutdown()
        await self.close()
        from updater.installer import restart_process

        restart_process()

    async def check_for_update(self) -> dict:
        from updater.github import GitHubUpdater

        updater = GitHubUpdater(
            repository=self.config.github_repo,
            current_version=CLIENT_VERSION,
            channel=self.config.update_channel,
            token=self.config.get("github.token") or None,
        )
        return await updater.check_for_update()

    async def install_update(self, target_version: str | None = None) -> dict:
        from updater.github import GitHubUpdater
        from updater.installer import install_update

        updater = GitHubUpdater(
            repository=self.config.github_repo,
            current_version=CLIENT_VERSION,
            channel=self.config.update_channel,
            token=self.config.get("github.token") or None,
        )
        result = await install_update(updater, target_version)
        if result.success:
            self._restart_requested = True
            asyncio.create_task(self._restart_after_update())
        return result.to_dict()

    async def _restart_after_update(self) -> None:
        await asyncio.sleep(3)
        await self.perform_restart()

    async def close(self) -> None:
        for task in (self._heartbeat_task, self._housekeeping_task, self._channel_watch_task):
            if task is not None and not task.done():
                task.cancel()
        await self.handlers.shutdown()
        await super().close()


def _as_buffer(data: bytes):
    import io

    return io.BytesIO(data)
