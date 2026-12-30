"""Guild setup and the live status panel.

/setup_server creates the category and channels the bot needs and locks the
control channel down so only the bot can read it. The status panel is a single
embed that is edited in place, so the channel does not fill with messages.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import discord
from discord import app_commands

from bot.cogs.base import BaseCog
from bot.formatting import COLOR_ERROR, COLOR_INFO, COLOR_SUCCESS, error_embed, success_embed

log = logging.getLogger("bot.cogs.server_setup")

CATEGORY_NAME = "Remote PC Manager"
CONTROL_CHANNEL_NAME = "rpc-control"
STATUS_CHANNEL_NAME = "rpc-status"
COMMAND_CHANNEL_NAME = "rpc-commands"


class ServerSetupCog(BaseCog):
    """Automatic guild provisioning and the online status panel."""

    @app_commands.command(
        name="setup_server",
        description="Create the channels this bot needs and lock them down",
    )
    @app_commands.describe(
        recreate="Recreate channels even if they already exist",
    )
    async def setup_server(self, interaction: discord.Interaction, recreate: bool = False) -> None:
        self.bot.access.check_interaction(interaction)

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                embed=error_embed(
                    "Server required",
                    "Run this inside the Discord server you want to set up, "
                    "not in a direct message.",
                ),
                ephemeral=True,
            )
            return

        me = guild.me
        if me is None or not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                embed=error_embed(
                    "Missing permission",
                    "The bot needs the **Manage Channels** permission to "
                    "create these channels. Grant it in Server Settings, or "
                    "re-invite the bot with the recommended permission set.",
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True, ephemeral=True)

        try:
            report = await self._provision(guild, recreate)
        except discord.Forbidden:
            await interaction.edit_original_response(
                embed=error_embed(
                    "Permission denied",
                    "Discord refused the channel changes. Check that the bot's "
                    "role is high enough in the role list and has Manage Channels.",
                )
            )
            return
        except discord.HTTPException as exc:
            await interaction.edit_original_response(
                embed=error_embed("Discord error", f"Setup failed: {exc}")
            )
            return

        self.audit.record(
            action="setup_server",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            detail=f"guild {guild.id}",
        )

        embed = success_embed(
            "Server configured",
            "The bot created and locked down its channels.",
        )
        for name, value in report.items():
            embed.add_field(name=name, value=value, inline=False)
        embed.add_field(
            name="Next step",
            value=(
                "Copy the control channel id below into every machine's "
                "`config.yaml` as `discord.control_channel_id`, then start the "
                "agents. The setup wizard asks for it too."
            ),
            inline=False,
        )
        embed.add_field(
            name="Control channel id",
            value=f"`{self.bot.control_channel_id}`",
            inline=False,
        )
        await interaction.edit_original_response(embed=embed)

        await self.bot.refresh_status_panel(force=True)

    async def provision(self, guild: discord.Guild, recreate: bool = False) -> dict[str, str]:
        """Public entry point so the bot can auto-provision on first run."""
        return await self._provision(guild, recreate)

    async def _provision(self, guild: discord.Guild, recreate: bool) -> dict[str, str]:
        report: dict[str, str] = {}

        category = discord.utils.get(guild.categories, name=CATEGORY_NAME)
        if category is None:
            category = await guild.create_category(CATEGORY_NAME, reason="Remote PC Manager setup")
            report["Category"] = f"created **{CATEGORY_NAME}**"
        else:
            report["Category"] = f"reused **{CATEGORY_NAME}**"

        # The control channel carries encrypted traffic; hide it from everyone
        # but the bot so the channel list stays clean and nothing leaks.
        control_overwrites = {
            guild.default_role: discord.PermissionOverwrite(
                read_messages=False, send_messages=False
            ),
            guild.me: discord.PermissionOverwrite(
                read_messages=True,
                send_messages=True,
                attach_files=True,
                read_message_history=True,
                manage_messages=True,
            ),
        }

        control = await self._ensure_channel(
            guild,
            category,
            CONTROL_CHANNEL_NAME,
            recreate,
            report,
            overwrites=control_overwrites,
            topic="Encrypted agent traffic. Do not post here.",
        )
        self.bot.set_control_channel(control)
        self.bot.config.set("discord.control_channel_id", control.id)

        status = await self._ensure_channel(
            guild,
            category,
            STATUS_CHANNEL_NAME,
            recreate,
            report,
            overwrites={
                guild.default_role: discord.PermissionOverwrite(send_messages=False),
                guild.me: discord.PermissionOverwrite(
                    read_messages=True, send_messages=True, embed_links=True
                ),
            },
            topic="Live status of the bot and every registered device.",
        )
        self.bot.status_channel_id = status.id
        self.bot.config.set("discord.status_channel_id", status.id)

        commands_channel = await self._ensure_channel(
            guild,
            category,
            COMMAND_CHANNEL_NAME,
            recreate,
            report,
            overwrites=None,
            topic="Run the slash commands here.",
        )
        self.bot.config.set("discord.command_channel_id", commands_channel.id)

        report["Channels"] = (
            f"{control.mention} (encrypted transport, bot only)\n"
            f"{status.mention} (live status panel)\n"
            f"{commands_channel.mention} (run commands here)"
        )
        return report

    async def _ensure_channel(
        self,
        guild: discord.Guild,
        category: discord.CategoryChannel,
        name: str,
        recreate: bool,
        report: dict[str, str],
        overwrites: dict | None,
        topic: str,
    ) -> discord.TextChannel:
        existing = discord.utils.get(guild.text_channels, name=name)
        if existing is not None and recreate:
            await existing.delete(reason="Remote PC Manager setup: recreate")
            existing = None
        if existing is not None:
            # Keep category and topic current; only touch overwrites when we
            # actually have some (passing None/{} would clear them).
            edit_kwargs: dict = {"category": category, "topic": topic}
            if overwrites:
                edit_kwargs["overwrites"] = overwrites
            await existing.edit(**edit_kwargs)
            return existing
        # discord.py rejects overwrites=None, so omit it entirely when there
        # are none rather than passing a null.
        create_kwargs: dict = {
            "category": category,
            "topic": topic,
            "reason": "Remote PC Manager setup",
        }
        if overwrites:
            create_kwargs["overwrites"] = overwrites
        return await guild.create_text_channel(name, **create_kwargs)

    @app_commands.command(name="status_panel", description="Post or refresh the live status panel")
    async def status_panel(self, interaction: discord.Interaction) -> None:
        self.bot.access.check_interaction(interaction)
        if self.bot.status_channel_id is None:
            await interaction.response.send_message(
                embed=error_embed(
                    "No status channel",
                    "Run `/setup_server` first, or set "
                    "`discord.status_channel_id` in the bot config.",
                ),
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True, ephemeral=True)
        await self.bot.refresh_status_panel(force=True)
        await interaction.edit_original_response(
            embed=success_embed(
                "Status panel refreshed",
                f"Updated the panel in <#{self.bot.status_channel_id}>.",
            )
        )


def build_status_embed(bot) -> discord.Embed:
    """The live panel: bot state plus every device's current status."""
    devices = bot.registry.all()
    online = [d for d in devices if d.is_online]

    if not bot.access.remote_enabled:
        color = COLOR_ERROR
        state = "Remote control DISABLED (killswitch active)"
    elif online:
        color = COLOR_SUCCESS
        state = "Online"
    else:
        color = COLOR_INFO
        state = "Online - no agents connected"

    embed = discord.Embed(
        title="Remote PC Manager",
        description=f"**Bot status:** {state}",
        color=color,
        timestamp=datetime.now(UTC),
    )
    embed.add_field(name="Bot version", value=f"v{bot.app_version}")
    embed.add_field(name="Devices online", value=f"{len(online)}/{len(devices)}")
    embed.add_field(name="Started", value=f"<t:{int(bot.started_at)}:R>")

    if devices:
        lines = []
        for device in devices:
            if not device.enabled:
                marker = "[DISABLED]"
            elif device.is_online:
                marker = "[ONLINE]  "
            else:
                marker = "[OFFLINE] "
            lines.append(
                f"{marker} {device.device_name} - {device.os_type} "
                f"{device.os_version} - v{device.app_version}"
            )
        embed.add_field(
            name="Devices", value=f"```\n{chr(10).join(lines)[:1000]}\n```", inline=False
        )
    else:
        embed.add_field(
            name="Devices",
            value="No agents registered yet. Install the client on a machine "
            "and start it; registration is automatic.",
            inline=False,
        )

    embed.set_footer(text="Updated automatically every 60 seconds")
    return embed


async def setup(bot) -> None:
    await bot.add_cog(ServerSetupCog(bot))
