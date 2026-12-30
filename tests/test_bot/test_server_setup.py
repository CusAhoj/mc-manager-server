"""Regression tests for channel provisioning.

A live run showed guild.create_text_channel rejects overwrites=None with
TypeError; the commands channel passes no overwrites, so _ensure_channel must
omit the argument rather than pass a null. These fakes mimic that strictness.
"""

from __future__ import annotations

import asyncio

import pytest

from bot.cogs.server_setup import ServerSetupCog


class FakeChannel:
    def __init__(self, name: str):
        self.name = name
        self.edited: dict | None = None

    async def edit(self, **kwargs):
        if "overwrites" in kwargs and kwargs["overwrites"] is None:
            raise TypeError("overwrites parameter expects a dict.")
        self.edited = kwargs

    async def delete(self, **kwargs):
        pass


class FakeGuild:
    def __init__(self, existing: list[FakeChannel] | None = None):
        self.text_channels: list[FakeChannel] = existing or []
        self.created: list[tuple[str, dict]] = []

    async def create_text_channel(self, name: str, **kwargs):
        if "overwrites" in kwargs and kwargs["overwrites"] is None:
            raise TypeError("overwrites parameter expects a dict.")
        chan = FakeChannel(name)
        self.created.append((name, kwargs))
        self.text_channels.append(chan)
        return chan


@pytest.fixture
def cog() -> ServerSetupCog:
    return ServerSetupCog(bot=None)


def test_create_without_overwrites_omits_the_argument(cog):
    guild = FakeGuild()
    chan = asyncio.run(
        cog._ensure_channel(
            guild,
            category=None,
            name="rpc-commands",
            recreate=False,
            report={},
            overwrites=None,
            topic="t",
        )
    )
    assert chan.name == "rpc-commands"
    _, kwargs = guild.created[0]
    assert "overwrites" not in kwargs  # must not pass overwrites=None


def test_create_with_overwrites_passes_them(cog):
    guild = FakeGuild()
    overwrites = {"role": "value"}
    asyncio.run(
        cog._ensure_channel(
            guild,
            category=None,
            name="rpc-control",
            recreate=False,
            report={},
            overwrites=overwrites,
            topic="t",
        )
    )
    _, kwargs = guild.created[0]
    assert kwargs["overwrites"] == overwrites


def test_existing_channel_reused_without_null_overwrites(cog):
    existing = FakeChannel("rpc-commands")
    guild = FakeGuild(existing=[existing])
    chan = asyncio.run(
        cog._ensure_channel(
            guild,
            category=None,
            name="rpc-commands",
            recreate=False,
            report={},
            overwrites=None,
            topic="t",
        )
    )
    assert chan is existing
    assert existing.edited is not None
    assert "overwrites" not in existing.edited
