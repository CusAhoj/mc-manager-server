"""Wire format encoding and decoding."""

from __future__ import annotations

import pytest

from shared.crypto import MessageCipher, generate_shared_secret
from shared.protocol import Message, MessageType
from shared.transport import (
    MAX_INLINE_PAYLOAD,
    PROTOCOL_MARKER,
    decode_message,
    encode_message,
    expects_attachment,
    is_protocol_message,
)


def _message(payload: dict | None = None) -> Message:
    return Message(
        type=MessageType.COMMAND,
        device_id="device-1",
        payload=payload or {"command": "system_info", "params": {}},
    )


def test_small_message_is_inline(cipher: MessageCipher):
    encoded = encode_message(cipher, _message())
    assert not encoded.needs_attachment
    assert encoded.content.startswith(PROTOCOL_MARKER)
    assert len(encoded.content) <= MAX_INLINE_PAYLOAD + len(PROTOCOL_MARKER) + 1


def test_large_message_uses_attachment(cipher: MessageCipher):
    encoded = encode_message(cipher, _message({"blob": "x" * 50_000}))
    assert encoded.needs_attachment
    assert expects_attachment(encoded.content)


def test_inline_roundtrip(cipher: MessageCipher):
    original = _message()
    encoded = encode_message(cipher, original)
    decoded = decode_message(cipher, encoded.content)
    assert decoded.message_id == original.message_id
    assert decoded.device_id == original.device_id
    assert decoded.payload == original.payload
    assert decoded.type is MessageType.COMMAND


def test_attachment_roundtrip(cipher: MessageCipher):
    original = _message({"blob": "y" * 50_000})
    encoded = encode_message(cipher, original)
    decoded = decode_message(cipher, encoded.content, encoded.payload_file)
    assert decoded.payload["blob"] == "y" * 50_000


def test_attachment_marker_without_payload_raises(cipher: MessageCipher):
    encoded = encode_message(cipher, _message({"blob": "z" * 50_000}))
    with pytest.raises(ValueError, match="Attachment payload missing"):
        decode_message(cipher, encoded.content, None)


def test_plaintext_is_not_a_protocol_message():
    assert not is_protocol_message("hello everyone")
    assert not is_protocol_message("")
    assert is_protocol_message(f"{PROTOCOL_MARKER} abc")


def test_non_protocol_content_raises(cipher: MessageCipher):
    with pytest.raises(ValueError, match="Not a protocol message"):
        decode_message(cipher, "just a chat message")


def test_foreign_secret_cannot_decode():
    sender = MessageCipher(generate_shared_secret())
    receiver = MessageCipher(generate_shared_secret())
    encoded = encode_message(sender, _message())
    with pytest.raises(ValueError):
        decode_message(receiver, encoded.content)


def test_payload_is_opaque_on_the_wire(cipher: MessageCipher):
    encoded = encode_message(
        cipher, _message({"command": "terminal_exec", "params": {"command": "whoami"}})
    )
    assert "terminal_exec" not in encoded.content
    assert "whoami" not in encoded.content


def test_reply_to_survives(cipher: MessageCipher):
    original = Message(
        type=MessageType.COMMAND_RESULT,
        device_id="device-1",
        reply_to="abc-123",
        payload={"success": True},
    )
    decoded = decode_message(cipher, encode_message(cipher, original).content)
    assert decoded.reply_to == "abc-123"
    assert decoded.type is MessageType.COMMAND_RESULT
