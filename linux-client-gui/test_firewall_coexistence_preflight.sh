#!/usr/bin/env bash
set -euo pipefail

readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SENTRY_TABLE_FAMILY="inet"
readonly SENTRY_TABLE_NAME="softether_sentry"
readonly PROBE_TABLE_FAMILY="inet"
readonly PROBE_TABLE_NAME="softether_preflight_probe"
readonly PYTHON="$SCRIPT_DIR/.venv/bin/python"
readonly UNIT="softether-fw-preflight-$(date +%s)-$$"
readonly TIMER="${UNIT}.timer"

# Resolve the local sentry package even when the caller starts this script
# from another working directory.
cd -- "$SCRIPT_DIR"

if [[ "$EUID" -ne 0 ]]; then
    printf 'Run with sudo so the temporary nftables table and rollback can be managed.\n' >&2
    exit 2
fi
if [[ ! -x "$PYTHON" ]]; then
    printf 'Project Python environment not found at %s\n' "$PYTHON" >&2
    exit 2
fi
if ! systemctl is-active --quiet softether-sentry.service; then
    printf 'Sentry service is not active. Start it before this test.\n' >&2
    exit 2
fi
if /usr/sbin/nft list table "$SENTRY_TABLE_FAMILY" "$SENTRY_TABLE_NAME" >/dev/null 2>&1; then
    printf 'Sentry firewall is already active. Release it before this test.\n' >&2
    exit 2
fi
if /usr/sbin/nft list table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1; then
    printf 'The temporary probe table already exists. Inspect it before continuing.\n' >&2
    exit 2
fi

status="$($PYTHON - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

result = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)
for key in ("vpn_connection", "dhcp_status", "route_status", "dns_status", "firewall_status"):
    print(f"{key}={result.get(key, 'unknown')}")
PY
)"
printf '%s\n' "$status"
if [[ "$status" != $'vpn_connection=connected\ndhcp_status=active\nroute_status=active\ndns_status=active\nfirewall_status=inactive' ]]; then
    printf 'Expected connected VPN, active DHCP/routes/DNS, and inactive firewall. Stop and inspect.\n' >&2
    exit 2
fi

cleanup() {
    /usr/sbin/nft delete table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1 || true
    systemctl stop "$TIMER" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

printf 'Sentry preflight coexistence check\n'
printf 'This creates an empty nftables table. It has no chains and changes no packet handling.\n'
printf 'Rollback removes only %s %s.\n\n' "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
printf 'The VPN, DHCP, routes, and DNS must be active, with Sentry firewall Inactive.\n'
read -r -p 'Press Enter to arm rollback and begin, or Ctrl+C to cancel. '

systemd-run --unit="$UNIT" --on-active=5m /usr/sbin/nft delete table \
    "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
/usr/sbin/nft add table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
printf '\nPASS temporary empty table created; existing tables were not modified.\n'

printf '\nIn the GUI, click Enable once. The request should be refused because an\n'
printf 'unrelated nftables table exists. Confirm the GUI reports the preflight refusal.\n'
read -r -p 'Press Enter after the GUI has finished the Enable request. '

status="$($PYTHON - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

result = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)
for key in ("vpn_connection", "dhcp_status", "route_status", "dns_status", "firewall_status"):
    print(f"{key}={result.get(key, 'unknown')}")
PY
)"
printf '%s\n' "$status"
if [[ "$status" != $'vpn_connection=connected\ndhcp_status=active\nroute_status=active\ndns_status=active\nfirewall_status=inactive' ]]; then
    printf 'FAIL expected VPN, DHCP, routes, and DNS active with firewall inactive after refusal.\n'
    printf 'The probe table will be removed. If the GUI reports Active, explicitly Release it.\n'
    exit 1
fi
if ! /usr/sbin/nft list table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1; then
    printf 'FAIL the unrelated probe table was removed during the Enable request.\n'
    exit 1
fi
printf 'PASS Enable was refused, Sentry remains inactive, and the unrelated table remains present.\n'

/usr/sbin/nft delete table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
systemctl stop "$TIMER" >/dev/null 2>&1 || true
trap - EXIT INT TERM
printf 'PASS removed only the temporary probe table; rollback timer stopped.\n'
