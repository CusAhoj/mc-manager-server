"""Tests for the bot's automatic-setup guard."""

from __future__ import annotations

from bot.bot import _auto_provision_blocker


class _Perms:
    def __init__(self, manage: bool):
        self.manage_channels = manage


class _Me:
    def __init__(self, manage: bool):
        self.guild_permissions = _Perms(manage)


class _Guild:
    def __init__(self, manage: bool = True):
        self.me = _Me(manage)
        self.name = "server"


def test_blocked_when_in_no_guilds():
    assert _auto_provision_blocker([]) is not None


def test_blocked_when_in_several_guilds():
    assert _auto_provision_blocker([_Guild(), _Guild()]) is not None


def test_blocked_without_manage_channels():
    assert _auto_provision_blocker([_Guild(manage=False)]) is not None


def test_blocked_when_member_is_missing():
    guild = _Guild()
    guild.me = None
    assert _auto_provision_blocker([guild]) is not None


def test_allowed_in_single_guild_with_permission():
    assert _auto_provision_blocker([_Guild(manage=True)]) is None
