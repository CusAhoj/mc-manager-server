"""Register, remove or inspect the agent's autostart entry.

python -m installer.install_agent [install|uninstall|status]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from installer.autostart import (  # noqa: E402
    AutostartError,
    autostart_status,
    install_autostart,
    uninstall_autostart,
)
from shared.config import Config, get_config_dir  # noqa: E402
from shared.platform_utils import get_os_type  # noqa: E402


def do_install() -> int:
    config_file = get_config_dir() / "config.yaml"
    if not config_file.exists():
        print(
            "No configuration found. Run the setup wizard first:\n"
            "    python -m installer.setup_wizard"
        )
        return 1
    # "both" machines autostart the combined bot+agent service; the wizard
    # records the role so this stays correct without asking again.
    run_both = Config(config_file).get("service.role") == "both"
    try:
        result = install_autostart(run_both=run_both)
    except AutostartError as exc:
        print(f"Autostart registration failed: {exc}")
        return 1
    print(f"Registered via {result.get('method')}" + (" (bot + agent)." if run_both else "."))
    for key in ("path", "task"):
        if result.get(key):
            print(f"  {result[key]}")
    print("\nThe agent will start automatically at your next login.")
    print("To start it now without logging out:\n    python -m client.main")
    return 0


def do_uninstall() -> int:
    try:
        result = uninstall_autostart()
    except AutostartError as exc:
        print(f"Removal failed: {exc}")
        return 1
    if result.get("removed"):
        print(f"Autostart removed ({result.get('method')}).")
    else:
        print("No autostart entry was registered.")
    print(
        "\nThe configuration file was left in place at\n"
        f"    {get_config_dir() / 'config.yaml'}\n"
        "Delete it by hand if you want the credentials gone too."
    )
    return 0


def do_status() -> int:
    status = autostart_status()
    print(f"Platform:  {get_os_type().value}")
    print(f"Installed: {'yes' if status.get('installed') else 'no'}")
    print(f"Running:   {'yes' if status.get('running') else 'no'}")
    for key in ("path", "task"):
        if status.get(key):
            print(f"Entry:     {status[key]}")
    print(f"Config:    {get_config_dir() / 'config.yaml'}")
    return 0


def main() -> int:
    action = (sys.argv[1] if len(sys.argv) > 1 else "install").lower()
    actions = {"install": do_install, "uninstall": do_uninstall, "status": do_status}
    handler = actions.get(action)
    if handler is None:
        print(f"Unknown action {action!r}. Use install, uninstall or status.")
        return 2
    return handler()


if __name__ == "__main__":
    sys.exit(main())
