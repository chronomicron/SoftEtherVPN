#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
MAX_WAIT="${MAX_WAIT_SECONDS:-2400}"
POLL_INTERVAL="${POLL_INTERVAL_SECONDS:-30}"
REPORT_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/SoftEtherVPN/LinuxClientGui/test-reports"
mkdir -p "$REPORT_DIR"
chmod 0700 "$REPORT_DIR"
REPORT="$REPORT_DIR/dhcp-firewall-renewal-$(date +%Y%m%d-%H%M%S).log"

if [[ ! -x "$PYTHON" ]]; then
    printf 'Project Python environment not found at %s\n' "$PYTHON" >&2
    exit 2
fi
if ! [[ "$MAX_WAIT" =~ ^[0-9]+$ ]] || (( MAX_WAIT < 60 || MAX_WAIT > 7200 )); then
    printf 'MAX_WAIT_SECONDS must be between 60 and 7200.\n' >&2
    exit 2
fi
if ! [[ "$POLL_INTERVAL" =~ ^[0-9]+$ ]] || (( POLL_INTERVAL < 5 || POLL_INTERVAL > 300 )); then
    printf 'POLL_INTERVAL_SECONDS must be between 5 and 300.\n' >&2
    exit 2
fi

exec > >(tee "$REPORT") 2>&1
printf 'Live DHCP renewal with the Sentry firewall active\n'
printf 'Started at %s. Report: %s\n' "$(date '+%F %T %Z')" "$REPORT"
printf 'This uses the VPN relay lease. The default wait is 40 minutes.\n'
printf 'Polling every %s seconds. The report is saved outside /tmp.\n' "$POLL_INTERVAL"

RUNNER=("$PYTHON")
if command -v systemd-inhibit >/dev/null 2>&1; then
    RUNNER=(systemd-inhibit --what=sleep --mode=block \
        --why='Keep the SoftEther DHCP renewal test running' "$PYTHON")
    printf 'Guest sleep is inhibited while this test runs.\n'
else
    printf 'Warning: systemd-inhibit is unavailable. Keep the VM awake manually.\n'
fi

MAX_WAIT_SECONDS="$MAX_WAIT" POLL_INTERVAL_SECONDS="$POLL_INTERVAL" \
    "${RUNNER[@]}" - <<'PY'
import os
import time

from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

def get_status():
    return exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)

status = get_status()
for key in (
    "dhcp_status", "dhcp_interface", "dhcp_address", "dhcp_lifetime_seconds",
    "route_status", "dns_status", "firewall_status", "firewall_detail",
):
    print(f"{key}: {status.get(key)}")
if status.get("dhcp_status") != "active":
    raise SystemExit("A live Sentry DHCP lease is required. Connect in the GUI first.")
if status.get("route_status") != "active" or status.get("dns_status") != "active":
    raise SystemExit("Sentry routes and VPN DNS must both be active before the test.")
if status.get("firewall_status") != "active":
    raise SystemExit("Enable the Sentry firewall in the GUI before running this test.")
lifetime = status.get("dhcp_lifetime_seconds")
if not isinstance(lifetime, int) or isinstance(lifetime, bool) or lifetime < 120:
    raise SystemExit("Sentry did not report a usable lease lifetime.")
start_detail = str(status.get("dhcp_detail", ""))
print(f"\nExpected T1 renewal in about {lifetime // 2} seconds.")
print("Keep the VPN and firewall active. Polling Sentry every five seconds.\n")

deadline = time.monotonic() + int(os.environ.get("MAX_WAIT_SECONDS", "2400"))
poll_interval = int(os.environ.get("POLL_INTERVAL_SECONDS", "30"))
last_detail = start_detail
while time.monotonic() < deadline:
    time.sleep(poll_interval)
    status = get_status()
    detail = str(status.get("dhcp_detail", ""))
    if detail != last_detail:
        print(f"[{time.strftime('%F %T %Z')}] DHCP detail: {detail}")
        last_detail = detail
    if "Lease renewed" in detail or "Lease rebound" in detail:
        print("\nRenewal/rebind event observed. Checking the protection state.")
        for key in (
            "dhcp_status", "dhcp_address", "dhcp_lifetime_seconds", "route_status",
            "dns_status", "firewall_status", "firewall_detail",
        ):
            print(f"{key}: {status.get(key)}")
        if (
            status.get("dhcp_status") == "active"
            and status.get("route_status") == "active"
            and status.get("dns_status") == "active"
            and status.get("firewall_status") == "active"
        ):
            raise SystemExit(0)
        raise SystemExit("Lease event occurred, but one or more safety states are not active.")
    if status.get("firewall_status") != "active":
        raise SystemExit("Firewall status changed during the lease wait. Stop and inspect the GUI.")
    if status.get("dhcp_status") != "active":
        raise SystemExit("DHCP left active state before a lease renewal was confirmed.")

raise SystemExit("Timed out before a renewal/rebind event. Keep the saved report for review.")
PY
