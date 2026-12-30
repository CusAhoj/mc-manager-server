"""The /help command."""

from __future__ import annotations

import discord
from discord import app_commands

from bot.cogs.base import BaseCog
from bot.formatting import COLOR_INFO

HELP_SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "Device management",
        [
            ("/devices", "List every registered computer"),
            ("/status", "Status of one computer"),
            ("/rename", "Rename a computer"),
            ("/restart", "Restart the client agent"),
            ("/update", "Check for and install an update"),
            ("/update_all", "Check every online device"),
            ("/version", "Show bot and agent versions"),
            ("/device_remove", "Remove a device from the registry"),
            ("/device_enable", "Enable or disable one device"),
            ("/killswitch", "Disable or re-enable all remote control at once"),
            ("/audit", "Recent command audit log"),
        ],
    ),
    (
        "Screen",
        [
            ("/screen", "Take a screenshot"),
            ("/screens", "List available monitors"),
            ("/screen_monitor", "Choose the default monitor"),
        ],
    ),
    (
        "System information",
        [
            ("/system", "Basic machine information"),
            ("/uptime", "How long the machine has run"),
            ("/cpu", "Processor load"),
            ("/ram", "Memory usage"),
            ("/disk", "Storage information"),
            ("/processes", "Running processes"),
        ],
    ),
    (
        "Remote terminal",
        [
            ("/terminal", "Run a PowerShell or zsh command"),
            ("/terminal_help", "Full terminal reference"),
            ("/terminal_start", "Open an interactive shell session"),
            ("/terminal_send", "Send a line to the session"),
            ("/terminal_stop", "Close the session"),
            ("/terminal_sessions", "List your open sessions"),
        ],
    ),
    (
        "Files and applications",
        [
            ("/list_files", "List a directory"),
            ("/read_file", "Read a text file"),
            ("/create_folder", "Create a directory"),
            ("/delete_file", "Delete a file or directory"),
            ("/move_file", "Move or rename"),
            ("/copy_file", "Copy"),
            ("/file_size", "Size of a file or directory"),
            ("/disk_usage", "Disk usage of a volume"),
            ("/open", "Open an application, file or URL"),
            ("/close_app", "Close an application"),
        ],
    ),
    (
        "Camera and microphone",
        [
            ("/camera", "Request a snapshot - needs local approval"),
            ("/audio", "Request a recording - needs local approval"),
        ],
    ),
    (
        "Server setup",
        [
            ("/setup_server", "Create and lock down the bot's channels"),
            ("/status_panel", "Post or refresh the live status panel"),
        ],
    ),
]


class HelpCog(BaseCog):
    @app_commands.command(name="help", description="List every available command")
    @app_commands.describe(section="Show only one section")
    @app_commands.choices(
        section=[app_commands.Choice(name=title, value=title) for title, _ in HELP_SECTIONS]
    )
    async def help_command(
        self, interaction: discord.Interaction, section: str | None = None
    ) -> None:
        if not self.bot.access.is_authorized(interaction.user.id):
            await interaction.response.send_message(
                "You are not authorized to use this bot.", ephemeral=True
            )
            return

        embed = discord.Embed(
            title="Remote PC Manager",
            description=(
                "Remote management of your own computers over Discord.\n"
                "Most commands take an optional `device:` option; with a single "
                "online machine it is chosen automatically."
            ),
            color=COLOR_INFO,
        )

        sections = [s for s in HELP_SECTIONS if s[0] == section] if section else HELP_SECTIONS
        for title, commands_list in sections:
            value = "\n".join(f"`{name}` - {desc}" for name, desc in commands_list)
            embed.add_field(name=title, value=value[:1024], inline=False)

        if not section:
            embed.add_field(
                name="Safety",
                value=(
                    "Camera and microphone always require approval at the "
                    "target machine and show a visible indicator. There is no "
                    "keylogging, no password collection and no hidden capture. "
                    "Every command is written to an audit log."
                ),
                inline=False,
            )
        embed.set_footer(text=f"Bot v{self.bot.app_version}")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(HelpCog(bot))
