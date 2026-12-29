#!/usr/bin/env bash
set -Eeuo pipefail

GUI_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$GUI_DIR/.venv"
STATE_ROOT="${XDG_STATE_HOME:-$HOME/.local/state}"
LOG_DIR="$STATE_ROOT/softether-gui-preview"
LOG_FILE="$LOG_DIR/setup.log"

mkdir -p "$LOG_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1

printf '\nSoftEther VPN GUI preview setup\n'
printf 'Setup log: %s\n\n' "$LOG_FILE"
printf '%s\n' \
  'This prepares the GUI preview only. It does not install SoftEther VPN Client,' \
  'install the managed Sentry service, or change routes, DNS, or firewall rules.' \
  'Python packages will be installed in a local .venv directory for this preview.' \
  'A network connection is needed to download PySide6 if it is not already present.' \

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  if ! python3 -m venv "$VENV_DIR"; then
    if ! command -v apt-get >/dev/null 2>&1; then
      printf '\nCould not create a Python virtual environment. Install python3-venv for your distribution and rerun this script.\n' >&2
      exit 1
    fi
    printf '\nPython venv support is missing. The setup can install the Mint/Debian package python3-venv.\n'
    read -r -p 'Install python3-venv now using sudo? [y/N] ' install_venv
    if [[ ! "$install_venv" =~ ^([Yy]|[Yy][Ee][Ss])$ ]]; then
      printf 'Setup stopped. Install python3-venv and rerun this script.\n'
      exit 1
    fi
    sudo apt-get update
    sudo apt-get install -y python3-venv
    python3 -m venv "$VENV_DIR"
  fi
fi

if ! "$VENV_DIR/bin/python" -c 'import PySide6' >/dev/null 2>&1; then
  printf '\nInstalling the GUI dependency from requirements.txt into the local preview environment.\n'
  "$VENV_DIR/bin/python" -m pip install --disable-pip-version-check -r "$GUI_DIR/requirements.txt"
fi

printf '\nPreview environment is ready.\n'
if command -v vpncmd >/dev/null 2>&1 && command -v vpnclient >/dev/null 2>&1 \
  && systemctl is-active --quiet softether-sentry.service 2>/dev/null; then
  printf '%s\n' 'SoftEther Client and managed Sentry appear to be installed. The GUI will check local access when it starts.'
else
  printf '%s\n' 'SoftEther Client or managed Sentry was not detected. You can check the UI and catalog, but VPN connection and system routing will not be available.'
fi

printf '\nStarting the GUI. Close its window to return here.\n'
cd "$GUI_DIR"
export PATH="$VENV_DIR/bin:$PATH"
"$GUI_DIR/translations/build_translations.sh"
"$VENV_DIR/bin/python" "$GUI_DIR/main.py"
