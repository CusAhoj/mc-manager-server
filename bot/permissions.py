"""Authorization and rate limiting for slash commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands

from shared.audit import AuditLog
from shared.rate_limit import RateLimiter

log = logging.getLogger("bot.permissions")


class NotAuthorizedError(app_commands.CheckFailure):
    def __init__(self, user_id: int):
        self.user_id = user_id
        super().__init__(f"User {user_id} is not authorized")


class RateLimitedError(app_commands.CheckFailure):
    def __init__(self, retry_after: float):
        self.retry_after = retry_after
        super().__init__(f"Rate limited, retry in {retry_after:.0f}s")


class RemoteDisabledError(app_commands.CheckFailure):
    """Remote control has been switched off with /killswitch."""


class AccessControl:
    """Single source of truth for who may run commands, and how often."""

    def __init__(
        self,
        authorized_users: list[int],
        audit: AuditLog,
        rate_limit_per_minute: int = 30,
    ):
        self._authorized = {int(u) for u in authorized_users}
        self._audit = audit
        self._limiter = RateLimiter(max_calls=rate_limit_per_minute, window_seconds=60)
        self.remote_enabled = True

    @property
    def authorized_users(self) -> set[int]:
        return set(self._authorized)

    def is_authorized(self, user_id: int) -> bool:
        return int(user_id) in self._authorized

    def check_interaction(self, interaction: discord.Interaction) -> None:
        """Raise if the caller may not run a command right now."""
        user_id = interaction.user.id
        command_name = interaction.command.name if interaction.command else "unknown"

        if not self.is_authorized(user_id):
            self._audit.record(
                action=f"denied:{command_name}",
                user_id=user_id,
                user_name=str(interaction.user),
                success=False,
                detail="user not in allowlist",
            )
            log.warning("Unauthorized command '%s' from user id %s", command_name, user_id)
            raise NotAuthorizedError(user_id)

        if not self.remote_enabled and command_name not in ("killswitch", "help"):
            self._audit.record(
                action=f"blocked:{command_name}",
                user_id=user_id,
                user_name=str(interaction.user),
                success=False,
                detail="remote control disabled",
            )
            raise RemoteDisabledError(
                "Remote control is disabled. Re-enable it with /killswitch enable:True"
            )

        if not self._limiter.check(str(user_id)):
            retry_after = self._limiter.retry_after(str(user_id))
            self._audit.record(
                action=f"ratelimited:{command_name}",
                user_id=user_id,
                user_name=str(interaction.user),
                success=False,
            )
            raise RateLimitedError(retry_after)

    def build_check(self):
        """Return an app_commands check bound to this access control."""

        def predicate(interaction: discord.Interaction) -> bool:
            self.check_interaction(interaction)
            return True

        return app_commands.check(predicate)
