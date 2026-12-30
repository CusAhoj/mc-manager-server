"""Interactive configuration wizard.

    python -m installer.setup_wizard

Writes the configuration to the per-user application support directory, never
into the repository, so secrets cannot be committed by accident.
"""

from __future__ import annotations

import getpass
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.config import Config, generate_device_id, get_config_dir  # noqa: E402
from shared.crypto import generate_shared_secret  # noqa: E402
from shared.platform_utils import (  # noqa: E402
    get_architecture,
    get_os_type,
    get_os_version,
)

LINE = "=" * 68


def header(title: str) -> None:
    print(f"\n{LINE}\n  {title}\n{LINE}")


def ask(prompt: str, default: str | None = None, secret: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        raw = (
            getpass.getpass(f"{prompt}{suffix}: ") if secret else input(f"{prompt}{suffix}: ")
        ).strip()
        if raw:
            return raw
        if default is not None:
            return default
        print("  A value is required.")


def ask_yes_no(prompt: str, default: bool = True) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    while True:
        raw = input(f"{prompt} {suffix}: ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("  Answer y or n.")


def ask_int(prompt: str, default: int | None = None) -> int:
    while True:
        raw = ask(prompt, str(default) if default is not None else None)
        try:
            return int(raw.strip())
        except ValueError:
            print("  Enter a whole number.")


def configure_bot(config: Config) -> None:
    header("Discord bot")
    print(
        "The bot token comes from https://discord.com/developers/applications\n"
        "  -> your application -> Bot -> Reset Token.\n\n"
        "Under Bot -> Privileged Gateway Intents you must also enable\n"
        "'MESSAGE CONTENT INTENT', or the agents cannot receive commands.\n\n"
        "The token is written only to this machine's configuration file and\n"
        "is never placed in the repository.\n"
    )

    existing = config.get("discord.bot_token", "")
    if existing and not ask_yes_no("A bot token is already set. Replace it?", False):
        token = existing
    else:
        token = ask("Discord bot token", secret=True)

    config.set("discord.bot_token", token)

    header("Authorized users")
    print(
        "Only these Discord user IDs may issue commands. To copy your own ID,\n"
        "enable Settings -> Advanced -> Developer Mode in Discord, then\n"
        "right-click your name and choose 'Copy User ID'.\n"
    )
    existing_users = config.get("discord.authorized_users", []) or []
    if existing_users:
        print(f"Currently authorized: {existing_users}")

    users: list[int] = []
    while True:
        raw = input("Discord user ID (blank to finish): ").strip()
        if not raw:
            if users or existing_users:
                break
            print("  At least one authorized user is required.")
            continue
        if not raw.isdigit() or len(raw) < 15:
            print("  A Discord user ID is a number of about 17-20 digits.")
            continue
        users.append(int(raw))
        print(f"  Added {raw}")

    if users:
        config.set("discord.authorized_users", sorted(set(existing_users + users)))


def configure_secret(config: Config, role: str) -> None:
    header("Shared secret")
    print(
        "The bot and every agent encrypt their traffic with one shared\n"
        "secret. It must be identical on all machines.\n"
    )

    existing = config.get("security.shared_secret", "")
    if existing:
        print(f"A secret is already configured:\n\n    {existing}\n")
        if not ask_yes_no("Replace it?", False):
            return

    if role == "bot" or ask_yes_no(
        "Generate a new secret? Answer no to paste the one from your bot", True
    ):
        secret = generate_shared_secret()
        print(f"\n  Generated secret:\n\n    {secret}\n")
        print(
            "  Copy this exact value onto every other machine when you run\n"
            "  the wizard there. Treat it like a password.\n"
        )
    else:
        secret = ask("Paste the shared secret from the bot machine", secret=True)

    config.set("security.shared_secret", secret)


def configure_device(config: Config) -> None:
    header("This device")
    if not config.get("device.device_id"):
        config.set("device.device_id", generate_device_id())

    default_name = config.get("device.device_name") or platform.node() or "My-PC"
    name = ask("Name for this computer, as it will appear in Discord", default_name)
    config.set("device.device_name", name)

    print(f"\n  Device ID: {config.device_id}")
    print(f"  Operating system: {get_os_type().value} {get_os_version()}")
    print(f"  Architecture: {get_architecture().value}")


def configure_channel(config: Config) -> None:
    header("Control channel")
    print(
        "Commands travel through one private Discord channel.\n\n"
        "Run /setup_server in your Discord server first; it creates the\n"
        "channels and reports the control channel id. Paste that id here.\n"
        "You can also leave this blank for now and fill it in later.\n"
    )
    existing = config.get("discord.control_channel_id")
    raw = input(
        f"Control channel ID{f' [{existing}]' if existing else ' (blank to skip)'}: "
    ).strip()
    if raw:
        if raw.isdigit():
            config.set("discord.control_channel_id", int(raw))
        else:
            print("  That is not a numeric channel id; skipping.")
    elif existing:
        print(f"  Keeping {existing}")


def configure_updates(config: Config) -> None:
    header("Automatic updates")
    repo = ask(
        "GitHub repository for releases (owner/name)",
        config.get("github.repository", "CusAhoj/mc-manager-server"),
    )
    config.set("github.repository", repo)

    channel = "beta" if ask_yes_no("Include pre-releases (beta channel)?", False) else "stable"
    config.set("github.update_channel", channel)


def configure_autostart(config: Config, run_both: bool = False) -> None:
    header("Start automatically at login")
    os_type = get_os_type()
    method = {
        "Windows": "a Task Scheduler entry that runs at logon",
        "macOS": "a LaunchAgent in ~/Library/LaunchAgents",
    }.get(os_type.value, "your init system")

    what = "the bot and the agent together" if run_both else "the agent"
    print(f"On {os_type.value} this uses {method}.")
    print(f"It will start {what} at login.\n")
    if not ask_yes_no("Register it to start at login?", True):
        print("  Skipped. Register it later with: python -m installer.install_agent")
        return

    from installer.autostart import AutostartError, install_autostart

    try:
        result = install_autostart(run_both=run_both)
        print(f"\n  Registered via {result.get('method')}.")
        if result.get("path"):
            print(f"  {result['path']}")
    except AutostartError as exc:
        print(f"\n  Could not register autostart: {exc}")
        print("  You can retry later with: python -m installer.install_agent")


def print_permissions_notice() -> None:
    os_type = get_os_type()
    header("Operating system permissions you must grant by hand")

    if os_type.value == "macOS":
        print(
            "macOS will not let the agent capture the screen, camera or\n"
            "microphone until you approve it yourself. Nothing the installer\n"
            "does can grant these for you.\n\n"
            "  System Settings -> Privacy & Security -> Screen Recording\n"
            "      Required for /screen. Without it macOS silently returns\n"
            "      only the desktop wallpaper.\n\n"
            "  System Settings -> Privacy & Security -> Camera\n"
            "      Required for /camera.\n\n"
            "  System Settings -> Privacy & Security -> Microphone\n"
            "      Required for /audio.\n\n"
            "  System Settings -> Privacy & Security -> Full Disk Access\n"
            "      Only if you want to read files in protected locations\n"
            "      such as Desktop, Documents or Downloads.\n\n"
            "Enable the entry for whichever program runs the agent: Terminal\n"
            "if you start it by hand, or Python if it runs as a LaunchAgent.\n"
            "After changing any of these, restart the agent.\n"
        )
    elif os_type.value == "Windows":
        print(
            "  Settings -> Privacy & security -> Camera\n"
            "      'Let desktop apps access your camera' must be on for /camera.\n\n"
            "  Settings -> Privacy & security -> Microphone\n"
            "      'Let desktop apps access your microphone' must be on for /audio.\n\n"
            "  Screenshots need no special permission, but the agent must run\n"
            "  in your interactive session. A Windows service runs in session 0\n"
            "  and cannot see your desktop, which is why the installer uses a\n"
            "  Task Scheduler entry that runs at logon instead.\n\n"
            "  Windows Defender may prompt the first time the agent starts.\n"
        )


def main() -> None:
    header("Remote PC Manager - setup")
    print(
        "This wizard writes a configuration file for this machine.\n"
        f"Location: {get_config_dir() / 'config.yaml'}\n"
    )

    print("What will this machine run?")
    print("  1) The Discord bot only (the controller)")
    print("  2) A client agent only (a machine you want to control)")
    print("  3) Both on this machine")
    choice = ask("Choose 1, 2 or 3", "2")
    role = {"1": "bot", "2": "agent", "3": "both"}.get(choice, "agent")

    config = Config()
    config.set("service.role", role)

    configure_bot(config)
    configure_secret(config, role)

    if role in ("agent", "both"):
        configure_device(config)
        configure_updates(config)

    # A machine that only runs an agent and talks to a bot elsewhere needs the
    # control channel id. When this machine also hosts the bot, the bot creates
    # the channel and saves the id itself, so there is nothing to type here.
    if role == "agent":
        configure_channel(config)

    if role in ("agent", "both"):
        configure_autostart(config, run_both=(role == "both"))
        print_permissions_notice()

    header("Done")
    print(f"Configuration written to {get_config_dir() / 'config.yaml'}\n")

    if role == "both":
        print("Start everything (bot + agent) with:\n    python -m run_service\n")
        print(
            "On first launch the bot creates its Discord channels automatically\n"
            "when it is invited to exactly one server and has the Manage\n"
            "Channels permission, and the agent attaches to them. There is no\n"
            "channel id to copy. If the bot is in several servers, run\n"
            "/setup_server in the one you want instead.\n"
        )
    elif role == "bot":
        print("Start the bot with:\n    python -m bot.main\n")
        print(
            "On first launch it sets up its channels automatically when it is\n"
            "in exactly one server; otherwise run /setup_server there.\n"
        )
    elif role == "agent":
        print("Start the agent with:\n    python -m client.main\n")
        if not config.get("discord.control_channel_id"):
            print(
                "This agent has no control channel id yet; it will connect and\n"
                "wait. Put the bot's control channel id in this machine's config\n"
                "as discord.control_channel_id (the bot logs it, and\n"
                "/setup_server reports it), or re-run this wizard.\n"
            )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nSetup cancelled. Nothing further was written.")
        sys.exit(1)
