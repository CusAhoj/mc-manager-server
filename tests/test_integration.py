"""End-to-end bot <-> agent round trip over a simulated Discord channel.

These exercise the real dispatcher, the real cipher, the real transport
encoding and the real client handlers. Only Discord itself is replaced.
"""

from __future__ import annotations

import asyncio
import io

import pytest

from bot.dispatcher import CommandDispatcher, CommandTimeoutError, DeviceOfflineError
from client.handlers import CommandHandlers
from shared.crypto import MessageCipher, generate_shared_secret
from shared.protocol import CommandType, Message, MessageType
from shared.transport import (
    PAYLOAD_FILENAME,
    decode_message,
    encode_message,
    expects_attachment,
    is_protocol_message,
)


class FakeAttachment:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._data = data

    async def read(self) -> bytes:
        return self._data


class FakeDiscordMessage:
    def __init__(self, content: str, attachments: list[FakeAttachment]):
        self.content = content
        self.attachments = attachments


class FakeFile:
    def __init__(self, fp, filename: str):
        self.fp = fp
        self.filename = filename


class FakeChannel:
    """Carries messages between the bot and the agent."""

    def __init__(self):
        self.to_agent: asyncio.Queue = asyncio.Queue()
        self.to_bot: asyncio.Queue = asyncio.Queue()
        self.sender = "bot"

    async def send(self, content=None, file=None, files=None):
        items = ([file] if file else []) + list(files or [])
        attachments = [FakeAttachment(f.filename, f.fp.read()) for f in items]
        message = FakeDiscordMessage(content or "", attachments)
        target = self.to_agent if self.sender == "bot" else self.to_bot
        await target.put(message)
        return message


class FakeAgent:
    """Agent-side protocol loop using the real CommandHandlers."""

    def __init__(self, config, secret: str, channel: FakeChannel, device_id: str):
        self.config = config
        self.cipher = MessageCipher(secret)
        self.channel = channel
        self.device_id = device_id
        self.handlers = CommandHandlers(self)
        self.restart_requested = False

    def request_restart(self) -> None:
        self.restart_requested = True

    async def check_for_update(self) -> dict:
        return {"update_available": False, "current_version": "1.0.0"}

    async def install_update(self, target_version=None) -> dict:
        return {"success": False, "error": "disabled in tests"}

    async def serve_one(self) -> None:
        raw = await self.channel.to_agent.get()
        if not is_protocol_message(raw.content):
            return

        payload_bytes = None
        if expects_attachment(raw.content):
            for attachment in raw.attachments:
                if attachment.filename == PAYLOAD_FILENAME:
                    payload_bytes = await attachment.read()

        message = decode_message(self.cipher, raw.content, payload_bytes)
        if message.type is not MessageType.COMMAND:
            return
        if message.device_id != self.device_id:
            return
        if not self.cipher.verify_device_token(self.device_id, message.payload.get("auth", "")):
            return

        command = CommandType(message.payload["command"])
        success, data, attachments, error, duration = await self.handlers.dispatch(
            command, message.payload.get("params", {})
        )

        response = Message(
            type=MessageType.COMMAND_RESULT,
            device_id=self.device_id,
            reply_to=message.message_id,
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
        files = [FakeFile(io.BytesIO(payload), name) for name, payload in attachments]
        if encoded.needs_attachment:
            files.insert(0, FakeFile(encoded.as_file_object(), PAYLOAD_FILENAME))

        self.channel.sender = "agent"
        try:
            await self.channel.send(content=encoded.content, files=files)
        finally:
            self.channel.sender = "bot"


class Harness:
    def __init__(self, config, secret: str):
        self.channel = FakeChannel()
        self.device_id = config.device_id
        self.dispatcher = CommandDispatcher(MessageCipher(secret))
        self.dispatcher.set_channel(self.channel)
        self.agent = FakeAgent(config, secret, self.channel, self.device_id)
        self._pump = asyncio.create_task(self._relay())

    async def _relay(self) -> None:
        while True:
            raw = await self.channel.to_bot.get()
            await self.dispatcher.handle_incoming(raw)

    async def call(self, command: CommandType, params=None, timeout: float = 60.0):
        task = asyncio.create_task(
            self.dispatcher.send_command(self.device_id, command, params, timeout=timeout)
        )
        await self.agent.serve_one()
        return await task

    async def close(self) -> None:
        await self.agent.handlers.shutdown()
        self._pump.cancel()


@pytest.fixture
async def harness(config, shared_secret):
    h = Harness(config, shared_secret)
    yield h
    await h.close()


class TestRoundTrip:
    async def test_system_info(self, harness):
        response = await harness.call(CommandType.SYSTEM_INFO)
        assert response.success
        assert response.data["hostname"]
        assert response.data["os_type"] in ("Windows", "macOS", "Linux")

    async def test_cpu_and_ram(self, harness):
        cpu = await harness.call(CommandType.CPU_USAGE)
        assert cpu.success and "total_percent" in cpu.data
        ram = await harness.call(CommandType.RAM_USAGE)
        assert ram.success and ram.data["total"] > 0

    async def test_disk(self, harness):
        response = await harness.call(CommandType.DISK_USAGE)
        assert response.success
        assert len(response.data["partitions"]) >= 1

    async def test_uptime(self, harness):
        response = await harness.call(CommandType.UPTIME)
        assert response.success
        assert response.data["system_uptime_seconds"] > 0

    async def test_processes(self, harness):
        response = await harness.call(CommandType.PROCESSES, {"sort_by": "memory", "limit": 5})
        assert response.success
        assert len(response.data["processes"]) <= 5
        assert response.data["total_count"] > 0

    async def test_terminal_execution(self, harness):
        response = await harness.call(
            CommandType.TERMINAL_EXEC, {"command": "echo roundtrip", "timeout": 15}
        )
        assert response.success
        assert "roundtrip" in response.data["stdout"]
        assert response.data["exit_code"] == 0
        assert response.execution_time >= 0

    async def test_terminal_exit_code_propagates(self, harness):
        response = await harness.call(
            CommandType.TERMINAL_EXEC, {"command": "exit 5", "timeout": 15}
        )
        assert response.data["exit_code"] == 5

    async def test_monitor_listing(self, harness):
        response = await harness.call(CommandType.SCREENSHOT_MONITORS)
        assert response.success
        assert len(response.data["monitors"]) >= 1
        assert response.data["monitors"][0]["index"] == 0

    async def test_file_operations(self, harness, sandbox):
        target = sandbox / "roundtrip.txt"
        target.write_text("content over the wire\n")

        listing = await harness.call(CommandType.LIST_FILES, {"path": str(sandbox)})
        assert listing.success
        assert any(e["name"] == "roundtrip.txt" for e in listing.data["entries"])

        read = await harness.call(CommandType.READ_FILE, {"path": str(target)})
        assert read.success
        assert "content over the wire" in read.data["content"]

    async def test_failure_is_reported_not_raised(self, harness, sandbox):
        response = await harness.call(CommandType.READ_FILE, {"path": str(sandbox / "missing.txt")})
        assert not response.success
        assert "does not exist" in response.error

    async def test_denied_consent_yields_no_media(self, harness, monkeypatch):
        """A refused request must come back clean, with no recording attached.

        Consent is patched to a refusal: the suite must never open a real
        dialog or touch the camera or microphone.
        """
        from client.modules import media
        from client.modules.consent import ConsentResult

        async def _refuse(*args, **kwargs):
            return ConsentResult(False, "denied by test")

        monkeypatch.setattr(media, "request_consent", _refuse)

        response = await harness.call(CommandType.AUDIO_SESSION, {"duration": 1})
        assert response.success
        assert response.data["consent_granted"] is False
        assert not response.attachments

        response = await harness.call(CommandType.CAMERA_CAPTURE, {"camera_index": 0})
        assert response.success
        assert response.data["consent_granted"] is False
        assert not response.attachments


class TestLargePayloads:
    async def test_large_output_travels_as_an_attachment(self, harness):
        response = await harness.call(
            CommandType.TERMINAL_EXEC,
            {"command": "python3 -c \"print('A' * 20000)\"", "timeout": 30},
        )
        assert response.success
        assert len(response.data["stdout"]) >= 20000

    async def test_binary_attachment_survives(self, harness):
        response = await harness.call(CommandType.SCREENSHOT, {"monitor": 0, "quality": 30})
        if not response.success:
            pytest.skip(f"Screen capture unavailable here: {response.error}")
        images = [(name, data) for name, data in response.attachments if name.endswith(".jpg")]
        assert images, "no image attachment came back"
        name, data = images[0]
        # JPEG magic bytes prove the binary survived the round trip intact.
        assert data[:2] == b"\xff\xd8"
        assert len(data) > 1000


class TestSessionsOverTheWire:
    async def test_session_lifecycle(self, harness):
        start = await harness.call(
            CommandType.TERMINAL_EXEC,
            {"mode": "session_start", "session_id": "s-int", "idle_timeout": 120},
        )
        assert start.success and start.data["shell"]

        send = await harness.call(
            CommandType.TERMINAL_EXEC,
            {
                "mode": "session_send",
                "session_id": "s-int",
                "input": "echo WIRE_OK",
                "wait": 5,
            },
        )
        assert send.success
        assert "WIRE_OK" in send.data["output"]

        stop = await harness.call(
            CommandType.TERMINAL_EXEC,
            {"mode": "session_stop", "session_id": "s-int"},
        )
        assert stop.success

    async def test_unknown_session_fails_cleanly(self, harness):
        response = await harness.call(
            CommandType.TERMINAL_EXEC,
            {"mode": "session_send", "session_id": "ghost", "input": "x", "wait": 2},
        )
        assert not response.success
        assert "No such shell session" in response.error


class TestProtocolSecurity:
    async def test_command_for_another_device_is_ignored(self, harness):
        """An agent must never run a command addressed to a different device."""
        task = asyncio.create_task(
            harness.dispatcher.send_command(
                "some-other-device", CommandType.SYSTEM_INFO, timeout=1.5
            )
        )
        await harness.agent.serve_one()
        with pytest.raises(CommandTimeoutError):
            await task

    async def test_wrong_secret_cannot_decode_traffic(self, harness):
        message = Message(
            type=MessageType.COMMAND,
            device_id=harness.device_id,
            payload={"command": "system_info"},
        )
        encoded = encode_message(harness.agent.cipher, message)
        intruder = MessageCipher(generate_shared_secret())
        with pytest.raises(ValueError):
            decode_message(intruder, encoded.content)

    async def test_forged_device_token_is_rejected(self, harness):
        assert not harness.agent.cipher.verify_device_token(harness.device_id, "f" * 64)

    async def test_result_with_bad_auth_is_rejected(self, harness):
        """A reply that fails device authentication must not resolve a request."""
        task = asyncio.create_task(
            harness.dispatcher.send_command(harness.device_id, CommandType.SYSTEM_INFO, timeout=3)
        )
        raw = await harness.channel.to_agent.get()
        request = decode_message(harness.agent.cipher, raw.content)

        forged = Message(
            type=MessageType.COMMAND_RESULT,
            device_id=harness.device_id,
            reply_to=request.message_id,
            payload={"success": True, "data": {"pwned": True}, "auth": "0" * 64},
        )
        encoded = encode_message(harness.agent.cipher, forged)
        await harness.dispatcher.handle_incoming(FakeDiscordMessage(encoded.content, []))
        with pytest.raises(DeviceOfflineError, match="device authentication"):
            await task

    async def test_command_payload_is_opaque_on_the_wire(self, harness):
        task = asyncio.create_task(
            harness.dispatcher.send_command(
                harness.device_id,
                CommandType.TERMINAL_EXEC,
                {"command": "whoami --secret-flag"},
                timeout=3,
            )
        )
        raw = await harness.channel.to_agent.get()
        assert "whoami" not in raw.content
        assert "secret-flag" not in raw.content
        assert "terminal_exec" not in raw.content
        task.cancel()

    async def test_timeout_when_no_agent_answers(self, harness):
        with pytest.raises(CommandTimeoutError):
            await harness.dispatcher.send_command(
                harness.device_id, CommandType.SYSTEM_INFO, timeout=0.5
            )

    async def test_dispatch_without_channel_raises(self, shared_secret):
        dispatcher = CommandDispatcher(MessageCipher(shared_secret))
        with pytest.raises(DeviceOfflineError, match="Control channel"):
            await dispatcher.send_command("dev", CommandType.SYSTEM_INFO)


class TestConcurrency:
    async def test_concurrent_commands_do_not_cross(self, harness):
        """Replies must be matched to their own request, not another's."""
        commands = [
            (CommandType.TERMINAL_EXEC, {"command": f"echo marker{i}", "timeout": 15})
            for i in range(5)
        ]
        tasks = [
            asyncio.create_task(
                harness.dispatcher.send_command(harness.device_id, cmd, params, timeout=30)
            )
            for cmd, params in commands
        ]
        for _ in commands:
            await harness.agent.serve_one()
        results = await asyncio.gather(*tasks)

        outputs = sorted(r.data["stdout"].strip() for r in results)
        assert outputs == sorted(f"marker{i}" for i in range(5))
