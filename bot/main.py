"""Entry point for the Discord bot.

python -m bot.main
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

# Allow running as a script from the project root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import discord  # noqa: E402

from bot.bot import RemotePCBot  # noqa: E402
from shared.config import Config, get_config_dir  # noqa: E402
from shared.logging_setup import setup_logging  # noqa: E402


def _fatal(message: str) -> None:
    print(f"\nERROR: {message}\n", file=sys.stderr)
    print(
        "Run the setup wizard to create or repair the configuration:\n"
        "    python -m installer.setup_wizard\n",
        file=sys.stderr,
    )
    sys.exit(1)


async def run() -> None:
    config = Config()
    log = setup_logging(
        "bot",
        level=config.get("logging.level", "INFO"),
        max_file_size_mb=config.get("logging.max_file_size_mb", 10),
        max_files=config.get("logging.max_files", 5),
    )

    token = config.bot_token
    if not token:
        _fatal(
            "No Discord bot token configured.\n"
            f"Set it in {get_config_dir() / 'config.yaml'} under "
            "discord.bot_token, or in the DISCORD_BOT_TOKEN environment variable."
        )

    if not config.authorized_users:
        _fatal(
            "No authorized Discord user IDs configured.\n"
            "Without an allowlist the bot would accept commands from anyone, "
            "so it refuses to start."
        )

    secret = config.shared_secret
    if not secret:
        _fatal(
            "No shared secret configured.\n"
            "The bot and every agent must share the same security.shared_secret."
        )

    log.info("Starting Remote PC Manager bot")
    bot = RemotePCBot(config, secret)

    try:
        await bot.start(token)
    except discord.LoginFailure:
        _fatal(
            "Discord rejected the bot token.\n"
            "Reset it at https://discord.com/developers/applications and "
            "update the configuration."
        )
    except discord.PrivilegedIntentsRequired:
        _fatal(
            "The Message Content Intent is not enabled for this application.\n"
            "Open https://discord.com/developers/applications -> your app -> "
            "Bot -> Privileged Gateway Intents and enable "
            "'Message Content Intent'."
        )
    finally:
        if not bot.is_closed():
            await bot.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nShutting down.")


if __name__ == "__main__":
    main()
