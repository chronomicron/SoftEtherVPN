#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
RUN_ID="$(date +%s)-${RANDOM}"
ROLLBACK_UNIT="softether-fw-apply-recovery-${RUN_ID}"
ROLLBACK_ARMED=0
RELEASED=0

if [[ ! -x "$PYTHON" ]]; then
    printf 'Project Python environment not found at %s\n' "$PYTHON" >&2
    exit 2
fi
if ! systemctl is-active --quiet softether-sentry.service; then
    printf 'Managed Sentry service is not active. Start it before this test.\n' >&2
    exit 2
fi

finish() {
    if [[ "$ROLLBACK_ARMED" -eq 1 && "$RELEASED" -eq 0 ]]; then
        printf '\nRollback remains armed as %s.timer.\n' "$ROLLBACK_UNIT"
    fi
}
trap finish EXIT

printf 'Connected firewall status recovery test\n'
printf 'This test changes only the Sentry-owned table and has a five-minute rollback.\n'
printf 'Make sure VPN Gate is connected and the Sentry firewall is currently inactive.\n'
read -r -p 'Press Enter to arm the timer, or Ctrl+C to cancel. '

sudo systemd-run --unit="$ROLLBACK_UNIT" --on-active=5m \
    /usr/sbin/nft delete table inet softether_sentry
ROLLBACK_ARMED=1

printf '\nIn the GUI, enable the Sentry firewall and wait until it reports Active.\n'
read -r -p 'Press Enter once the firewall reports Active. '
sudo nft list table inet softether_sentry >/dev/null

printf '\nAdding a harmless rule to the Sentry table to simulate post-apply verification drift.\n'
sudo nft add rule inet softether_sentry output oifname lo counter accept \
    comment 'sentry-apply-recovery-test'

printf '\nChecking Sentry status. It should be unknown and Release should remain available.\n'
"$PYTHON" - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

status = exchange(SYSTEM_SOCKET_PATH, "get_status")
for key in ("firewall_status", "firewall_detail", "firewall_release_available"):
    print(f"{key}: {status.get(key)}")
if status.get("firewall_status") != "unknown":
    raise SystemExit("Expected firewall status to become unknown after the rule change.")
if status.get("firewall_release_available") is not True:
    raise SystemExit("Expected Release to remain available for the owned table.")
PY

printf '\nIn the GUI, confirm status is Unknown and Release is available.\n'
printf 'Click Release, then return here.\n'
read -r -p 'Press Enter after Release completes. '
if sudo nft list table inet softether_sentry >/dev/null 2>&1; then
    printf 'The Sentry table remains. Leave the rollback armed and inspect its ownership.\n' >&2
    exit 1
fi

sudo systemctl stop "$ROLLBACK_UNIT.timer" 2>/dev/null || true
ROLLBACK_ARMED=0
RELEASED=1
printf 'Unknown status preserved Release access, and Release removed the Sentry table.\n'
