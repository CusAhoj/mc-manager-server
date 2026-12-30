"""System information slash commands."""

from __future__ import annotations

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import (
    COLOR_INFO,
    COLOR_SUCCESS,
    COLOR_WARNING,
    format_bytes,
    format_duration,
    output_embed,
)
from shared.protocol import CommandType


def _usage_bar(percent: float, width: int = 20) -> str:
    filled = int(round(percent / 100 * width))
    filled = max(0, min(width, filled))
    return f"[{'#' * filled}{'-' * (width - filled)}] {percent:.1f}%"


def _load_color(percent: float) -> int:
    if percent >= 90:
        return 0xE74C3C
    if percent >= 70:
        return COLOR_WARNING
    return COLOR_SUCCESS


class SystemCog(BaseCog):
    """CPU, memory, disk, uptime and general machine information."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="system", description="Basic information about a device")
    @app_commands.describe(device="Target device name")
    async def system(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction, target, CommandType.SYSTEM_INFO, "Read system information"
        )
        if response is None:
            return

        info = response.data or {}
        embed = discord.Embed(title=f"System information: {target.device_name}", color=COLOR_INFO)
        embed.add_field(name="Hostname", value=info.get("hostname", "?"))
        embed.add_field(
            name="Operating system",
            value=f"{info.get('os_type', '?')} {info.get('os_version', '')}",
        )
        embed.add_field(name="Architecture", value=info.get("architecture", "?"))
        embed.add_field(name="CPU", value=info.get("cpu_model", "?"), inline=False)
        embed.add_field(
            name="Cores",
            value=f"{info.get('cpu_cores_physical', '?')} physical / "
            f"{info.get('cpu_cores_logical', '?')} logical",
        )
        embed.add_field(name="Memory", value=format_bytes(info.get("ram_total", 0)))
        embed.add_field(name="Uptime", value=format_duration(info.get("uptime_seconds", 0)))
        embed.add_field(name="Agent version", value=f"v{info.get('app_version', '?')}")
        embed.add_field(name="Python", value=info.get("python_version", "?"))
        if info.get("is_rosetta"):
            embed.add_field(
                name="Note",
                value="The agent is running under Rosetta 2 on Apple Silicon.",
                inline=False,
            )
        await self.send_result(interaction, embed)

    @app_commands.command(name="uptime", description="How long a device has been running")
    @app_commands.describe(device="Target device name")
    async def uptime(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(interaction, target, CommandType.UPTIME, "Read uptime")
        if response is None:
            return

        info = response.data or {}
        embed = discord.Embed(title=f"Uptime: {target.device_name}", color=COLOR_INFO)
        embed.add_field(
            name="System uptime",
            value=format_duration(info.get("system_uptime_seconds", 0)),
            inline=False,
        )
        embed.add_field(
            name="Agent uptime",
            value=format_duration(info.get("agent_uptime_seconds", 0)),
            inline=False,
        )
        embed.add_field(name="Booted at", value=info.get("boot_time", "?"), inline=False)
        await self.send_result(interaction, embed)

    @app_commands.command(name="cpu", description="Current processor load")
    @app_commands.describe(device="Target device name")
    async def cpu(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction, target, CommandType.CPU_USAGE, "Measure CPU load", timeout=20.0
        )
        if response is None:
            return

        info = response.data or {}
        total = float(info.get("total_percent", 0.0))
        embed = discord.Embed(title=f"CPU load: {target.device_name}", color=_load_color(total))
        embed.add_field(name="Total", value=f"`{_usage_bar(total)}`", inline=False)

        per_core = info.get("per_core_percent") or []
        if per_core:
            lines = [
                f"core {idx:>2}: {_usage_bar(float(value), 14)}"
                for idx, value in enumerate(per_core)
            ]
            embed.add_field(
                name="Per core", value=f"```\n{chr(10).join(lines)}\n```"[:1024], inline=False
            )
        if info.get("frequency_mhz"):
            embed.add_field(name="Frequency", value=f"{info['frequency_mhz']:.0f} MHz")
        if info.get("load_average"):
            avg = info["load_average"]
            embed.add_field(
                name="Load average (1/5/15 min)",
                value=f"{avg[0]:.2f} / {avg[1]:.2f} / {avg[2]:.2f}",
            )
        embed.add_field(name="Processes", value=str(info.get("process_count", "?")))
        await self.send_result(interaction, embed)

    @app_commands.command(name="ram", description="Memory usage")
    @app_commands.describe(device="Target device name")
    async def ram(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction, target, CommandType.RAM_USAGE, "Read memory usage"
        )
        if response is None:
            return

        info = response.data or {}
        percent = float(info.get("percent", 0.0))
        embed = discord.Embed(title=f"Memory: {target.device_name}", color=_load_color(percent))
        embed.add_field(name="Usage", value=f"`{_usage_bar(percent)}`", inline=False)
        embed.add_field(name="Total", value=format_bytes(info.get("total", 0)))
        embed.add_field(name="Used", value=format_bytes(info.get("used", 0)))
        embed.add_field(name="Available", value=format_bytes(info.get("available", 0)))

        if info.get("swap_total"):
            swap_percent = float(info.get("swap_percent", 0.0))
            embed.add_field(
                name="Swap",
                value=f"{format_bytes(info.get('swap_used', 0))} / "
                f"{format_bytes(info['swap_total'])} ({swap_percent:.1f}%)",
                inline=False,
            )

        top = info.get("top_processes") or []
        if top:
            lines = [f"{entry['name'][:28]:<28} {format_bytes(entry['rss']):>10}" for entry in top]
            embed.add_field(
                name="Top memory consumers",
                value=f"```\n{chr(10).join(lines)}\n```"[:1024],
                inline=False,
            )
        await self.send_result(interaction, embed)

    @app_commands.command(name="disk", description="Storage information")
    @app_commands.describe(device="Target device name")
    async def disk(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction, target, CommandType.DISK_USAGE, "Read storage information"
        )
        if response is None:
            return

        partitions = (response.data or {}).get("partitions", [])
        embed = discord.Embed(title=f"Storage: {target.device_name}", color=COLOR_INFO)
        if not partitions:
            embed.description = "No readable partitions were reported."
        for part in partitions[:12]:
            percent = float(part.get("percent", 0.0))
            embed.add_field(
                name=f"{part.get('mountpoint', '?')} ({part.get('fstype', '?')})",
                value=f"`{_usage_bar(percent, 14)}`\n"
                f"{format_bytes(part.get('used', 0))} used of "
                f"{format_bytes(part.get('total', 0))}\n"
                f"{format_bytes(part.get('free', 0))} free",
                inline=True,
            )
        await self.send_result(interaction, embed)

    @app_commands.command(name="processes", description="List running processes")
    @app_commands.describe(
        device="Target device name",
        sort_by="Sort key",
        limit="How many processes to list (1-100)",
        filter="Only show processes whose name contains this text",
    )
    @app_commands.choices(
        sort_by=[
            app_commands.Choice(name="CPU usage", value="cpu"),
            app_commands.Choice(name="Memory usage", value="memory"),
            app_commands.Choice(name="Name", value="name"),
            app_commands.Choice(name="PID", value="pid"),
        ]
    )
    async def processes(
        self,
        interaction: discord.Interaction,
        device: str | None = None,
        sort_by: str = "cpu",
        limit: int = 25,
        filter: str | None = None,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        limit = max(1, min(100, limit))
        response = await self.run_command(
            interaction,
            target,
            CommandType.PROCESSES,
            f"List processes (sorted by {sort_by})",
            params={"sort_by": sort_by, "limit": limit, "filter": filter},
            timeout=30.0,
        )
        if response is None:
            return

        info = response.data or {}
        entries = info.get("processes", [])
        header = f"{'PID':>7}  {'CPU%':>6}  {'MEM':>9}  NAME"
        lines = [header, "-" * len(header)]
        for entry in entries:
            lines.append(
                f"{entry.get('pid', 0):>7}  "
                f"{float(entry.get('cpu_percent') or 0.0):>6.1f}  "
                f"{format_bytes(entry.get('memory_rss') or 0):>9}  "
                f"{(entry.get('name') or '?')[:40]}"
            )
        body = "\n".join(lines)

        embed, files = output_embed(
            title=f"Processes: {target.device_name}",
            device_name=target.device_name,
            body=body,
            filename="processes.txt",
            fields={
                "Shown": f"{len(entries)} of {info.get('total_count', '?')}",
                "Sorted by": sort_by,
            },
        )
        await self.send_result(interaction, embed, files)

    @system.autocomplete("device")
    @uptime.autocomplete("device")
    @cpu.autocomplete("device")
    @ram.autocomplete("device")
    @disk.autocomplete("device")
    @processes.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(SystemCog(bot))
