#!/usr/bin/env bash
set -Eeuo pipefail

APP_PREFIX=/opt/softether-gui
SENTRY_PREFIX=/usr/lib/softether-gui
UNIT_PATH=/etc/systemd/system/softether-sentry.service
LAUNCHER_PATH=/usr/local/bin/softether-gui
DESKTOP_PATH=/usr/share/applications/softether-gui.desktop

if [[ "${EUID}" -eq 0 ]]; then
  printf 'Run this uninstaller as the desktop user. It will request sudo when needed.\n' >&2
  exit 2
fi
read -r -p 'Remove the GUI and managed Sentry service? User settings and SoftEther VPN Client files will be kept. [y/N] ' answer </dev/tty || answer=""
if [[ "$answer" != y && "$answer" != Y ]]; then
  printf 'Uninstall cancelled.\n'
  exit 1
fi

sudo -v
if systemctl is-active --quiet softether-sentry.service 2>/dev/null; then
  sudo systemctl stop softether-sentry.service
fi
sudo rm -f -- "$UNIT_PATH" "$UNIT_PATH.d/10-control-group.conf" "$LAUNCHER_PATH" "$DESKTOP_PATH"
sudo rmdir --ignore-fail-on-non-empty "$UNIT_PATH.d" 2>/dev/null || true
sudo systemctl daemon-reload
sudo rm -rf -- "$APP_PREFIX" "$SENTRY_PREFIX"
printf 'GUI and managed Sentry files removed. User settings, SoftEther Client files, and the softether-sentry group were preserved.\n'
