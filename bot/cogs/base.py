"""Shared base for command cogs."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from bot.dispatcher import AgentResponse, CommandTimeoutError, DeviceOfflineError
from bot.formatting import error_embed, pending_embed
from bot.registry import RegisteredDevice
from shared.protocol import CommandType

if TYPE_CHECKING:
    from bot.bot import RemotePCBot

log = logging.getLogger("bot.cogs")


class BaseCog(commands.Cog):
    """Provides device resolution, dispatch and uniform error reporting."""

    def __init__(self, bot: RemotePCBot):
        self.bot = bot

    @property
    def registry(self):
        return self.bot.registry

    @property
    def dispatcher(self):
        return self.bot.dispatcher

    @property
    def audit(self):
        return self.bot.audit

    async def resolve_device(
        self, interaction: discord.Interaction, identifier: str | None
    ) -> RegisteredDevice | None:
        """Resolve a device argument, replying with an error if it fails.

        With no identifier, falls back to the only online device when there is
        exactly one, so single-machine setups need not name it every time.
        """
        if identifier:
            device = self.registry.resolve(identifier)
            if device is None:
                await self._reply_error(
                    interaction,
                    "Unknown device",
                    f"No device matches `{identifier}`. Run `/devices` to list them.",
                )
                return None
            return device

        online = self.registry.online()
        if len(online) == 1:
            return online[0]
        if not online:
            await self._reply_error(
                interaction,
                "No device available",
                "No device is online. Run `/devices` to see registered machines.",
            )
            return None
        await self._reply_error(
            interaction,
            "Device required",
            "Several devices are online, so you must name one with the "
            "`device` option. Run `/devices` to list them.",
        )
        return None

    async def run_command(
        self,
        interaction: discord.Interaction,
        device: RegisteredDevice,
        command: CommandType,
        operation_label: str,
        params: dict[str, Any] | None = None,
        timeout: float = 30.0,
        detail: str | None = None,
    ) -> AgentResponse | None:
        """Show the target and operation, dispatch, then return the result.

        Replies with an error embed and returns None on any failure.
        """
        if not device.enabled:
            await self._reply_error(
                interaction,
                "Device disabled",
                f"**{device.device_name}** is disabled. Re-enable it with "
                f"`/device_enable device:{device.device_name} enabled:True`.",
            )
            return None

        if not device.is_online:
            await self._reply_error(
                interaction,
                "Device offline",
                f"**{device.device_name}** is offline (last seen {device.last_seen_iso}).",
            )
            return None

        # Always show which machine is about to do what, before it happens.
        await self._ensure_response(
            interaction,
            embed=pending_embed(device.device_name, operation_label, detail),
        )

        self.audit.record(
            action=command.value,
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=device.device_id,
            device_name=device.device_name,
            detail=operation_label,
        )

        try:
            response = await self.dispatcher.send_command(
                device.device_id, command, params, timeout=timeout
            )
        except CommandTimeoutError as exc:
            await self._reply_error(
                interaction,
                "Timed out",
                f"**{device.device_name}** did not respond: {exc}",
            )
            return None
        except DeviceOfflineError as exc:
            await self._reply_error(interaction, "Device unreachable", str(exc))
            return None
        except discord.HTTPException as exc:
            log.exception("Discord error while dispatching %s", command.value)
            await self._reply_error(
                interaction, "Discord error", f"Could not send the command: {exc}"
            )
            return None

        if not response.success:
            await self._reply_error(
                interaction,
                "Command failed",
                f"**{device.device_name}** reported: {response.error or 'unknown error'}",
            )
            return None

        return response

    async def _ensure_response(self, interaction: discord.Interaction, **kwargs) -> None:
        if interaction.response.is_done():
            await interaction.edit_original_response(**kwargs)
        else:
            await interaction.response.send_message(**kwargs)

    async def _reply_error(
        self, interaction: discord.Interaction, title: str, message: str
    ) -> None:
        embed = error_embed(title, message)
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=embed, attachments=[])
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            log.exception("Failed to deliver error response")

    async def send_result(
        self,
        interaction: discord.Interaction,
        embed: discord.Embed,
        files: list[discord.File] | None = None,
    ) -> None:
        """Replace the pending embed with the final result."""
        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=embed, attachments=files or [])
            else:
                await interaction.response.send_message(embed=embed, files=files or [])
        except discord.HTTPException:
            log.exception("Failed to deliver command result")
