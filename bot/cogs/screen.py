"""Screen capture slash commands."""

from __future__ import annotations

import io
import logging

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import (
    COLOR_INFO,
    error_embed,
    format_bytes,
    success_embed,
)
from shared.protocol import CommandType

log = logging.getLogger("bot.cogs.screen")


class ScreenCog(BaseCog):
    """Screenshots of authorized devices."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="screen", description="Take a screenshot of a device")
    @app_commands.describe(
        device="Target device name",
        monitor="Monitor index to capture (omit to use the device's selected monitor)",
        quality="JPEG quality, 1-95; lower means a smaller file",
    )
    async def screen(
        self,
        interaction: discord.Interaction,
        device: str | None = None,
        monitor: int | None = None,
        quality: int = 80,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        if not self.bot.screenshot_cooldown.check(target.device_id):
            remaining = self.bot.screenshot_cooldown.remaining(target.device_id)
            await interaction.response.send_message(
                embed=error_embed(
                    "Cooling down",
                    f"Wait {remaining:.0f}s before capturing **{target.device_name}** again.",
                ),
                ephemeral=True,
            )
            return

        quality = max(1, min(95, quality))
        monitor_index = target.selected_monitor if monitor is None else monitor

        response = await self.run_command(
            interaction,
            target,
            CommandType.SCREENSHOT,
            f"Capture monitor {monitor_index}",
            params={"monitor": monitor_index, "quality": quality},
            timeout=45.0,
        )
        if response is None:
            return

        image = next(
            (
                data
                for name, data in response.attachments
                if name.lower().endswith((".jpg", ".jpeg", ".png"))
            ),
            None,
        )
        if image is None:
            await self._reply_error(
                interaction,
                "No image returned",
                f"**{target.device_name}** reported success but sent no image. "
                "Check the agent log and screen-recording permission.",
            )
            return

        data = response.data or {}
        embed = discord.Embed(title=f"Screenshot: {target.device_name}", color=COLOR_INFO)
        embed.add_field(name="Monitor", value=str(data.get("monitor", monitor_index)))
        embed.add_field(
            name="Resolution",
            value=f"{data.get('width', '?')}x{data.get('height', '?')}",
        )
        embed.add_field(name="Size", value=format_bytes(len(image)))
        embed.add_field(name="Capture time", value=f"{response.execution_time:.2f}s")
        filename = data.get("filename", "screenshot.jpg")
        embed.set_image(url=f"attachment://{filename}")

        await self.send_result(
            interaction,
            embed,
            [discord.File(io.BytesIO(image), filename=filename)],
        )

    @app_commands.command(name="screens", description="List the monitors of a device")
    @app_commands.describe(device="Target device name")
    async def screens(self, interaction: discord.Interaction, device: str | None = None) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.SCREENSHOT_MONITORS,
            "List available monitors",
        )
        if response is None:
            return

        data = response.data or {}
        monitors = data.get("monitors", [])
        embed = discord.Embed(title=f"Monitors: {target.device_name}", color=COLOR_INFO)
        if not monitors:
            embed.description = "No monitors were reported."
        for mon in monitors:
            index = mon.get("index")
            marker = " (selected)" if index == target.selected_monitor else ""
            label = "All monitors combined" if index == 0 else f"Monitor {index}"
            embed.add_field(
                name=f"{label}{marker}",
                value=f"{mon.get('width')}x{mon.get('height')} "
                f"at ({mon.get('left')}, {mon.get('top')})",
                inline=False,
            )
        embed.set_footer(text="Choose one with /screen_monitor, or pass monitor: to /screen")
        await self.send_result(interaction, embed)

    @app_commands.command(
        name="screen_monitor", description="Choose the default monitor for a device"
    )
    @app_commands.describe(
        monitor="Monitor index (0 captures all monitors combined)",
        device="Target device name",
    )
    async def screen_monitor(
        self,
        interaction: discord.Interaction,
        monitor: int,
        device: str | None = None,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        if monitor < 0:
            await interaction.response.send_message(
                embed=error_embed("Invalid monitor", "The monitor index must be 0 or greater."),
                ephemeral=True,
            )
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.SCREENSHOT_MONITOR,
            f"Validate monitor {monitor}",
            params={"monitor": monitor},
        )
        if response is None:
            return

        self.registry.set_monitor(target.device_id, monitor)
        data = response.data or {}
        await self.send_result(
            interaction,
            success_embed(
                "Monitor selected",
                f"**{target.device_name}** will now capture monitor "
                f"**{monitor}** by default "
                f"({data.get('width', '?')}x{data.get('height', '?')}).",
            ),
        )

    @screen.autocomplete("device")
    @screens.autocomplete("device")
    @screen_monitor.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(ScreenCog(bot))
