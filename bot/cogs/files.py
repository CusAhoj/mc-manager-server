"""File and application management slash commands."""

from __future__ import annotations

import discord
from discord import app_commands

from bot.autocomplete import device_autocomplete
from bot.cogs.base import BaseCog
from bot.formatting import (
    COLOR_INFO,
    error_embed,
    format_bytes,
    output_embed,
    success_embed,
)
from shared.protocol import CommandType


class FilesCog(BaseCog):
    """Directory listings, file manipulation and application control."""

    def __init__(self, bot):
        super().__init__(bot)
        self._device_autocomplete = device_autocomplete(bot.registry)

    @app_commands.command(name="list_files", description="List the contents of a directory")
    @app_commands.describe(
        path="Directory to list", device="Target device name", show_hidden="Include dotfiles"
    )
    async def list_files(
        self,
        interaction: discord.Interaction,
        path: str = "~",
        device: str | None = None,
        show_hidden: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.LIST_FILES,
            "List a directory",
            params={"path": path, "show_hidden": show_hidden},
            detail=path,
        )
        if response is None:
            return

        data = response.data or {}
        entries = data.get("entries", [])
        lines = []
        for entry in entries:
            kind = "DIR " if entry.get("is_dir") else "FILE"
            size = "-" if entry.get("is_dir") else format_bytes(entry.get("size", 0))
            lines.append(
                f"{kind}  {size:>10}  {entry.get('modified', '')[:16]}  {entry.get('name', '')}"
            )
        body = "\n".join(lines) if lines else "(empty directory)"

        embed, files = output_embed(
            title="Directory listing",
            device_name=target.device_name,
            body=body,
            filename="listing.txt",
            fields={
                "Path": f"`{data.get('resolved_path', path)}`",
                "Entries": f"{len(entries)}"
                + (f" of {data['total_count']}" if data.get("truncated") else ""),
            },
        )
        await self.send_result(interaction, embed, files)

    @app_commands.command(name="create_folder", description="Create a directory")
    @app_commands.describe(
        path="Directory to create", device="Target device name", parents="Create parent directories"
    )
    async def create_folder(
        self,
        interaction: discord.Interaction,
        path: str,
        device: str | None = None,
        parents: bool = True,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.CREATE_FOLDER,
            "Create a directory",
            params={"path": path, "parents": parents},
            detail=path,
        )
        if response is None:
            return

        data = response.data or {}
        await self.send_result(
            interaction,
            success_embed(
                "Directory created",
                f"Created `{data.get('resolved_path', path)}` on **{target.device_name}**.",
            ),
        )

    @app_commands.command(name="delete_file", description="Delete a file or empty directory")
    @app_commands.describe(
        path="File to delete",
        device="Target device name",
        confirm="Set to True to confirm the deletion",
        recursive="Delete a directory and everything inside it",
    )
    async def delete_file(
        self,
        interaction: discord.Interaction,
        path: str,
        confirm: bool = False,
        device: str | None = None,
        recursive: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        if not confirm:
            await interaction.response.send_message(
                embed=error_embed(
                    "Confirmation required",
                    f"This deletes `{path}` on **{target.device_name}**"
                    + (" **and all of its contents**" if recursive else "")
                    + ".\n\nDeletion cannot be undone. Re-run with "
                    "`confirm:True` to proceed.",
                ),
                ephemeral=True,
            )
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.DELETE_FILE,
            "Delete a file" + (" or directory tree" if recursive else ""),
            params={"path": path, "recursive": recursive},
            detail=path,
        )
        if response is None:
            return

        data = response.data or {}
        self.audit.record(
            action="delete_file",
            user_id=interaction.user.id,
            user_name=str(interaction.user),
            device_id=target.device_id,
            device_name=target.device_name,
            detail=data.get("resolved_path", path),
        )
        await self.send_result(
            interaction,
            success_embed(
                "Deleted",
                f"Removed `{data.get('resolved_path', path)}` from "
                f"**{target.device_name}**.\n"
                f"Items removed: {data.get('removed_count', 1)}",
            ),
        )

    @app_commands.command(name="move_file", description="Move or rename a file")
    @app_commands.describe(
        source="Path to move",
        destination="Target path",
        device="Target device name",
        overwrite="Replace the destination if it exists",
    )
    async def move_file(
        self,
        interaction: discord.Interaction,
        source: str,
        destination: str,
        device: str | None = None,
        overwrite: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.MOVE_FILE,
            "Move a file",
            params={
                "source": source,
                "destination": destination,
                "overwrite": overwrite,
            },
            detail=f"{source}\n  -> {destination}",
            timeout=120.0,
        )
        if response is None:
            return

        data = response.data or {}
        await self.send_result(
            interaction,
            success_embed(
                "Moved",
                f"`{data.get('source', source)}`\nto `{data.get('destination', destination)}`\n"
                f"on **{target.device_name}**.",
            ),
        )

    @app_commands.command(name="copy_file", description="Copy a file or directory")
    @app_commands.describe(
        source="Path to copy",
        destination="Target path",
        device="Target device name",
        overwrite="Replace the destination if it exists",
    )
    async def copy_file(
        self,
        interaction: discord.Interaction,
        source: str,
        destination: str,
        device: str | None = None,
        overwrite: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.COPY_FILE,
            "Copy a file",
            params={
                "source": source,
                "destination": destination,
                "overwrite": overwrite,
            },
            detail=f"{source}\n  -> {destination}",
            timeout=180.0,
        )
        if response is None:
            return

        data = response.data or {}
        await self.send_result(
            interaction,
            success_embed(
                "Copied",
                f"`{data.get('source', source)}`\nto `{data.get('destination', destination)}`\n"
                f"on **{target.device_name}**.\n"
                f"Size: {format_bytes(data.get('size', 0))}",
            ),
        )

    @app_commands.command(name="read_file", description="Read a text file")
    @app_commands.describe(
        path="File to read", device="Target device name", max_lines="Maximum lines to return"
    )
    async def read_file(
        self,
        interaction: discord.Interaction,
        path: str,
        device: str | None = None,
        max_lines: int = 500,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        max_lines = max(1, min(5000, max_lines))
        response = await self.run_command(
            interaction,
            target,
            CommandType.READ_FILE,
            "Read a text file",
            params={"path": path, "max_lines": max_lines},
            detail=path,
            timeout=60.0,
        )
        if response is None:
            return

        data = response.data or {}
        fields = {
            "Path": f"`{data.get('resolved_path', path)}`",
            "Size": format_bytes(data.get("size", 0)),
            "Lines": str(data.get("line_count", "?")),
        }
        if data.get("truncated"):
            fields["Truncated"] = f"first {max_lines} lines"

        embed, files = output_embed(
            title="File contents",
            device_name=target.device_name,
            body=data.get("content", ""),
            filename=data.get("filename", "file.txt"),
            fields=fields,
        )
        await self.send_result(interaction, embed, files)

    @app_commands.command(name="file_size", description="Show the size of a file or directory")
    @app_commands.describe(path="Path to measure", device="Target device name")
    async def file_size(
        self, interaction: discord.Interaction, path: str, device: str | None = None
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.DISK_USAGE_PATH,
            "Measure a path",
            params={"path": path},
            detail=path,
            timeout=120.0,
        )
        if response is None:
            return

        data = response.data or {}
        embed = discord.Embed(title="Path size", color=COLOR_INFO)
        embed.add_field(name="Device", value=f"**{target.device_name}**", inline=False)
        embed.add_field(name="Path", value=f"`{data.get('resolved_path', path)}`", inline=False)
        embed.add_field(name="Type", value="directory" if data.get("is_dir") else "file")
        embed.add_field(name="Size", value=format_bytes(data.get("size", 0)))
        if data.get("is_dir"):
            embed.add_field(name="Files", value=str(data.get("file_count", "?")))
            embed.add_field(name="Directories", value=str(data.get("dir_count", "?")))
        embed.add_field(name="Modified", value=data.get("modified", "?"), inline=False)
        await self.send_result(interaction, embed)

    @app_commands.command(name="disk_usage", description="Disk usage for a mount point")
    @app_commands.describe(path="Path on the volume to measure", device="Target device name")
    async def disk_usage(
        self, interaction: discord.Interaction, path: str = "/", device: str | None = None
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        if target.os_type == "Windows" and path == "/":
            path = "C:\\"

        response = await self.run_command(
            interaction,
            target,
            CommandType.DISK_USAGE,
            "Read disk usage",
            params={"path": path},
            detail=path,
        )
        if response is None:
            return

        data = response.data or {}
        partitions = data.get("partitions", [])
        embed = discord.Embed(title=f"Disk usage: {target.device_name}", color=COLOR_INFO)
        for part in partitions[:12]:
            percent = float(part.get("percent", 0.0))
            embed.add_field(
                name=part.get("mountpoint", "?"),
                value=f"{format_bytes(part.get('used', 0))} / "
                f"{format_bytes(part.get('total', 0))} ({percent:.1f}%)\n"
                f"{format_bytes(part.get('free', 0))} free",
            )
        await self.send_result(interaction, embed)

    @app_commands.command(name="open", description="Open an application, file or URL")
    @app_commands.describe(
        path_or_app="Application name, file path or URL to open", device="Target device name"
    )
    async def open_target(
        self,
        interaction: discord.Interaction,
        path_or_app: str,
        device: str | None = None,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.OPEN_APP,
            "Open an application or file",
            params={"target": path_or_app},
            detail=path_or_app,
        )
        if response is None:
            return

        data = response.data or {}
        embed = success_embed(
            "Opened",
            f"Asked **{target.device_name}** to open `{path_or_app}`.",
        )
        embed.add_field(name="Method", value=data.get("method", "?"), inline=False)
        if data.get("note"):
            embed.add_field(name="Note", value=data["note"], inline=False)
        await self.send_result(interaction, embed)

    @app_commands.command(name="close_app", description="Close a running application")
    @app_commands.describe(
        name="Application or process name",
        device="Target device name",
        force="Kill the process instead of asking it to quit",
    )
    async def close_app(
        self,
        interaction: discord.Interaction,
        name: str,
        device: str | None = None,
        force: bool = False,
    ) -> None:
        self.bot.access.check_interaction(interaction)
        target = await self.resolve_device(interaction, device)
        if target is None:
            return

        response = await self.run_command(
            interaction,
            target,
            CommandType.CLOSE_APP,
            "Close an application" + (" (forced)" if force else ""),
            params={"name": name, "force": force},
            detail=name,
            timeout=45.0,
        )
        if response is None:
            return

        data = response.data or {}
        terminated = data.get("terminated", [])
        embed = success_embed(
            "Application closed",
            f"Closed `{name}` on **{target.device_name}**.",
        )
        embed.add_field(name="Processes affected", value=str(len(terminated)))
        embed.add_field(name="Method", value=data.get("method", "?"))
        if terminated:
            listing = "\n".join(
                f"{entry.get('pid')}  {entry.get('name')}" for entry in terminated[:20]
            )
            embed.add_field(name="Details", value=f"```\n{listing[:900]}\n```", inline=False)
        await self.send_result(interaction, embed)

    @list_files.autocomplete("device")
    @create_folder.autocomplete("device")
    @delete_file.autocomplete("device")
    @move_file.autocomplete("device")
    @copy_file.autocomplete("device")
    @read_file.autocomplete("device")
    @file_size.autocomplete("device")
    @disk_usage.autocomplete("device")
    @open_target.autocomplete("device")
    @close_app.autocomplete("device")
    async def _device_ac(self, interaction: discord.Interaction, current: str):
        return await self._device_autocomplete(interaction, current)


async def setup(bot) -> None:
    await bot.add_cog(FilesCog(bot))
