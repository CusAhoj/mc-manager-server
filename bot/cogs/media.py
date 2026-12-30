"""Camera and microphone commands.

Both require the person at the target machine to approve the request in a
local dialog, and both show a visible indicator while the device is active.
The agent refuses to capture without that approval; there is deliberately no
silent or hidden capture path.
"""

from __future__ import annotations

import io
import logging

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import COLOR_WARNING, format_bytes, format_duration
from shared.protocol import CommandType

log = logging.getLogger("bot.cogs.media")

# Local approval has to be waited out, so these use generous timeouts.
CONSENT_TIMEOUT = 90.0


class MediaCog(BaseCog):
    """Consent-gated camera and microphone access."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(
        name="camera",
        description="Request a camera snapshot (needs local approval on the device)",
    )
    @app_commands.describe(
        device="Target device name",
        reason="Why you need the snapshot; shown in the approval dialog",
        camera_index="Camera index when the device has several",
    )
    async def camera(
        self,
        interaction: discord.Interaction,
        reason: str,
        device: str | None = None,
        camera_index: int = 0,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.CAMERA_CAPTURE,
            "Request a camera snapshot - waiting for local approval",
            params={
                "camera_index": camera_index,
                "reason": reason,
                "requested_by": str(interaction.user),
            },
            timeout=CONSENT_TIMEOUT,
            detail=f"Reason: {reason}\n\nThe person at the device must approve "
            f"this in a local dialog before the camera activates.",
        )
        if response is None:
            return

        data = response.data or {}
        if not data.get("consent_granted"):
            await self._reply_error(
                interaction,
                "Request declined",
                f"The person at **{target.device_name}** declined the camera "
                f"request, or it timed out without an answer.",
            )
            return

        image = next(
            (
                payload
                for name, payload in response.attachments
                if name.lower().endswith((".jpg", ".jpeg", ".png"))
            ),
            None,
        )
        if image is None:
            await self._reply_error(
                interaction,
                "No image returned",
                "Consent was granted but no frame arrived. Check the agent log "
                "and the camera permission for the agent.",
            )
            return

        embed = discord.Embed(
            title=f"Camera snapshot: {target.device_name}",
            description="Captured after explicit local approval.",
            color=COLOR_WARNING,
        )
        embed.add_field(name="Requested by", value=interaction.user.mention)
        embed.add_field(name="Reason", value=reason[:1000], inline=False)
        embed.add_field(name="Camera", value=str(data.get("camera_index", camera_index)))
        embed.add_field(
            name="Resolution",
            value=f"{data.get('width', '?')}x{data.get('height', '?')}",
        )
        embed.add_field(name="Size", value=format_bytes(len(image)))
        filename = data.get("filename", "camera.jpg")
        embed.set_image(url=f"attachment://{filename}")
        embed.set_footer(text="The device showed a visible indicator while capturing.")

        await self.send_result(
            interaction, embed, [discord.File(io.BytesIO(image), filename=filename)]
        )

    @app_commands.command(
        name="audio",
        description="Request an audio recording (needs local approval on the device)",
    )
    @app_commands.describe(
        device="Target device name",
        reason="Why you need the recording; shown in the approval dialog",
        duration="Recording length in seconds (1-60)",
    )
    async def audio(
        self,
        interaction: discord.Interaction,
        reason: str,
        device: str | None = None,
        duration: int = 10,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        duration = max(1, min(60, duration))
        response = await self.run_command(
            interaction,
            target,
            CommandType.AUDIO_SESSION,
            f"Request a {duration}s audio recording - waiting for local approval",
            params={
                "duration": duration,
                "reason": reason,
                "requested_by": str(interaction.user),
            },
            timeout=CONSENT_TIMEOUT + duration,
            detail=f"Reason: {reason}\n\nThe person at the device must approve "
            f"this in a local dialog before the microphone activates.",
        )
        if response is None:
            return

        data = response.data or {}
        if not data.get("consent_granted"):
            await self._reply_error(
                interaction,
                "Request declined",
                f"The person at **{target.device_name}** declined the audio "
                f"request, or it timed out without an answer.",
            )
            return

        clip = next(
            (
                payload
                for name, payload in response.attachments
                if name.lower().endswith((".wav", ".flac", ".ogg"))
            ),
            None,
        )
        if clip is None:
            await self._reply_error(
                interaction,
                "No recording returned",
                "Consent was granted but no audio arrived. Check the agent log "
                "and the microphone permission for the agent.",
            )
            return

        embed = discord.Embed(
            title=f"Audio recording: {target.device_name}",
            description="Recorded after explicit local approval.",
            color=COLOR_WARNING,
        )
        embed.add_field(name="Requested by", value=interaction.user.mention)
        embed.add_field(name="Reason", value=reason[:1000], inline=False)
        embed.add_field(name="Duration", value=format_duration(data.get("duration", duration)))
        embed.add_field(name="Sample rate", value=f"{data.get('sample_rate', '?')} Hz")
        embed.add_field(name="Size", value=format_bytes(len(clip)))
        embed.set_footer(text="The device showed a visible indicator while recording.")

        filename = data.get("filename", "recording.wav")
        await self.send_result(
            interaction, embed, [discord.File(io.BytesIO(clip), filename=filename)]
        )

    @camera.autocomplete("device")
    @audio.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(MediaCog(bot))
