"""Discord embed and attachment formatting helpers."""

from __future__ import annotations

import io
from datetime import UTC, datetime

import discord

from bot.registry import RegisteredDevice

COLOR_SUCCESS = 0x2ECC71
COLOR_ERROR = 0xE74C3C
COLOR_INFO = 0x3498DB
COLOR_WARNING = 0xF39C12
COLOR_PENDING = 0x95A5A6

# Discord renders at most 4096 characters in an embed description, but a code
# block that long is unreadable; switch to a .txt attachment well before that.
MAX_EMBED_BLOCK = 1400


def _os_icon(os_type: str) -> str:
    return {
        "Windows": "[WIN]",
        "macOS": "[MAC]",
        "Linux": "[LNX]",
    }.get(os_type, "[?]")


def _status_icon(device: RegisteredDevice) -> str:
    if not device.enabled:
        return "[DISABLED]"
    return "[ONLINE]" if device.is_online else "[OFFLINE]"


def device_list_embed(devices: list[RegisteredDevice]) -> discord.Embed:
    embed = discord.Embed(
        title="Registered devices",
        color=COLOR_INFO,
        timestamp=datetime.now(UTC),
    )
    if not devices:
        embed.description = (
            "No devices registered yet.\n\n"
            "Install and start the client agent on a machine; it registers "
            "automatically within a few seconds."
        )
        return embed

    lines = []
    for device in devices:
        lines.append(
            f"{_status_icon(device)} **{device.device_name}** "
            f"{_os_icon(device.os_type)} {device.os_type} {device.os_version}\n"
            f"    v{device.app_version} | {device.architecture} | "
            f"last seen: {device.last_seen_iso}"
        )
    embed.description = "\n".join(lines)
    online_count = sum(1 for d in devices if d.is_online)
    embed.set_footer(text=f"{online_count}/{len(devices)} online")
    return embed


def device_status_embed(device: RegisteredDevice) -> discord.Embed:
    color = COLOR_SUCCESS if device.is_online else COLOR_PENDING
    embed = discord.Embed(
        title=f"{device.device_name}",
        description=f"Status: **{device.status_text}**",
        color=color,
        timestamp=datetime.now(UTC),
    )
    embed.add_field(name="Operating system", value=f"{device.os_type} {device.os_version}")
    embed.add_field(name="Architecture", value=device.architecture)
    embed.add_field(name="App version", value=f"v{device.app_version}")
    embed.add_field(name="Hostname", value=device.hostname)
    embed.add_field(name="Device ID", value=f"`{device.device_id}`", inline=False)
    embed.add_field(name="Last seen", value=device.last_seen_iso, inline=False)
    embed.add_field(name="Selected monitor", value=str(device.selected_monitor))
    return embed


def pending_embed(device_name: str, operation: str, detail: str | None = None) -> discord.Embed:
    """Shown before a command runs, naming the target device and the operation."""
    embed = discord.Embed(
        title="Running remote operation",
        color=COLOR_PENDING,
        timestamp=datetime.now(UTC),
    )
    embed.add_field(name="Target device", value=f"**{device_name}**", inline=False)
    embed.add_field(name="Operation", value=operation, inline=False)
    if detail:
        embed.add_field(name="Details", value=f"```\n{_truncate(detail, 900)}\n```", inline=False)
    return embed


def error_embed(title: str, message: str) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=message,
        color=COLOR_ERROR,
        timestamp=datetime.now(UTC),
    )


def success_embed(title: str, message: str = "") -> discord.Embed:
    return discord.Embed(
        title=title,
        description=message,
        color=COLOR_SUCCESS,
        timestamp=datetime.now(UTC),
    )


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 15] + "\n... (truncated)"


def terminal_result(
    *,
    device_name: str,
    command: str,
    stdout: str,
    stderr: str,
    exit_code: int,
    execution_time: float,
    shell: str = "",
) -> tuple[discord.Embed, list[discord.File]]:
    """Render a terminal result, spilling long output into .txt attachments."""
    color = COLOR_SUCCESS if exit_code == 0 else COLOR_ERROR
    embed = discord.Embed(
        title=f"Terminal result: exit code {exit_code}",
        color=color,
        timestamp=datetime.now(UTC),
    )
    embed.add_field(name="Device", value=f"**{device_name}**")
    embed.add_field(name="Duration", value=f"{execution_time:.2f}s")
    if shell:
        embed.add_field(name="Shell", value=shell)
    embed.add_field(
        name="Command",
        value=f"```\n{_truncate(command, 900)}\n```",
        inline=False,
    )

    files: list[discord.File] = []

    if stdout.strip():
        if len(stdout) <= MAX_EMBED_BLOCK:
            embed.add_field(name="stdout", value=f"```\n{stdout}\n```", inline=False)
        else:
            files.append(_text_file(stdout, "stdout.txt"))
            embed.add_field(
                name="stdout",
                value=f"Too long for an embed ({len(stdout):,} chars) - attached as `stdout.txt`",
                inline=False,
            )
    else:
        embed.add_field(name="stdout", value="*(empty)*", inline=False)

    if stderr.strip():
        if len(stderr) <= MAX_EMBED_BLOCK:
            embed.add_field(name="stderr", value=f"```\n{stderr}\n```", inline=False)
        else:
            files.append(_text_file(stderr, "stderr.txt"))
            embed.add_field(
                name="stderr",
                value=f"Too long for an embed ({len(stderr):,} chars) - attached as `stderr.txt`",
                inline=False,
            )

    return embed, files


def output_embed(
    *,
    title: str,
    device_name: str,
    body: str,
    filename: str = "output.txt",
    color: int = COLOR_INFO,
    fields: dict[str, str] | None = None,
) -> tuple[discord.Embed, list[discord.File]]:
    """Generic result renderer: embed when short, .txt attachment when long."""
    embed = discord.Embed(
        title=title,
        color=color,
        timestamp=datetime.now(UTC),
    )
    embed.add_field(name="Device", value=f"**{device_name}**", inline=False)
    for name, value in (fields or {}).items():
        embed.add_field(name=name, value=value)

    files: list[discord.File] = []
    if not body.strip():
        embed.add_field(name="Output", value="*(empty)*", inline=False)
    elif len(body) <= MAX_EMBED_BLOCK:
        embed.add_field(name="Output", value=f"```\n{body}\n```", inline=False)
    else:
        files.append(_text_file(body, filename))
        embed.add_field(
            name="Output",
            value=f"Too long for an embed ({len(body):,} chars) - attached as `{filename}`",
            inline=False,
        )
    return embed, files


def _text_file(content: str, filename: str) -> discord.File:
    return discord.File(io.BytesIO(content.encode("utf-8")), filename=filename)


def format_bytes(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num_bytes) < 1024.0:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} PB"


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)
