#!/usr/bin/env bash
#
# Remote PC Manager - macOS installer (Intel and Apple Silicon)
#
#   ./installer/macos/install.sh
#
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV="$PROJECT_ROOT/.venv"
MIN_PYTHON_MINOR=12

bold() { printf '\033[1m%s\033[0m\n' "$1"; }
fail() { printf '\033[31mERROR:\033[0m %s\n' "$1" >&2; exit 1; }
info() { printf '  %s\n' "$1"; }

bold "Remote PC Manager - macOS installer"
echo

ARCH="$(uname -m)"
case "$ARCH" in
    arm64) info "Architecture: Apple Silicon (arm64)" ;;
    x86_64) info "Architecture: Intel (x86_64)" ;;
    *) fail "Unsupported architecture: $ARCH" ;;
esac
info "macOS version: $(sw_vers -productVersion)"

# -- Python ---------------------------------------------------------------

PYTHON_BIN=""
for candidate in python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        version="$("$candidate" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
        major="${version%%.*}"
        minor="${version##*.}"
        if [ "$major" -eq 3 ] && [ "$minor" -ge "$MIN_PYTHON_MINOR" ]; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

if [ -z "$PYTHON_BIN" ]; then
    echo
    fail "Python 3.$MIN_PYTHON_MINOR or newer was not found.

Install it with Homebrew:
    brew install python@3.12

or download it from https://www.python.org/downloads/macos/"
fi

info "Python: $($PYTHON_BIN --version) at $(command -v "$PYTHON_BIN")"
echo

# -- Virtual environment --------------------------------------------------

bold "Creating the virtual environment"
if [ -d "$VENV" ]; then
    info "Reusing $VENV"
else
    "$PYTHON_BIN" -m venv "$VENV"
    info "Created $VENV"
fi

"$VENV/bin/python" -m pip install --quiet --upgrade pip
info "pip upgraded"

bold "Installing dependencies"
"$VENV/bin/python" -m pip install --quiet -r "$PROJECT_ROOT/requirements.txt"
info "Core dependencies installed"

echo
read -r -p "Install optional camera and microphone support? [y/N]: " want_media
if [[ "$want_media" =~ ^[Yy]$ ]]; then
    "$VENV/bin/python" -m pip install --quiet -r "$PROJECT_ROOT/requirements-media.txt"
    info "Camera and microphone support installed"
else
    info "Skipped; /camera and /audio will report that support is missing"
fi

# -- Configuration --------------------------------------------------------

echo
bold "Configuration"
cd "$PROJECT_ROOT"
"$VENV/bin/python" -m installer.setup_wizard

# -- Permissions ----------------------------------------------------------

echo
bold "macOS permissions you must grant by hand"
cat <<'PERMS'
  macOS blocks screen, camera and microphone access until you approve it.
  No installer can grant these for you.

    System Settings -> Privacy & Security -> Screen Recording   (for /screen)
    System Settings -> Privacy & Security -> Camera             (for /camera)
    System Settings -> Privacy & Security -> Microphone         (for /audio)
    System Settings -> Privacy & Security -> Full Disk Access   (optional)

  Enable the entry for whichever program runs the agent: Terminal if you
  start it by hand, or Python if it runs as a LaunchAgent.

  Restart the agent after changing any of these.
PERMS

echo
bold "Installation complete"
cat <<EOF

  Start the agent now:
      cd "$PROJECT_ROOT"
      .venv/bin/python -m client.main

  Autostart control:
      .venv/bin/python -m installer.install_agent status
      .venv/bin/python -m installer.install_agent uninstall

  Logs:
      ~/Library/Logs/RemotePCManager/

EOF
