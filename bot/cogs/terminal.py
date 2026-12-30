"""Remote terminal slash commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import (
    COLOR_INFO,
    COLOR_WARNING,
    error_embed,
    output_embed,
    success_embed,
    terminal_result,
)
from shared.protocol import CommandType

log = logging.getLogger("bot.cogs.terminal")

MAX_COMMAND_LENGTH = 1500


class TerminalCog(BaseCog):
    """One-shot command execution and interactive shell sessions."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="terminal", description="Run a shell command on a device")
    @app_commands.describe(
        device="Target device name",
        command="Command to run (PowerShell on Windows, zsh on macOS)",
        timeout="Timeout in seconds (1-300)",
        working_dir="Directory to run the command in",
    )
    async def terminal(
        self,
        interaction: discord.Interaction,
        command: str,
        device: str | None = None,
        timeout: int = 60,
        working_dir: str | None = None,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        if len(command) > MAX_COMMAND_LENGTH:
            await interaction.response.send_message(
                embed=error_embed(
                    "Command too long",
                    f"The command is {len(command)} characters; the limit is "
                    f"{MAX_COMMAND_LENGTH}. Put long scripts in a file and run that.",
                ),
                ephemeral=True,
            )
            return

        timeout = max(1, min(300, timeout))
        shell_name = "PowerShell" if target.os_type == "Windows" else "zsh"

        response = await self.run_command(
            interaction,
            target,
            CommandType.TERMINAL_EXEC,
            f"Run a {shell_name} command",
            params={
                "command": command,
                "timeout": timeout,
                "working_dir": working_dir,
            },
            timeout=timeout + 15.0,
            detail=command,
        )
        if response is None:
            return

        data = response.data or {}
        embed, files = terminal_result(
            device_name=target.device_name,
            command=command,
            stdout=data.get("stdout", ""),
            stderr=data.get("stderr", ""),
            exit_code=int(data.get("exit_code", response.exit_code)),
            execution_time=response.execution_time,
            shell=data.get("shell", shell_name),
        )
        await self.send_result(interaction, embed, files)

    @app_commands.command(name="terminal_help", description="Explain the remote terminal commands")
    async def terminal_help(self, interaction: discord.Interaction) -> None:
        self.bot.access.check_interaction(interaction)
        embed = discord.Embed(
            title="Remote terminal reference",
            color=COLOR_INFO,
            description=(
                "Commands run as the user account that owns the agent process. "
                "Windows uses PowerShell, macOS uses zsh."
            ),
        )
        embed.add_field(
            name="One-shot execution",
            value=(
                '`/terminal command:"..." device:Main-PC [timeout] [working_dir]`\n'
                "Returns stdout, stderr, exit code, duration and the device name."
            ),
            inline=False,
        )
        embed.add_field(
            name="Interactive session",
            value=(
                "`/terminal_start device:Main-PC` - open a shell session\n"
                '`/terminal_send input:"cd ~/Projects"` - send a line to it\n'
                "`/terminal_stop` - close the session\n"
                "Sessions are per device and per user, so two devices never "
                "share one shell. They expire automatically when idle."
            ),
            inline=False,
        )
        embed.add_field(
            name="File operations",
            value=(
                "`/list_files` `/create_folder` `/delete_file` `/move_file` "
                "`/copy_file` `/read_file` `/file_size` `/disk_usage`"
            ),
            inline=False,
        )
        embed.add_field(
            name="Applications",
            value='`/open path_or_app:"..."` `/close_app name:"..."` `/processes`',
            inline=False,
        )
        embed.add_field(
            name="Output handling",
            value=(
                "Short output appears in the embed. Output over ~1400 "
                "characters is attached as a `.txt` file."
            ),
            inline=False,
        )
        embed.add_field(
            name="Safety",
            value=(
                "A small set of destructive commands (recursive deletion of a "
                "filesystem root, disk formatting, fork bombs) is refused by "
                "the agent. `/killswitch enable:False` stops every remote "
                "command instantly."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="terminal_start", description="Open an interactive shell session")
    @app_commands.describe(
        device="Target device name", idle_timeout="Idle timeout in seconds (30-1800)"
    )
    async def terminal_start(
        self,
        interaction: discord.Interaction,
        device: str | None = None,
        idle_timeout: int = 300,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        idle_timeout = max(30, min(1800, idle_timeout))
        session_key = self.bot.sessions.key(interaction.user.id, target.device_id)

        response = await self.run_command(
            interaction,
            target,
            CommandType.TERMINAL_EXEC,
            "Open an interactive shell session",
            params={
                "mode": "session_start",
                "session_id": session_key,
                "idle_timeout": idle_timeout,
            },
            timeout=30.0,
        )
        if response is None:
            return

        data = response.data or {}
        self.bot.sessions.open(
            user_id=interaction.user.id,
            device_id=target.device_id,
            device_name=target.device_name,
            session_id=session_key,
        )
        embed = success_embed(
            "Shell session open",
            f"An interactive **{data.get('shell', 'shell')}** session is "
            f"running on **{target.device_name}**.\n\n"
            f"Send input with `/terminal_send`, close it with `/terminal_stop`.\n"
            f"It closes itself after {idle_timeout}s of inactivity.",
        )
        embed.add_field(name="Session", value=f"`{session_key}`", inline=False)
        embed.add_field(name="Working directory", value=data.get("cwd", "?"), inline=False)
        await self.send_result(interaction, embed)

    @app_commands.command(
        name="terminal_send", description="Send input to an interactive shell session"
    )
    @app_commands.describe(
        input="Line to send to the shell",
        device="Target device (needed when you have sessions on several devices)",
        wait="Seconds to wait for output (1-120)",
    )
    async def terminal_send(
        self,
        interaction: discord.Interaction,
        input: str,
        device: str | None = None,
        wait: int = 10,
    ) -> None:
        self.bot.access.check_interaction(interaction)

        session = self.bot.sessions.resolve(interaction.user.id, device)
        if session is None:
            await interaction.response.send_message(
                embed=self._no_session_embed(interaction.user.id, device),
                ephemeral=True,
            )
            return

        target = self.registry.get(session.device_id)
        if target is None:
            self.bot.sessions.close(session.session_id)
            await interaction.response.send_message(
                embed=error_embed(
                    "Device gone",
                    "The device for this session is no longer registered.",
                ),
                ephemeral=True,
            )
            return

        wait = max(1, min(120, wait))
        response = await self.run_command(
            interaction,
            target,
            CommandType.TERMINAL_EXEC,
            "Send input to the shell session",
            params={
                "mode": "session_send",
                "session_id": session.session_id,
                "input": input,
                "wait": wait,
            },
            timeout=wait + 20.0,
            detail=input,
        )
        if response is None:
            return

        data = response.data or {}
        if data.get("session_closed"):
            self.bot.sessions.close(session.session_id)

        embed, files = output_embed(
            title=f"Shell session: {target.device_name}",
            device_name=target.device_name,
            body=data.get("output", ""),
            filename="session_output.txt",
            fields={
                "Input": f"`{input[:200]}`",
                "Session": f"`{session.session_id}`",
            },
        )
        if data.get("session_closed"):
            embed.add_field(
                name="Note", value="The shell exited; the session is closed.", inline=False
            )
        await self.send_result(interaction, embed, files)

    @app_commands.command(name="terminal_stop", description="Close an interactive shell session")
    @app_commands.describe(device="Target device name")
    async def terminal_stop(
        self, interaction: discord.Interaction, device: str | None = None
    ) -> None:
        self.bot.access.check_interaction(interaction)

        session = self.bot.sessions.resolve(interaction.user.id, device)
        if session is None:
            await interaction.response.send_message(
                embed=self._no_session_embed(interaction.user.id, device),
                ephemeral=True,
            )
            return

        target = self.registry.get(session.device_id)
        if target is None:
            self.bot.sessions.close(session.session_id)
            await interaction.response.send_message(
                embed=success_embed("Session closed", "The device was already gone.")
            )
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.TERMINAL_EXEC,
            "Close the interactive shell session",
            params={"mode": "session_stop", "session_id": session.session_id},
            timeout=20.0,
        )
        self.bot.sessions.close(session.session_id)
        if response is None:
            return

        await self.send_result(
            interaction,
            success_embed(
                "Session closed",
                f"The shell session on **{target.device_name}** was terminated.",
            ),
        )

    @app_commands.command(name="terminal_sessions", description="List your open shell sessions")
    async def terminal_sessions(self, interaction: discord.Interaction) -> None:
        self.bot.access.check_interaction(interaction)
        sessions = self.bot.sessions.for_user(interaction.user.id)
        if not sessions:
            await interaction.response.send_message(
                embed=success_embed(
                    "No open sessions",
                    "Start one with `/terminal_start device:<name>`.",
                ),
                ephemeral=True,
            )
            return

        embed = discord.Embed(title="Your shell sessions", color=COLOR_WARNING)
        for session in sessions:
            embed.add_field(
                name=session.device_name,
                value=f"Session `{session.session_id}`\nOpened: <t:{int(session.opened_at)}:R>",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    def _no_session_embed(self, user_id: int, device: str | None) -> discord.Embed:
        sessions = self.bot.sessions.for_user(user_id)
        if not sessions:
            return error_embed(
                "No open session",
                "You have no interactive shell session. Open one with "
                "`/terminal_start device:<name>`.",
            )
        names = ", ".join(f"**{s.device_name}**" for s in sessions)
        if device:
            return error_embed(
                "No session on that device",
                f"You have no session on `{device}`. Your open sessions: {names}.",
            )
        return error_embed(
            "Device required",
            f"You have sessions on several devices ({names}), so name one "
            "with the `device` option.",
        )

    @terminal.autocomplete("device")
    @terminal_start.autocomplete("device")
    @terminal_send.autocomplete("device")
    @terminal_stop.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(TerminalCog(bot))
