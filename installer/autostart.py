"""Autostart registration and removal for Windows and macOS.

Windows uses a Task Scheduler entry in the interactive user session, which is
required because a Windows service runs in session 0 and cannot capture the
desktop. macOS uses a per-user LaunchAgent, which works the same on Intel and
Apple Silicon.
"""

from __future__ import annotations

import logging
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from shared.platform_utils import OSType, get_os_type

log = logging.getLogger("installer.autostart")

SERVICE_LABEL = "com.remotepcmanager.agent"
TASK_NAME = "RemotePCManagerAgent"


class AutostartError(RuntimeError):
    pass


def get_launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _python_executable() -> str:
    """Prefer the project virtualenv's interpreter when one exists."""
    root = _project_root()
    candidates = [
        root / ".venv" / "bin" / "python",
        root / ".venv" / "Scripts" / "python.exe",
        root / "venv" / "bin" / "python",
        root / "venv" / "Scripts" / "python.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return sys.executable


# -- macOS -----------------------------------------------------------------


def install_macos_launch_agent(log_dir: Path | None = None) -> Path:
    root = _project_root()
    python = _python_executable()
    logs = log_dir or (Path.home() / "Library" / "Logs" / "RemotePCManager")
    logs.mkdir(parents=True, exist_ok=True)

    plist = {
        "Label": SERVICE_LABEL,
        "ProgramArguments": [python, "-m", "client.main"],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False, "NetworkState": True},
        # Restarting faster than this would hammer Discord during an outage.
        "ThrottleInterval": 30,
        "StandardOutPath": str(logs / "agent.out.log"),
        "StandardErrorPath": str(logs / "agent.err.log"),
        "ProcessType": "Interactive",
        "EnvironmentVariables": {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin"),
            "PYTHONUNBUFFERED": "1",
        },
    }

    path = get_launch_agent_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        plistlib.dump(plist, f)

    # bootout first so a reinstall picks up the new definition.
    uid = os.getuid()
    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{SERVICE_LABEL}"],
        capture_output=True,
        check=False,
    )
    result = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{uid}", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        # Fall back to the older verb for compatibility with earlier macOS.
        fallback = subprocess.run(
            ["launchctl", "load", "-w", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if fallback.returncode != 0:
            raise AutostartError(
                f"Could not register the LaunchAgent: "
                f"{result.stderr.strip() or fallback.stderr.strip()}"
            )

    log.info("Installed LaunchAgent at %s", path)
    return path


def uninstall_macos_launch_agent() -> bool:
    path = get_launch_agent_path()
    uid = os.getuid()

    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{SERVICE_LABEL}"],
        capture_output=True,
        check=False,
    )
    subprocess.run(["launchctl", "unload", "-w", str(path)], capture_output=True, check=False)

    if path.exists():
        path.unlink()
        log.info("Removed LaunchAgent %s", path)
        return True
    return False


def macos_agent_status() -> dict:
    path = get_launch_agent_path()
    if not path.exists():
        return {"installed": False, "running": False, "path": str(path)}
    result = subprocess.run(["launchctl", "list"], capture_output=True, text=True, check=False)
    running = SERVICE_LABEL in (result.stdout or "")
    return {"installed": True, "running": running, "path": str(path)}


# -- Windows ---------------------------------------------------------------


def install_windows_task() -> str:
    root = _project_root()
    python = _python_executable()
    # pythonw.exe runs without a console window.
    pythonw = Path(python).with_name("pythonw.exe")
    executable = str(pythonw) if pythonw.exists() else python

    command = f'"{executable}" -m client.main'
    result = subprocess.run(
        [
            "schtasks",
            "/Create",
            "/TN",
            TASK_NAME,
            "/TR",
            command,
            "/SC",
            "ONLOGON",
            # Highest available privileges within the user's own session.
            "/RL",
            "LIMITED",
            "/F",
            "/IT",
        ],
        capture_output=True,
        text=True,
        cwd=str(root),
        check=False,
    )
    if result.returncode != 0:
        raise AutostartError(f"schtasks failed: {result.stderr.strip() or result.stdout.strip()}")
    log.info("Created scheduled task %s", TASK_NAME)
    return TASK_NAME


def uninstall_windows_task() -> bool:
    result = subprocess.run(
        ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        log.info("Removed scheduled task %s", TASK_NAME)
        return True
    return False


def windows_task_status() -> dict:
    result = subprocess.run(
        ["schtasks", "/Query", "/TN", TASK_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    installed = result.returncode == 0
    running = "Running" in (result.stdout or "")
    return {"installed": installed, "running": running, "task": TASK_NAME}


def install_windows_startup_shortcut() -> Path:
    """Fallback autostart: a .cmd file in the user's Startup folder."""
    startup = (
        Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )
    startup.mkdir(parents=True, exist_ok=True)

    root = _project_root()
    python = _python_executable()
    pythonw = Path(python).with_name("pythonw.exe")
    executable = str(pythonw) if pythonw.exists() else python

    script = startup / "RemotePCManagerAgent.cmd"
    script.write_text(
        f'@echo off\r\ncd /d "{root}"\r\nstart "" "{executable}" -m client.main\r\n',
        encoding="utf-8",
    )
    log.info("Created startup script %s", script)
    return script


def uninstall_windows_startup_shortcut() -> bool:
    startup = (
        Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
        / "RemotePCManagerAgent.cmd"
    )
    if startup.exists():
        startup.unlink()
        return True
    return False


# -- Cross-platform entry points -------------------------------------------


def install_autostart() -> dict:
    os_type = get_os_type()
    if os_type is OSType.MACOS:
        path = install_macos_launch_agent()
        return {"method": "LaunchAgent", "path": str(path)}
    if os_type is OSType.WINDOWS:
        try:
            task = install_windows_task()
            return {"method": "Task Scheduler", "task": task}
        except AutostartError as exc:
            log.warning("Task Scheduler failed (%s); using the Startup folder", exc)
            path = install_windows_startup_shortcut()
            return {"method": "Startup folder", "path": str(path)}
    raise AutostartError(
        f"Autostart is not implemented for {os_type.value}. Start the agent "
        f"with your init system, for example a systemd user unit."
    )


def uninstall_autostart() -> dict:
    os_type = get_os_type()
    if os_type is OSType.MACOS:
        return {"removed": uninstall_macos_launch_agent(), "method": "LaunchAgent"}
    if os_type is OSType.WINDOWS:
        task_removed = uninstall_windows_task()
        shortcut_removed = uninstall_windows_startup_shortcut()
        return {
            "removed": task_removed or shortcut_removed,
            "method": "Task Scheduler and Startup folder",
        }
    raise AutostartError(f"Autostart is not implemented for {os_type.value}.")


def autostart_status() -> dict:
    os_type = get_os_type()
    if os_type is OSType.MACOS:
        return macos_agent_status()
    if os_type is OSType.WINDOWS:
        return windows_task_status()
    return {"installed": False, "running": False}
