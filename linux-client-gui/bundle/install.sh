#!/usr/bin/env bash
set -Eeuo pipefail

BUNDLE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_SOURCE="$BUNDLE_DIR/app"
APP_PREFIX=/opt/softether-gui
SENTRY_PREFIX=/usr/lib/softether-gui
UNIT_PATH=/etc/systemd/system/softether-sentry.service
LAUNCHER_PATH=/usr/local/bin/softether-gui
DESKTOP_PATH=/usr/share/applications/softether-gui.desktop

if [[ "${EUID}" -eq 0 ]]; then
  printf 'Run this installer as the desktop user. It will request sudo when needed.\n' >&2
  exit 2
fi
if [[ "$(uname -m)" != x86_64 ]]; then
  printf 'This prototype bundle targets x86_64 systems. Detected %s.\n' "$(uname -m)" >&2
  exit 2
fi
if [[ ! -f "$APP_SOURCE/main.py" || ! -f "$APP_SOURCE/systemd/softether-sentry.service" ]]; then
  printf 'Bundle is incomplete. Extract the full tarball and run install.sh from its directory.\n' >&2
  exit 2
fi
if ! command -v apt-get >/dev/null 2>&1 || ! command -v systemctl >/dev/null 2>&1; then
  printf 'This prototype requires a Debian, Ubuntu, or Linux Mint system with APT and systemd. No system changes were made.\n' >&2
  exit 2
fi
if ! command -v sudo >/dev/null 2>&1; then
  printf 'The sudo command is required for installation. Install sudo from your distribution repositories, then rerun this script.\n' >&2
  exit 2
fi

softether_page_opened=false
while true; do
  missing=()
  python_ok=false
  if command -v python3 >/dev/null 2>&1 \
    && python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    python_ok=true
  else
    missing+=("Python 3.10 or newer")
  fi
  if [[ "$python_ok" == true ]]; then
    venv_probe="$(mktemp -d)"
    if ! python3 -m venv "$venv_probe/check" >/dev/null 2>&1 \
      || ! "$venv_probe/check/bin/python" -m pip --version >/dev/null 2>&1; then
      missing+=("python3-venv")
    fi
    rm -rf -- "$venv_probe"
  else
    missing+=("python3-venv")
  fi
  if ! command -v pkexec >/dev/null 2>&1; then
    missing+=("policykit-1 (pkexec)")
  fi
  for binary in /usr/local/vpnclient/vpnclient /usr/local/vpnclient/vpncmd; do
    if [[ ! -x "$binary" ]]; then
      missing+=("$binary")
    fi
  done
  if ((${#missing[@]} == 0)); then
    break
  fi

  printf '\nPrerequisite check found items to install before setup can continue.\n'
  printf '  - %s\n' "${missing[@]}"
  printf '\nFor Python or PolicyKit, install the distribution packages with:\n'
  printf '  sudo apt-get install python3 python3-venv policykit-1\n'
  printf '\nFor SoftEther, install the Linux x64 VPN Client from:\n'
  printf '  https://www.softether.org/Download\n'
  printf 'Use the included Linux instructions. Sentry requires executable files at:\n'
  printf '  /usr/local/vpnclient/vpnclient\n  /usr/local/vpnclient/vpncmd\n'
  if [[ "$softether_page_opened" == false ]] && command -v xdg-open >/dev/null 2>&1 \
    && [[ ! -x /usr/local/vpnclient/vpnclient || ! -x /usr/local/vpnclient/vpncmd ]]; then
    xdg-open 'https://www.softether.org/Download' >/dev/null 2>&1 &
    softether_page_opened=true
  fi
  printf '\nInstall the listed prerequisite(s), then press Enter to check again. Press Ctrl+C to cancel.\n'
  read -r _continue </dev/tty || exit 1
done

printf 'Prerequisite check passed. Preparing the application install.\n'

install_user="$(id -un)"
if ! getent passwd "$install_user" >/dev/null; then
  printf 'Could not identify the desktop account for installation.\n' >&2
  exit 2
fi

if systemctl is-active --quiet softether-sentry.service 2>/dev/null; then
  printf 'Updating Sentry can interrupt an active VPN. The current service will be stopped and restarted.\n'
  read -r -p 'Continue with installation? [y/N] ' answer </dev/tty || answer=""
  if [[ "$answer" != y && "$answer" != Y ]]; then
    printf 'Installation cancelled.\n'
    exit 1
  fi
fi

sudo -v

stage="$APP_PREFIX.stage.$$"
sudo rm -rf -- "$stage"
sudo install -d -o root -g root -m 0755 "$stage"
sudo cp -a "$APP_SOURCE/." "$stage/"
sudo chown -R root:root "$stage"
sudo chmod -R go-w "$stage"
sudo python3 -m venv "$stage/venv"
sudo "$stage/venv/bin/python" -m pip install --disable-pip-version-check -r "$stage/bundle-requirements.txt"

if ! getent group softether-sentry >/dev/null; then
  sudo groupadd --system softether-sentry
fi
sudo usermod -aG softether-sentry "$install_user"

if systemctl is-active --quiet softether-sentry.service 2>/dev/null; then
  sudo systemctl stop softether-sentry.service
fi
sudo install -d -o root -g root -m 0755 "$SENTRY_PREFIX"
sudo rm -f -- "$SENTRY_PREFIX"/*.py
sudo install -o root -g root -m 0644 "$APP_SOURCE"/sentry/*.py "$SENTRY_PREFIX/"
sudo install -o root -g root -m 0644 "$APP_SOURCE/systemd/softether-sentry.service" "$UNIT_PATH"
sudo install -d -o root -g root -m 0755 "$UNIT_PATH.d"
sudo install -o root -g root -m 0644 \
  "$APP_SOURCE/systemd/10-control-group.conf" "$UNIT_PATH.d/10-control-group.conf"

if [[ -e "$APP_PREFIX" ]]; then
  sudo rm -rf -- "$APP_PREFIX.previous"
  sudo mv -- "$APP_PREFIX" "$APP_PREFIX.previous"
fi
sudo mv -- "$stage" "$APP_PREFIX"
sudo rm -rf -- "$APP_PREFIX.previous"

sudo tee "$LAUNCHER_PATH" >/dev/null <<'LAUNCHER'
#!/usr/bin/env bash
set -Eeuo pipefail
if ! id -nG | tr ' ' '\n' | grep -Fxq softether-sentry; then
  printf 'Your account was added to the softether-sentry group. Sign out of Linux and back in, then launch SoftEther VPN GUI again.\n' >&2
  exit 1
fi
if ! systemctl is-active --quiet softether-sentry.service; then
  pkexec /usr/bin/systemctl start softether-sentry.service || exit $?
fi
exec /opt/softether-gui/venv/bin/python /opt/softether-gui/main.py "$@"
LAUNCHER
sudo chmod 0755 "$LAUNCHER_PATH"

sudo tee "$DESKTOP_PATH" >/dev/null <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=SoftEther VPN GUI
Comment=Browse and connect to SoftEther VPN servers
Exec=/usr/local/bin/softether-gui
Terminal=false
Categories=Network;VPN;
StartupNotify=true
DESKTOP
sudo chmod 0644 "$DESKTOP_PATH"
sudo systemctl daemon-reload

printf '\nInstall complete.\n'
printf 'The SoftEther VPN Client must already be installed and configured on this system.\n'
printf 'Your account was added to softether-sentry. Sign out and back in before launching the GUI.\n'
printf 'Launch from the application menu or run softether-gui.\n'
printf 'Remove the GUI with %s/uninstall.sh. Per-user settings and favorites are preserved.\n' "$BUNDLE_DIR"
