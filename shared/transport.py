"""Wire format for bot <-> agent messages carried over a Discord channel.

Transport design
----------------
Both the bot and every client agent connect to the Discord gateway and share a
dedicated private "control channel". Commands and results travel through that
channel as Fernet-encrypted payloads, so no inbound port, public IP, port
forwarding or relay server is required on any managed machine.

Nothing readable is ever written to the channel: the message body is only a
protocol marker plus ciphertext. Anyone who can read the channel without the
shared secret sees opaque blobs.

Payloads that exceed Discord's message length limit are carried as a
``payload.rpcm`` attachment instead of in the message body.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from shared.crypto import MessageCipher
from shared.protocol import Message

PROTOCOL_MARKER = "RPCM1"
FILE_MARKER = "RPCM1-FILE"
PAYLOAD_FILENAME = "payload.rpcm"

# Discord's hard limit is 2000 characters; leave room for the marker and space.
MAX_INLINE_PAYLOAD = 1900


@dataclass
class EncodedMessage:
    """A protocol message ready to be sent to Discord."""

    content: str
    payload_file: bytes | None = None

    @property
    def needs_attachment(self) -> bool:
        return self.payload_file is not None

    def as_file_object(self) -> io.BytesIO:
        if self.payload_file is None:
            raise ValueError("Message has no attachment payload")
        return io.BytesIO(self.payload_file)


def encode_message(cipher: MessageCipher, message: Message) -> EncodedMessage:
    """Encrypt a message into a Discord-safe representation."""
    token = cipher.encrypt(message.to_json())
    if len(token) <= MAX_INLINE_PAYLOAD:
        return EncodedMessage(content=f"{PROTOCOL_MARKER} {token}")
    return EncodedMessage(
        content=FILE_MARKER,
        payload_file=token.encode("ascii"),
    )


def is_protocol_message(content: str) -> bool:
    stripped = content.strip()
    return stripped.startswith(PROTOCOL_MARKER)


def expects_attachment(content: str) -> bool:
    return content.strip() == FILE_MARKER


def decode_message(
    cipher: MessageCipher,
    content: str,
    attachment_bytes: bytes | None = None,
    max_age_seconds: int | None = 120,
) -> Message:
    """Decrypt a Discord message back into a protocol message.

    Raises ValueError if the content is not a valid, current protocol payload.
    """
    stripped = content.strip()
    if stripped == FILE_MARKER:
        if attachment_bytes is None:
            raise ValueError("Attachment payload missing")
        token = attachment_bytes.decode("ascii").strip()
    elif stripped.startswith(PROTOCOL_MARKER + " "):
        token = stripped[len(PROTOCOL_MARKER) + 1 :].strip()
    else:
        raise ValueError("Not a protocol message")

    plaintext = cipher.decrypt(token, max_age_seconds=max_age_seconds)
    return Message.from_json(plaintext)
