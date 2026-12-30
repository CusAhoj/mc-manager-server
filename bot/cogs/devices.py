"""Device management slash commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import (
    COLOR_INFO,
    device_list_embed,
    device_status_embed,
    error_embed,
    success_embed,
)
from shared.protocol import CommandType

log = logging.getLogger("bot.cogs.devices")


class DevicesCog(BaseCog):
    """Registration, naming, status and lifecycle of managed machines."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="devices", description="List all registered computers")
    async def devices(self, interaction: discord.Interaction) -> None:
        self.bot.access.check_interaction(interaction)
        await interaction.response.send_message(embed=device_list_embed(self.registry.all()))

    @app_commands.command(name="status", description="Show the status of one computer")
    @app_commands.describe(device="Target device name")
    async def status(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return
        await interaction.response.send_message(embed=device_status_embed(target))

    @app_commands.command(name="rename", description="Rename a registered computer")
    @app_commands.describe(device="Current device name", new_name="New device name")
    async def rename(self, interaction: discord.Interaction, device: str, new_name: str) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        cleaned = new_name.strip()
        if not cleaned or len(cleaned) > 64:
            await interaction.response.send_message(
                embed=error_embed("Invalid name", "The name must be 1-64 characters long."),
                ephemeral=True,
            )
            return

        old_name = target.device_name
        try:
            self.registry.rename(target.device_id, cleaned)
        except ValueError as exc:
            await interaction.response.send_message(
                embed=error_embed("Name already taken", str(exc)), ephemeral=True
            )
            return

        self.audit.record(
            action="rename",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=target.device_id,
            device_name=cleaned,
            detail=f"{old_name} -> {cleaned}",
        )
        await interaction.response.send_message(
            embed=success_embed("Device renamed", f"**{old_name}** is now **{cleaned}**.")
        )

    @app_commands.command(name="restart", description="Restart the client agent on a computer")
    @app_commands.describe(device="Target device name")
    async def restart(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.RESTART_CLIENT,
            "Restart the client agent",
            timeout=15.0,
        )
        if response is None:
            return

        await self.send_result(
            interaction,
            success_embed(
                "Restart requested",
                f"**{target.device_name}** is restarting its agent. "
                "It should reappear as online within about a minute.",
            ),
        )

    @app_commands.command(name="version", description="Show agent and bot versions")
    @app_commands.describe(device="Target device name")
    async def version(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        embed = discord.Embed(title="Versions", color=COLOR_INFO)
        embed.add_field(name="Bot", value=f"v{self.bot.app_version}", inline=False)

        if device:
            target = self.registry.resolve(device)
            if target is None:
                await interaction.response.send_message(
                    embed=error_embed("Unknown device", f"No device matches `{device}`."),
                    ephemeral=True,
                )
                return
            embed.add_field(
                name=target.device_name,
                value=f"v{target.app_version} ({target.os_type} {target.architecture})",
                inline=False,
            )
        else:
            for registered in self.registry.all():
                embed.add_field(
                    name=registered.device_name,
                    value=f"v{registered.app_version} "
                    f"({registered.os_type} {registered.architecture})",
                    inline=False,
                )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="device_remove", description="Remove a device from the registry")
    @app_commands.describe(device="Device to remove", confirm="Set to True to confirm removal")
    async def device_remove(
        self, interaction: discord.Interaction, device: str, confirm: bool = False
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = self.registry.resolve(device)
        if target is None:
            await interaction.response.send_message(
                embed=error_embed("Unknown device", f"No device matches `{device}`."),
                ephemeral=True,
            )
            return

        if not confirm:
            await interaction.response.send_message(
                embed=error_embed(
                    "Confirmation required",
                    f"This removes **{target.device_name}** "
                    f"(`{target.device_id}`) from the registry.\n\n"
                    f"Re-run with `confirm:True` to proceed.\n\n"
                    "Note: a running agent re-registers itself. Stop or "
                    "uninstall the agent first, or disable the device with "
                    "`/device_enable`.",
                ),
                ephemeral=True,
            )
            return

        self.registry.remove(target.device_id)
        self.audit.record(
            action="device_remove",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=target.device_id,
            device_name=target.device_name,
        )
        await interaction.response.send_message(
            embed=success_embed(
                "Device removed",
                f"**{target.device_name}** was removed from the registry.",
            )
        )

    @app_commands.command(
        name="device_enable", description="Enable or disable remote control of a device"
    )
    @app_commands.describe(device="Target device", enabled="Allow remote commands")
    async def device_enable(
        self, interaction: discord.Interaction, device: str, enabled: bool
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = self.registry.resolve(device)
        if target is None:
            await interaction.response.send_message(
                embed=error_embed("Unknown device", f"No device matches `{device}`."),
                ephemeral=True,
            )
            return

        self.registry.set_enabled(target.device_id, enabled)
        self.audit.record(
            action="device_enable" if enabled else "device_disable",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=target.device_id,
            device_name=target.device_name,
        )
        state = "enabled" if enabled else "disabled"
        await interaction.response.send_message(
            embed=success_embed(
                f"Device {state}",
                f"Remote control of **{target.device_name}** is now {state}.",
            )
        )

    @app_commands.command(
        name="killswitch",
        description="Immediately disable or re-enable all remote control",
    )
    @app_commands.describe(enable="True re-enables remote control, False disables it")
    async def killswitch(self, interaction: discord.Interaction, enable: bool) -> None:
        # Deliberately checked before the killswitch state itself, so the
        # command still works while remote control is off.
        if not self.bot.access.is_authorized(interaction.user.id):
            await interaction.response.send_message(
                embed=error_embed(
                    "Not authorized", "You are not in the authorized user allowlist."
                ),
                ephemeral=True,
            )
            return

        self.bot.access.remote_enabled = enable
        self.audit.record(
            action="killswitch_on" if enable else "killswitch_off",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
        )
        if enable:
            embed = success_embed("Remote control enabled", "All commands are accepted again.")
        else:
            embed = error_embed(
                "Remote control disabled",
                "All remote commands are now refused. Agents stay connected "
                "but will not execute anything.\n\n"
                "Re-enable with `/killswitch enable:True`.",
            )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="audit", description="Show the recent command audit log")
    @app_commands.describe(count="Number of entries to show (1-50)")
    async def audit_cmd(self, interaction: discord.Interaction, count: int = 15) -> None:
        self.bot.access.check_interaction(interaction)
        count = max(1, min(50, count))
        entries = self.audit.tail(count)
        if not entries:
            await interaction.response.send_message(
                embed=success_embed("Audit log", "No entries recorded yet.")
            )
            return

        lines = []
        for entry in entries:
            marker = "ok " if entry.get("success") else "FAIL"
            timestamp = (entry.get("timestamp") or "")[:19].replace("T", " ")
            lines.append(
                f"[{marker}] {timestamp} {entry.get('action')} "
                f"user={entry.get('user_name') or '-'} "
                f"device={entry.get('device_name') or '-'}"
            )
        body = "\n".join(lines)
        embed = discord.Embed(
            title=f"Audit log (last {len(entries)})",
            description=f"```\n{body[:3800]}\n```",
            color=COLOR_INFO,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # Bind autocomplete to every command that takes a device name.
    @status.autocomplete("device")
    @rename.autocomplete("device")
    @restart.autocomplete("device")
    @version.autocomplete("device")
    @device_remove.autocomplete("device")
    @device_enable.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(DevicesCog(bot))
