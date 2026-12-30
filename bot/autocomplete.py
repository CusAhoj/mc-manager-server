"""Shared autocomplete helpers for device selection."""

from __future__ import annotations

import discord
from discord import app_commands

from bot.registry import DeviceRegistry


def device_autocomplete(registry: DeviceRegistry):
    """Build a device-name autocomplete bound to a registry."""

    async def autocomplete(
        interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        current_lower = current.lower()
        choices = []
        for device in registry.all():
            if current_lower and current_lower not in device.device_name.lower():
                continue
            marker = "online" if device.is_online else "offline"
            label = f"{device.device_name} ({device.os_type}, {marker})"
            choices.append(app_commands.Choice(name=label[:100], value=device.device_name))
            if len(choices) >= 25:
                break
        return choices

    return autocomplete
