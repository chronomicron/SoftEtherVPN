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

instruction() { printf '\033[1;33m%s\033[0m\n' "$*"; }
problem() { printf '\033[1;31m%s\033[0m\n' "$*" >&2; }
passed() { printf '\033[1;32m%s\033[0m\n' "$*"; }

# Resolve the local sentry package even when the caller starts this script
# from another working directory.
cd -- "$SCRIPT_DIR"

if [[ "$EUID" -ne 0 ]]; then
    problem 'Run with sudo so the temporary nftables table and rollback can be managed.'
    exit 2
fi
if [[ ! -x "$PYTHON" ]]; then
    problem "Project Python environment not found at $PYTHON"
    exit 2
fi
if ! systemctl is-active --quiet softether-sentry.service; then
    problem 'Sentry service is not active. Start it before this test.'
    exit 2
fi
if /usr/sbin/nft list table "$SENTRY_TABLE_FAMILY" "$SENTRY_TABLE_NAME" >/dev/null 2>&1; then
    problem 'Sentry firewall is already active. Release it before this test.'
    exit 2
fi
if /usr/sbin/nft list table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1; then
    problem 'The temporary probe table already exists. Inspect it before continuing.'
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
    problem 'Expected connected VPN, active DHCP/routes/DNS, and inactive firewall. Stop and inspect.'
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
instruction 'The VPN, DHCP, routes, and DNS must be active, with Sentry firewall Inactive.'
instruction 'Press Enter to arm rollback and begin, or Ctrl+C to cancel.'
read -r

systemd-run --unit="$UNIT" --on-active=5m /usr/sbin/nft delete table \
    "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
/usr/sbin/nft add table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
passed 'PASS temporary empty table created; existing tables were not modified.'

instruction 'In the GUI, click Enable once. Sentry should add its own table while leaving the unrelated probe table untouched. Confirm the GUI reports Active.'
instruction 'Press Enter after the GUI reports Active.'
read -r

status="$($PYTHON - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

result = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)
for key in ("vpn_connection", "dhcp_status", "route_status", "dns_status", "firewall_status"):
    print(f"{key}={result.get(key, 'unknown')}")
PY
)"
printf '%s\n' "$status"
if [[ "$status" != $'vpn_connection=connected\ndhcp_status=active\nroute_status=active\ndns_status=active\nfirewall_status=active' ]]; then
    problem 'FAIL expected VPN, DHCP, routes, DNS, and Sentry firewall active.'
    instruction 'If the GUI reports Active, explicitly Release it before continuing.'
    exit 1
fi
if ! /usr/sbin/nft list table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1; then
    problem 'FAIL the unrelated probe table was removed during the Enable request.'
    exit 1
fi
passed 'PASS Sentry is active alongside the unrelated table.'
instruction 'In the GUI, click Release and wait for Inactive.'
instruction 'Press Enter after Release completes.'
read -r

status="$($PYTHON - <<'PY'
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

result = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)
print(f"firewall_status={result.get('firewall_status', 'unknown')}")
PY
)"
if [[ "$status" != "firewall_status=inactive" ]]; then
    problem 'FAIL Sentry firewall did not report Inactive after Release.'
    exit 1
fi
passed 'PASS Release removed only the Sentry table.'
if ! /usr/sbin/nft list table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME" >/dev/null 2>&1; then
    problem 'FAIL the unrelated probe table was removed during Release.'
    exit 1
fi
passed 'PASS unrelated probe table remains present.'

/usr/sbin/nft delete table "$PROBE_TABLE_FAMILY" "$PROBE_TABLE_NAME"
systemctl stop "$TIMER" >/dev/null 2>&1 || true
trap - EXIT INT TERM
passed 'PASS removed only the temporary probe table; rollback timer stopped.'
