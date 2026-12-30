"""Entry point for the client agent.

python -m client.main
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import discord  # noqa: E402

from client import __version__ as CLIENT_VERSION  # noqa: E402
from client.agent import RemotePCAgent  # noqa: E402
from shared.config import Config, get_config_dir  # noqa: E402
from shared.logging_setup import setup_logging  # noqa: E402

# Network outages are expected; keep retrying the initial connection.
RECONNECT_BASE_DELAY = 5
RECONNECT_MAX_DELAY = 300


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
        "agent",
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
    if not config.device_id:
        _fatal("No device ID configured. Run the setup wizard to generate one.")
    if not config.shared_secret:
        _fatal("No shared secret configured.\nIt must match the secret configured on the bot.")
    if config.get("discord.control_channel_id") is None:
        # Not fatal: the agent connects and waits. When this machine also hosts
        # the bot, the bot provisions the channel automatically and the agent
        # attaches to it; otherwise run /setup_server in Discord.
        log.info("No control channel yet; the agent will wait for one to appear.")

    # On the very first start, walk the user through granting the OS
    # permissions the agent needs. Headless starts only log what is missing.
    from client.firstrun import maybe_run_on_startup

    maybe_run_on_startup()

    log.info(
        "Starting Remote PC Manager agent v%s as '%s'",
        CLIENT_VERSION,
        config.device_name,
    )

    attempt = 0
    while True:
        agent = RemotePCAgent(config, config.shared_secret)
        try:
            await agent.start(token)
            # A clean return means the agent closed itself (restart/update).
            log.info("Agent stopped cleanly")
            return
        except discord.LoginFailure:
            _fatal(
                "Discord rejected the bot token.\n"
                "Reset it in the Developer Portal and update every machine."
            )
        except discord.PrivilegedIntentsRequired:
            _fatal(
                "The Message Content Intent is not enabled for this "
                "application.\nEnable it at "
                "https://discord.com/developers/applications -> your app -> "
                "Bot -> Privileged Gateway Intents."
            )
        except (discord.HTTPException, discord.GatewayNotFound, OSError) as exc:
            attempt += 1
            delay = min(RECONNECT_BASE_DELAY * (2 ** (attempt - 1)), RECONNECT_MAX_DELAY)
            log.warning(
                "Connection failed (attempt %d): %s. Retrying in %ds",
                attempt,
                exc,
                delay,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the agent must survive to retry
            attempt += 1
            delay = min(RECONNECT_BASE_DELAY * (2 ** (attempt - 1)), RECONNECT_MAX_DELAY)
            logging.getLogger("agent").exception(
                "Unexpected agent failure (attempt %d); retrying in %ds",
                attempt,
                delay,
            )
        finally:
            if not agent.is_closed():
                await agent.close()

        await asyncio.sleep(delay)


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nAgent stopped.")


if __name__ == "__main__":
    main()
