#!/usr/bin/env bash
#
# Remote PC Manager - macOS uninstaller
#
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV="$PROJECT_ROOT/.venv"
CONFIG_DIR="$HOME/Library/Application Support/RemotePCManager"
LOG_DIR="$HOME/Library/Logs/RemotePCManager"
PLIST="$HOME/Library/LaunchAgents/com.remotepcmanager.agent.plist"

bold() { printf '\033[1m%s\033[0m\n' "$1"; }
info() { printf '  %s\n' "$1"; }

bold "Remote PC Manager - uninstaller"
echo

bold "Stopping the agent"
if [ -x "$VENV/bin/python" ]; then
    (cd "$PROJECT_ROOT" && "$VENV/bin/python" -m installer.install_agent uninstall) || true
else
    launchctl bootout "gui/$(id -u)/com.remotepcmanager.agent" 2>/dev/null || true
    launchctl unload -w "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
fi

# Stop a copy started by hand.
pkill -f "client.main" 2>/dev/null || true
info "Agent stopped"

echo
bold "Removing the LaunchAgent"
if [ -f "$PLIST" ]; then
    rm -f "$PLIST"
    info "Removed $PLIST"
else
    info "No LaunchAgent was installed"
fi

echo
read -r -p "Delete the configuration, including the bot token and shared secret? [y/N]: " drop_config
if [[ "$drop_config" =~ ^[Yy]$ ]]; then
    rm -rf "$CONFIG_DIR"
    info "Removed $CONFIG_DIR"
else
    info "Kept $CONFIG_DIR"
fi

read -r -p "Delete the logs and the audit trail? [y/N]: " drop_logs
if [[ "$drop_logs" =~ ^[Yy]$ ]]; then
    rm -rf "$LOG_DIR"
    info "Removed $LOG_DIR"
else
    info "Kept $LOG_DIR"
fi

read -r -p "Delete the virtual environment? [y/N]: " drop_venv
if [[ "$drop_venv" =~ ^[Yy]$ ]]; then
    rm -rf "$VENV"
    info "Removed $VENV"
else
    info "Kept $VENV"
fi

echo
bold "Uninstalled"
cat <<'EOF'

  The project files themselves were left alone; delete the folder if you
  no longer want them.

  macOS keeps its own record of the permissions you granted. Remove the
  stale entries by hand in:
      System Settings -> Privacy & Security -> Screen Recording / Camera /
      Microphone / Full Disk Access

  If you are decommissioning this machine, also remove it from the bot:
      /device_remove device:<name> confirm:True

EOF
