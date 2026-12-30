"""Update management slash commands."""

from __future__ import annotations

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import COLOR_INFO, COLOR_WARNING, success_embed
from shared.protocol import CommandType


class UpdatesCog(BaseCog):
    """Checking for and installing agent updates from GitHub Releases."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="update", description="Check for and install an update")
    @app_commands.describe(
        device="Target device name",
        install="Install the update if one is available",
    )
    async def update(
        self,
        interaction: discord.Interaction,
        device: str | None = None,
        install: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.CHECK_UPDATE,
            "Check GitHub Releases for a newer version",
            timeout=90.0,
        )
        if response is None:
            return

        data = response.data or {}
        current = data.get("current_version", target.app_version)
        latest = data.get("latest_version")

        if not data.get("update_available"):
            embed = success_embed(
                "Up to date",
                f"**{target.device_name}** runs v{current}, which is the "
                f"newest version on the `{data.get('channel', 'stable')}` channel.",
            )
            if latest:
                embed.add_field(name="Latest release", value=f"v{latest}")
            await self.send_result(interaction, embed)
            return

        if not install:
            embed = discord.Embed(
                title="Update available",
                color=COLOR_WARNING,
                description=f"**{target.device_name}** can move from v{current} to **v{latest}**.",
            )
            embed.add_field(name="Asset", value=f"`{data.get('asset_name', '?')}`", inline=False)
            embed.add_field(name="Platform", value=data.get("platform_tag", "?"))
            embed.add_field(name="Channel", value=data.get("channel", "stable"))
            if data.get("release_notes"):
                notes = data["release_notes"][:900]
                embed.add_field(name="Release notes", value=f"```\n{notes}\n```", inline=False)
            embed.set_footer(text="Re-run with install:True to download, verify and install it.")
            await self.send_result(interaction, embed)
            return

        install_response = await self.dispatcher.send_command(
            target.device_id,
            CommandType.INSTALL_UPDATE,
            {"target_version": latest},
            timeout=300.0,
        )
        self.audit.record(
            action="install_update",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=target.device_id,
            device_name=target.device_name,
            success=install_response.success,
            detail=f"{current} -> {latest}",
        )

        if not install_response.success:
            await self._reply_error(
                interaction,
                "Update failed",
                f"**{target.device_name}** could not install v{latest}: "
                f"{install_response.error or 'unknown error'}\n\n"
                "The agent rolled back to the previous version.",
            )
            return

        install_data = install_response.data or {}
        embed = success_embed(
            "Update installed",
            f"**{target.device_name}** installed **v{latest}** and is restarting.",
        )
        embed.add_field(name="Previous version", value=f"v{current}")
        embed.add_field(
            name="SHA-256 verified", value="yes" if install_data.get("hash_verified") else "no"
        )
        embed.add_field(
            name="Backup kept at", value=f"`{install_data.get('backup_path', '?')}`", inline=False
        )
        await self.send_result(interaction, embed)

    @app_commands.command(name="update_all", description="Check every online device for updates")
    async def update_all(self, interaction: discord.Interaction) -> None:
        self.bot.access.check_interaction(interaction)
        devices = self.registry.online()
        if not devices:
            await interaction.response.send_message(
                embed=success_embed("No devices online", "Nothing to check.")
            )
            return

        await interaction.response.defer(thinking=True)
        embed = discord.Embed(title="Update check", color=COLOR_INFO)
        for target in devices:
            try:
                response = await self.dispatcher.send_command(
                    target.device_id, CommandType.CHECK_UPDATE, timeout=90.0
                )
            except Exception as exc:  # noqa: BLE001 - reported per device
                embed.add_field(name=target.device_name, value=f"check failed: {exc}", inline=False)
                continue

            if not response.success:
                embed.add_field(
                    name=target.device_name,
                    value=f"check failed: {response.error}",
                    inline=False,
                )
                continue

            data = response.data or {}
            if data.get("update_available"):
                value = (
                    f"v{data.get('current_version')} -> **v{data.get('latest_version')}** available"
                )
            else:
                value = f"v{data.get('current_version')} is up to date"
            embed.add_field(name=target.device_name, value=value, inline=False)

        embed.set_footer(text="Install with /update device:<name> install:True")
        await interaction.edit_original_response(embed=embed)

    @update.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(UpdatesCog(bot))
