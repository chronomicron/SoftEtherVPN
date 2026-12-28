#!/usr/bin/env bash
set -euo pipefail

RELAY_IP="${1:-}"
RELAY_PORT="${2:-443}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
RUN_ID="$(date +%s)-${RANDOM}"
RULES_FILE="/tmp/softether-fw-repair-${RUN_ID}.nft"
ROLLBACK_UNIT="softether-fw-repair-${RUN_ID}"
ROLLBACK_ARMED=0
REPAIRED=0

if [[ -z "$RELAY_IP" || ! "$RELAY_PORT" =~ ^[0-9]{1,5}$ ]] || (( RELAY_PORT < 1 || RELAY_PORT > 65535 )); then
    printf 'Usage: %s <connected-relay-ip> [relay-tcp-port]\n' "$0" >&2
    exit 2
fi
if [[ ! -x "$PYTHON" ]] || ! systemctl is-active --quiet softether-sentry.service; then
    printf 'Project Python or managed Sentry service is unavailable.\n' >&2
    exit 2
fi

finish() {
    rm -f "$RULES_FILE"
    if [[ "$ROLLBACK_ARMED" -eq 1 && "$REPAIRED" -eq 0 ]]; then
        printf '\nRollback remains armed as %s.timer and will restore the original policy.\n' "$ROLLBACK_UNIT"
    fi
}
trap finish EXIT

printf 'Sentry table-loss and explicit-repair test, limited to this VM.\n'
printf 'This briefly removes the Sentry table. Do not run on a daily-use host.\n'
printf '\n=== %s ===\n' "$(date '+%F %T %Z')"
ip -4 route get "$RELAY_IP"
ip -4 route get 1.1.1.1
if ! ip -4 route get 1.1.1.1 | grep -Eq 'dev vpn_vpngate([[:space:]]|$)'; then
    printf 'Public IPv4 is not routed through vpn_vpngate. Nothing was changed.\n' >&2
    exit 1
fi

OWNER="$(sudo /usr/bin/python3 -c 'import json; print(json.load(open("/var/lib/softether-sentry/firewall-table.json"))["ownership_comment"])')"
if [[ ! "$OWNER" =~ ^SoftEther\ Sentry\ connected\ lockdown\ [a-f0-9]{32}$ ]]; then
    printf 'Could not validate the Sentry ownership marker. Nothing was changed.\n' >&2
    exit 1
fi
UNDERLAY="$(ip -4 route get "$RELAY_IP" | awk '{for (i=1;i<=NF;i++) if ($i=="dev") {print $(i+1); exit}}')"
"$PYTHON" -m sentry.manual_firewall_policy \
    --underlay "$UNDERLAY" --tunnel vpn_vpngate --relay "$RELAY_IP" \
    --port "$RELAY_PORT" --ownership-comment "$OWNER" >"$RULES_FILE"
chmod 0644 "$RULES_FILE"
sudo nft --check --file "$RULES_FILE"

printf '\nArm a five-minute restoration timer before removing the table.\n'
read -r -p 'Press Enter to continue, or Ctrl+C to cancel. '
sudo systemd-run --unit="$ROLLBACK_UNIT" --on-active=5m \
    /usr/sbin/nft --file "$RULES_FILE"
ROLLBACK_ARMED=1
sudo nft delete table inet softether_sentry

printf '\nSentry status should now be Unknown, with Repair and Release available.\n'
"$PYTHON" - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

status = exchange(SYSTEM_SOCKET_PATH, "get_status")
for key in (
    "firewall_status", "firewall_detail", "firewall_release_available",
    "firewall_repair_available",
):
    print(f"{key}: {status.get(key)}")
if status.get("firewall_status") != "unknown":
    raise SystemExit("Expected Unknown status after the owned table was removed.")
if status.get("firewall_repair_available") is not True:
    raise SystemExit("Repair is unavailable. Leave the rollback timer armed.")
PY

printf '\nUse the GUI Repair button and confirm the saved policy reappears as Active.\n'
read -r -p 'Press Enter after the GUI reports Active. '
sudo nft list table inet softether_sentry >/dev/null
"$PYTHON" - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

result = exchange(SYSTEM_SOCKET_PATH, "get_status")
print("firewall_status:", result.get("firewall_status"))
print("firewall_detail:", result.get("firewall_detail"))
if result.get("firewall_status") != "active":
    raise SystemExit("Sentry did not verify the repaired firewall table.")
PY

sudo systemctl stop "$ROLLBACK_UNIT.timer" 2>/dev/null || true
ROLLBACK_ARMED=0
REPAIRED=1
printf 'The missing table was explicitly repaired and verified.\n'
