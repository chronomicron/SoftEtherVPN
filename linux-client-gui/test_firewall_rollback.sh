#!/usr/bin/env bash
set -uo pipefail

TUNNEL_INTERFACE="vpn_vpngate"
RELAY_IP="${1:-}"
RELAY_PORT="${2:-443}"
EXPECTED_COMMENT="SoftEther Sentry connected lockdown test"

if [[ -z "$RELAY_IP" ]]; then
    printf 'Usage: %s <connected-relay-ip> [relay-tcp-port]\n' "$0" >&2
    printf 'Example: %s 219.100.37.118 443\n' "$0" >&2
    exit 2
fi
if ! [[ "$RELAY_PORT" =~ ^[0-9]{1,5}$ ]] || (( RELAY_PORT < 1 || RELAY_PORT > 65535 )); then
    printf 'Relay TCP port must be an integer from 1 to 65535.\n' >&2
    exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
    printf 'Could not find the project Python environment at %s\n' "$PYTHON" >&2
    exit 2
fi

umask 077
RUN_ID="$(date +%s)-${RANDOM}"
REPORT_FILE="/tmp/softether-firewall-rollback-${RUN_ID}.log"
RULES_FILE="/tmp/softether-firewall-rollback-${RUN_ID}.nft"
ROLLBACK_UNIT="softether-firewall-rollback-${RUN_ID}"
ROLLBACK_ARMED=0
TABLE_APPLIED=0
TABLE_REMOVED=0
EGRESS_OK=0
exec > >(tee "$REPORT_FILE") 2>&1

finish_report() {
    rm -f "$RULES_FILE"
    if [[ "$ROLLBACK_ARMED" -eq 1 && "$TABLE_REMOVED" -eq 0 ]]; then
        printf '\nThe rollback timer was left armed as %s.timer.\n' "$ROLLBACK_UNIT"
        printf 'If necessary, first inspect ownership with: sudo nft -a list table inet softether_sentry\n'
        printf 'The expected ownership comment is: %s\n' "$EXPECTED_COMMENT"
        printf 'Only after confirming that comment, remove with: sudo nft delete table inet softether_sentry\n'
    fi
}
trap finish_report EXIT

printf 'SoftEther five-minute firewall rollback test\n'
printf 'Relay: %s:%s\nTunnel: %s\nReport: %s\n' \
    "$RELAY_IP" "$RELAY_PORT" "$TUNNEL_INTERFACE" "$REPORT_FILE"
printf 'This applies the temporary firewall table to the client VM only.\n'
printf 'A systemd timer is armed first and should delete the table after five minutes.\n\n'

printf '=== Verify connected routing ===\n'
ip -brief address show dev "$TUNNEL_INTERFACE" || true
tunnel_route="$(ip -4 route get 1.1.1.1 2>&1)"
printf '%s\n' "$tunnel_route"
if ! grep -Eq "(^|[[:space:]])dev[[:space:]]+$TUNNEL_INTERFACE([[:space:]]|$)" <<<"$tunnel_route"; then
    printf 'Public IPv4 routing is not using %s. Nothing was applied.\n' "$TUNNEL_INTERFACE"
    exit 1
fi
relay_route="$(ip -4 route get "$RELAY_IP" 2>&1)"
printf '\nRelay route:\n%s\n' "$relay_route"
underlay="$(awk '{for (i=1; i<=NF; i++) if ($i == "dev") {print $(i+1); exit}}' <<<"$relay_route")"
if [[ -z "$underlay" || "$underlay" == "$TUNNEL_INTERFACE" ]]; then
    printf 'Could not verify a distinct underlay route to the relay. Nothing was applied.\n'
    exit 1
fi
printf '\nUnderlay interface: %s\n' "$underlay"

printf '\n=== Read-only firewall preflight and syntax check ===\n'
if ! sudo "$PYTHON" -m sentry.manual_firewall_check \
    --underlay "$underlay" \
    --tunnel "$TUNNEL_INTERFACE" \
    --relay "$RELAY_IP" \
    --port "$RELAY_PORT"; then
    printf 'The read-only check failed. Nothing was applied.\n'
    exit 1
fi

printf '\nChecking VPN egress before the timer test:\n'
if curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nBaseline VPN egress succeeded.\n'
else
    printf '\nBaseline VPN egress failed. Nothing was applied.\n'
    exit 1
fi

if ! "$PYTHON" -m sentry.manual_firewall_policy \
    --underlay "$underlay" \
    --tunnel "$TUNNEL_INTERFACE" \
    --relay "$RELAY_IP" \
    --port "$RELAY_PORT" >"$RULES_FILE"; then
    printf 'Could not render the policy. Nothing was applied.\n'
    exit 1
fi

printf '\nArm rollback, then apply the temporary table.\n'
printf 'After application, leave the table untouched and wait about five minutes.\n'
read -r -p 'Press Enter to continue, or Ctrl+C to cancel. '
if ! sudo systemd-run --unit="$ROLLBACK_UNIT" --on-active=5m \
    /usr/sbin/nft delete table inet softether_sentry; then
    printf 'Could not arm the rollback timer. Nothing was applied.\n'
    exit 1
fi
ROLLBACK_ARMED=1

if ! sudo nft --file "$RULES_FILE"; then
    printf 'nft apply failed. The rollback remains armed in case the table was partially loaded.\n'
    exit 1
fi
TABLE_APPLIED=1
printf 'Temporary table applied. Confirming it is present:\n'
if ! sudo nft -a list table inet softether_sentry; then
    printf 'Could not inspect the test table. The rollback remains armed.\n'
    exit 1
fi

printf '\nWaiting for the five-minute systemd rollback. Do not delete the table manually.\n'
printf 'You can continue using this VM through the VPN.\n'
elapsed=0
while (( elapsed < 390 )); do
    if ! sudo nft list table inet softether_sentry >/dev/null 2>&1; then
        TABLE_REMOVED=1
        break
    fi
    sleep 5
    elapsed=$((elapsed + 5))
    printf 'Waited %s seconds; table is still present.\n' "$elapsed"
done

printf '\nRollback service journal:\n'
sudo journalctl -u "$ROLLBACK_UNIT.service" --no-pager -n 20 || true
printf '\nRollback timer/service state:\n'
sudo systemctl status "$ROLLBACK_UNIT.timer" "$ROLLBACK_UNIT.service" --no-pager -n 15 || true

if [[ "$TABLE_REMOVED" -eq 0 ]]; then
    printf '\nFAIL: the table remained after the 6.5-minute wait. The rollback timer is still armed if active.\n'
    printf 'Do not start another firewall test until the table and timer are inspected.\n'
    exit 1
fi

printf '\nThe table disappeared without manual deletion.\n'
printf 'Route after automatic rollback:\n'
ip -4 route get 1.1.1.1 || true
printf '\nVPN egress after automatic rollback:\n'
if curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    EGRESS_OK=1
    printf '\nVPN egress succeeded after rollback.\n'
else
    printf '\nThe table expired, but VPN egress did not recover. Check route and DNS state.\n'
fi

if [[ "$TABLE_APPLIED" -eq 1 && "$TABLE_REMOVED" -eq 1 && "$EGRESS_OK" -eq 1 ]]; then
    printf '\nAutomatic rollback result: PASS.\n'
    ROLLBACK_ARMED=0
else
    printf '\nAutomatic rollback result: CHECK REQUIRED.\n'
    exit 1
fi

printf 'No firewall table should remain from this test. Report saved to %s\n' "$REPORT_FILE"
read -r -p 'Press Enter to leave the report visible. '
