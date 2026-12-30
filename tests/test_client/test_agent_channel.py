"""Tests for the agent attaching to the control channel late.

The agent no longer refuses to start without a control channel: it connects
and waits, re-reading its config so it can pick up the id the co-hosted bot
writes after provisioning the server automatically.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import discord

from client.agent import RemotePCAgent
from shared.config import Config


def _agent(config: Config) -> RemotePCAgent:
    return RemotePCAgent(config, config.shared_secret)


def _fake_channel(name: str = "rpc-control") -> MagicMock:
    # spec= makes isinstance(channel, discord.TextChannel) pass.
    channel = MagicMock(spec=discord.TextChannel)
    channel.name = name
    return channel


def test_attaches_to_a_configured_channel(config):
    agent = _agent(config)  # fixture configures control_channel_id = 1234567890
    channel = _fake_channel()
    agent.get_channel = lambda cid: channel if cid == 1234567890 else None

    assert asyncio.run(agent._attach_control_channel()) is True
    assert agent.control_channel is channel


def test_reloads_id_written_after_the_agent_started(tmp_path: Path, shared_secret: str):
    path = tmp_path / "config.yaml"
    cfg = Config(path)
    cfg.set("security.shared_secret", shared_secret)
    agent = _agent(cfg)
    assert agent.control_channel_id is None

    # The co-hosted bot provisions the server and writes the id to the same file.
    Config(path).set("discord.control_channel_id", 999)

    channel = _fake_channel()
    agent.get_channel = lambda cid: channel if cid == 999 else None

    assert asyncio.run(agent._attach_control_channel()) is True
    assert agent.control_channel_id == 999
    assert agent.control_channel is channel


def test_returns_false_when_no_channel_is_known(tmp_path: Path, shared_secret: str):
    cfg = Config(tmp_path / "config.yaml")
    cfg.set("security.shared_secret", shared_secret)
    agent = _agent(cfg)
    agent.get_channel = lambda cid: None

    assert asyncio.run(agent._attach_control_channel()) is False
    assert agent.control_channel is None


def test_returns_false_when_channel_not_yet_visible(config):
    agent = _agent(config)
    agent.get_channel = lambda cid: None  # gateway has not cached it yet

    assert asyncio.run(agent._attach_control_channel()) is False
    assert agent.control_channel is None
