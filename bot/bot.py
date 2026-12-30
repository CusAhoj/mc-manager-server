"""The Discord bot application."""

from __future__ import annotations

import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.dispatcher import CommandDispatcher
from bot.formatting import error_embed
from bot.permissions import (
    AccessControl,
    NotAuthorizedError,
    RateLimitedError,
    RemoteDisabledError,
)
from bot.registry import DeviceRegistry
from bot.sessions import SessionTracker
from shared.audit import AuditLog
from shared.config import Config
from shared.crypto import MessageCipher
from shared.protocol import MessageType
from shared.rate_limit import CooldownTracker

log = logging.getLogger("bot")

APP_VERSION = "1.0.0"

COGS = [
    "bot.cogs.devices",
    "bot.cogs.system",
    "bot.cogs.screen",
    "bot.cogs.terminal",
    "bot.cogs.files",
    "bot.cogs.media",
    "bot.cogs.updates",
    "bot.cogs.server_setup",
    "bot.cogs.help",
]


def _auto_provision_blocker(guilds) -> str | None:
    """Return why automatic setup cannot run, or None if it is safe to run.

    Factored out of the bot so the decision can be unit-tested without a live
    gateway. Automatic setup is only safe when the bot is in exactly one server
    and may manage its channels there.
    """
    count = len(guilds)
    if count == 0:
        return "the bot is in no servers yet (invite it with the OAuth link first)"
    if count > 1:
        return f"the bot is in {count} servers, so the target is ambiguous"
    guild = guilds[0]
    me = getattr(guild, "me", None)
    perms = getattr(me, "guild_permissions", None) if me is not None else None
    if perms is None or not getattr(perms, "manage_channels", False):
        return "the bot lacks the Manage Channels permission in its server"
    return None


class RemotePCBot(commands.Bot):
    def __init__(self, config: Config, shared_secret: str):
        intents = discord.Intents.default()
        # Required to read the encrypted payloads agents post in the control
        # channel. Enable "Message Content Intent" in the Developer Portal.
        intents.message_content = True

        super().__init__(command_prefix="!rpc-unused ", intents=intents, help_command=None)

        self.config = config
        self.app_version = APP_VERSION
        self.started_at = time.time()

        self.audit = AuditLog()
        self.registry = DeviceRegistry()
        self.sessions = SessionTracker()
        self.cipher = MessageCipher(shared_secret)
        self.dispatcher = CommandDispatcher(self.cipher)
        self.access = AccessControl(
            authorized_users=config.authorized_users,
            audit=self.audit,
            rate_limit_per_minute=config.get("security.rate_limit_commands_per_minute", 30),
        )
        self.screenshot_cooldown = CooldownTracker(cooldown_seconds=3.0)

        self.control_channel_id: int | None = config.get("discord.control_channel_id")
        self.status_channel_id: int | None = config.get("discord.status_channel_id")
        self._status_message_id: int | None = config.get("discord.status_message_id")
        self._last_status_signature: str | None = None
        self._guild_synced = False

    async def setup_hook(self) -> None:
        for cog in COGS:
            await self.load_extension(cog)
            log.info("Loaded %s", cog)

        self.tree.on_error = self._on_app_command_error
        synced = await self.tree.sync()
        log.info("Synced %d slash commands", len(synced))

        self._heartbeat_sweep.start()
        self._status_refresh.start()

    async def on_ready(self) -> None:
        log.info("Connected as %s (id %s)", self.user, self.user.id if self.user else "?")
        log.info("Authorized users: %d", len(self.access.authorized_users))

        await self._sync_guild_commands()

        if self.control_channel_id:
            channel = self.get_channel(self.control_channel_id)
            if isinstance(channel, discord.TextChannel):
                self.set_control_channel(channel)
                log.info("Control channel: #%s", channel.name)
            else:
                log.error(
                    "Control channel id %s is not a text channel the bot can see",
                    self.control_channel_id,
                )
        else:
            log.info("No control channel configured; attempting automatic setup")
            await self._auto_provision()

        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=f"{len(self.registry.online())} PCs",
            )
        )
        await self.refresh_status_panel(force=True)

    def set_control_channel(self, channel: discord.TextChannel) -> None:
        self.control_channel_id = channel.id
        self.dispatcher.set_channel(channel)

    async def _sync_guild_commands(self) -> None:
        """Make the slash commands appear immediately in the bot's server.

        The global sync in setup_hook can take up to an hour before Discord
        shows the commands to users; copying them to the single guild and
        syncing there is instant. Skipped when the bot is in several servers.
        """
        if self._guild_synced or len(self.guilds) != 1:
            return
        guild = self.guilds[0]
        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            self._guild_synced = True
            log.info(
                "Synced %d commands to server '%s' for instant availability",
                len(synced),
                guild.name,
            )
        except discord.HTTPException:
            log.exception("Could not sync commands to the guild; they will appear globally")

    async def _auto_provision(self) -> None:
        """Create the bot's channels automatically on first run.

        Acts only when the bot is in exactly one server and may manage its
        channels, so it never guesses in an ambiguous multi-server setup. In
        any other case it logs a hint to run /setup_server by hand. This is
        what lets a machine that hosts both the bot and an agent set itself up
        with no manual channel-id copying.
        """
        reason = _auto_provision_blocker(self.guilds)
        if reason is not None:
            log.warning("Automatic setup skipped: %s. Run /setup_server by hand.", reason)
            return

        guild = self.guilds[0]
        cog = self.get_cog("ServerSetupCog")
        if cog is None:  # pragma: no cover - cog is always loaded in setup_hook
            log.error("Server setup cog is not loaded; cannot auto-provision")
            return
        try:
            await cog.provision(guild, recreate=False)
            log.info("Automatic setup complete in server '%s'", guild.name)
        except discord.HTTPException:
            log.exception("Automatic setup failed; run /setup_server by hand")

    async def on_message(self, message: discord.Message) -> None:
        if self.control_channel_id is None or message.channel.id != self.control_channel_id:
            return
        if self.user and message.author.id == self.user.id:
            # The bot and the agents share a bot account, so outgoing commands
            # come back on this event; only agent traffic is relevant here.
            decoded = await self.dispatcher.handle_incoming(message)
            if decoded is not None:
                await self._handle_protocol_message(decoded)

    async def _handle_protocol_message(self, decoded) -> None:
        if decoded.type is MessageType.REGISTER:
            auth = decoded.payload.get("auth", "")
            if not self.cipher.verify_device_token(decoded.device_id, auth):
                log.warning(
                    "Rejected registration with bad auth for device %s",
                    decoded.device_id,
                )
                return
            device = self.registry.register(decoded.payload.get("info", {}))
            log.info(
                "Device registered: %s (%s %s) v%s",
                device.device_name,
                device.os_type,
                device.architecture,
                device.app_version,
            )
            self.audit.record(
                action="register",
                device_id=device.device_id,
                device_name=device.device_name,
                detail=f"{device.os_type} {device.os_version}",
            )
            await self.refresh_status_panel()

        elif decoded.type is MessageType.HEARTBEAT:
            auth = decoded.payload.get("auth", "")
            if not self.cipher.verify_device_token(decoded.device_id, auth):
                return
            known = self.registry.heartbeat(decoded.device_id, decoded.payload.get("app_version"))
            if not known and decoded.payload.get("info"):
                self.registry.register(decoded.payload["info"])

    async def _on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, NotAuthorizedError):
            embed = error_embed(
                "Not authorized",
                "Your Discord account is not in this bot's allowlist.",
            )
        elif isinstance(error, RateLimitedError):
            embed = error_embed(
                "Rate limited",
                f"Too many commands. Try again in {error.retry_after:.0f} seconds.",
            )
        elif isinstance(error, RemoteDisabledError):
            embed = error_embed("Remote control disabled", str(error))
        else:
            log.exception("Command error", exc_info=error)
            embed = error_embed(
                "Command failed",
                f"An unexpected error occurred: `{type(error).__name__}`. "
                "Check the bot log for details.",
            )

        try:
            if interaction.response.is_done():
                await interaction.edit_original_response(embed=embed, attachments=[])
            else:
                await interaction.response.send_message(embed=embed, ephemeral=True)
        except discord.HTTPException:
            log.exception("Could not deliver error embed")

    @tasks.loop(seconds=60)
    async def _heartbeat_sweep(self) -> None:
        """Persist heartbeats and drop sessions for devices that went away."""
        try:
            self.registry.persist_heartbeats()
            for device in self.registry.all():
                if not device.is_online:
                    closed = self.sessions.close_device(device.device_id)
                    if closed:
                        log.info(
                            "Closed %d session(s) for offline device %s",
                            closed,
                            device.device_name,
                        )
            self.audit.rotate_if_needed()
            await self.change_presence(
                activity=discord.Activity(
                    type=discord.ActivityType.watching,
                    name=f"{len(self.registry.online())} PCs",
                )
            )
        except Exception:  # noqa: BLE001 - a loop task must never die
            log.exception("Heartbeat sweep failed")

    @tasks.loop(seconds=60)
    async def _status_refresh(self) -> None:
        try:
            await self.refresh_status_panel()
        except Exception:  # noqa: BLE001 - a loop task must never die
            log.exception("Status panel refresh failed")

    @_heartbeat_sweep.before_loop
    @_status_refresh.before_loop
    async def _before_loops(self) -> None:
        await self.wait_until_ready()

    async def refresh_status_panel(self, force: bool = False) -> None:
        """Create or edit the single status embed in the status channel."""
        if self.status_channel_id is None:
            return
        channel = self.get_channel(self.status_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        from bot.cogs.server_setup import build_status_embed

        embed = build_status_embed(self)
        signature = (
            "|".join(
                f"{d.device_name}:{d.status_text}:{d.app_version}" for d in self.registry.all()
            )
            + f"|{self.access.remote_enabled}"
        )

        if not force and signature == self._last_status_signature:
            # Nothing changed; avoid burning rate limit on identical edits.
            return

        try:
            if self._status_message_id:
                try:
                    message = await channel.fetch_message(self._status_message_id)
                    await message.edit(embed=embed)
                    self._last_status_signature = signature
                    return
                except discord.NotFound:
                    self._status_message_id = None

            message = await channel.send(embed=embed)
            self._status_message_id = message.id
            self.config.set("discord.status_message_id", message.id)
            self._last_status_signature = signature
        except discord.HTTPException:
            log.exception("Could not update the status panel")

    async def close(self) -> None:
        if self._heartbeat_sweep.is_running():
            self._heartbeat_sweep.cancel()
        if self._status_refresh.is_running():
            self._status_refresh.cancel()
        self.registry.persist_heartbeats()
        await super().close()
