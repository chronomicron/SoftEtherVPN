#!/usr/bin/env bash
set -uo pipefail

TUNNEL_INTERFACE="vpn_vpngate"
RELAY_IP="${1:-}"
RELAY_PORT="${2:-443}"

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
    printf 'Run this from the VM copy that has its project .venv.\n' >&2
    exit 2
fi

umask 077
REPORT_FILE="/tmp/softether-firewall-disconnect-$(date +%Y%m%d-%H%M%S).log"
RULES_FILE="/tmp/softether-connected-lockdown-$(date +%s).nft"
ROLLBACK_UNIT="softether-firewall-rollback-$(date +%s)-${RANDOM}"
ROLLBACK_ARMED=0
tunnel_egress_ok=0
underlay_blocked=0
disconnect_blocked=0
disconnect_cleanup_ok=0
post_cleanup_egress_ok=0
cleanup_ok=0
exec > >(tee "$REPORT_FILE") 2>&1

cleanup_on_exit() {
    rm -f "$RULES_FILE"
    if [[ "$ROLLBACK_ARMED" -eq 1 ]]; then
        printf '\nSafety rollback remains armed as %s.timer. It will delete only table inet softether_sentry.\n' "$ROLLBACK_UNIT"
        printf 'If the test table is already gone, stop the timer with: sudo systemctl stop %s.timer\n' "$ROLLBACK_UNIT"
    fi
}
trap cleanup_on_exit EXIT

started_at="$(date --iso-8601=seconds)"
printf 'SoftEther read-only firewall and disconnect check\n'
printf 'Started: %s\nRelay: %s\nReport file: %s\n\n' "$started_at" "$RELAY_IP" "$REPORT_FILE"
printf 'Stages 1 and 2 are read-only. Stages 3 and 4 temporarily use one named table in the client VM under a 5-minute rollback.\n\n'

printf '=== Stage 1: connected-state snapshot ===\n'
printf 'Tunnel interface: %s\n' "$TUNNEL_INTERFACE"
ip -brief address show dev "$TUNNEL_INTERFACE" || true
printf '\nRoute to public test address:\n'
ip -4 route get 1.1.1.1 || true
printf '\nRoute to selected relay:\n'
relay_route="$(ip -4 route get "$RELAY_IP" 2>&1)"
printf '%s\n' "$relay_route"
underlay="$(awk '{for (i=1; i<=NF; i++) if ($i == "dev") {print $(i+1); exit}}' <<<"$relay_route")"
if [[ -z "$underlay" ]]; then
    printf '\nCould not determine the underlay interface for %s.\n' "$RELAY_IP"
    printf 'Connect the VPN and rerun this script with the active relay IPv4 address.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 2
fi
if [[ "$underlay" == "$TUNNEL_INTERFACE" ]]; then
    printf '\nRelay route unexpectedly uses the VPN interface. Stopping safely.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 2
fi
printf '\nDetected underlay interface: %s\n' "$underlay"
printf '\nDNS link state:\n'
resolvectl status "$TUNNEL_INTERFACE" || true

printf '\n=== Read-only firewall preflight and syntax check ===\n'
if ! sudo "$PYTHON" -m sentry.manual_firewall_check \
    --underlay "$underlay" \
    --tunnel "$TUNNEL_INTERFACE" \
    --relay "$RELAY_IP" \
    --port "$RELAY_PORT"; then
    printf '\nThe read-only firewall check did not pass. No rules were changed.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 1
fi

printf '\n=== Stage 2: disconnect cleanup ===\n'
printf 'Now disconnect in the GUI. Wait for its state to become Idle, then return here.\n'
read -r -p 'Press Enter after the GUI reports Idle. '

printf '\nTunnel interface after disconnect:\n'
ip -brief address show dev "$TUNNEL_INTERFACE" || true
printf '\nPublic route after disconnect:\n'
ip -4 route get 1.1.1.1 || true
printf '\nSentry-owned IPv4 routes after disconnect:\n'
ip -4 route show proto 200 || true
printf '\nVPN-link DNS state after disconnect:\n'
resolvectl status "$TUNNEL_INTERFACE" || true
printf '\nRecent Sentry service journal:\n'
sudo journalctl -u softether-sentry.service --since "$started_at" --no-pager -n 80 || true

printf '\n=== Stage 3: temporary connected-state firewall test ===\n'
printf 'Reconnect the GUI to the same relay (%s) and wait for routed VPN status.\n' "$RELAY_IP"
read -r -p 'Press Enter after the GUI reports the VPN is connected and routed. '

printf '\nVPN adapter and route before the firewall test:\n'
ip -brief address show dev "$TUNNEL_INTERFACE" || true
tunnel_route="$(ip -4 route get 1.1.1.1 2>&1)"
printf '%s\n' "$tunnel_route"
if ! grep -Eq "(^|[[:space:]])dev[[:space:]]+$TUNNEL_INTERFACE([[:space:]]|$)" <<<"$tunnel_route"; then
    printf 'Public IPv4 route is not using %s. Skipping firewall application.\n' "$TUNNEL_INTERFACE"
    read -r -p 'Press Enter to keep this report on screen. '
    exit 1
fi
printf '\nRepeating the read-only firewall preflight and syntax check before apply:\n'
if ! sudo "$PYTHON" -m sentry.manual_firewall_check \
    --underlay "$underlay" \
    --tunnel "$TUNNEL_INTERFACE" \
    --relay "$RELAY_IP" \
    --port "$RELAY_PORT"; then
    printf 'The pre-apply check failed. No firewall rules were applied.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 1
fi

printf '\nBaseline public egress through the VPN:\n'
if ! curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nVPN egress check failed. Skipping firewall application.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 1
fi
printf '\n\nBaseline underlay-bound egress check to api.ipify.org:\n'
printf 'This deliberately makes a direct request to a public IP-check service before lockdown.\n'
if ! curl -4 --interface "$underlay" --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nThe baseline underlay-bound request did not succeed, so a later block result would be inconclusive. Skipping firewall application.\n'
    read -r -p 'Press Enter to keep this report on screen. '
    exit 1
fi
printf '\n\nThe next step temporarily applies the connected-state table. A 5-minute systemd rollback is armed first.\n'
printf 'During the test, ordinary traffic uses the tunnel. A direct underlay-bound request should time out.\n'
printf 'This affects the whole VM while active. It does not change your host firewall.\n'
read -r -p 'Press Enter to arm rollback and apply the temporary test table, or Ctrl+C to cancel. '

if ! "$PYTHON" -m sentry.manual_firewall_policy \
    --underlay "$underlay" \
    --tunnel "$TUNNEL_INTERFACE" \
    --relay "$RELAY_IP" \
    --port "$RELAY_PORT" >"$RULES_FILE"; then
    printf 'Could not render firewall rules. Nothing was applied.\n'
    exit 1
fi
if ! sudo systemd-run --unit="$ROLLBACK_UNIT" --on-active=5m \
    /usr/sbin/nft delete table inet softether_sentry; then
    printf 'Could not arm the automatic rollback. Nothing was applied.\n'
    exit 1
fi
ROLLBACK_ARMED=1

if ! sudo nft --file "$RULES_FILE"; then
    printf 'nft could not apply the checked table. The rollback remains armed in case the table was partially loaded.\n'
    exit 1
fi

printf '\nPublic egress while the temporary firewall table is active:\n'
if curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nVPN egress succeeded while the test table was active.\n'
    tunnel_egress_ok=1
else
    printf '\nVPN egress failed while the test table was active. Keep the rollback armed.\n'
fi
printf '\nUnderlay-bound egress while the temporary firewall table is active (expected to fail):\n'
if curl -4 --interface "$underlay" --connect-timeout 3 --max-time 5 https://api.ipify.org; then
    printf '\nWARNING: underlay-bound request succeeded while lockdown was active.\n'
else
    printf '\nUnderlay-bound request was blocked or timed out as expected.\n'
    underlay_blocked=1
fi

printf '\n=== Stage 4: disconnect while the temporary firewall remains active ===\n'
printf 'Disconnect the VPN in the GUI now. Keep the GUI open and wait for Idle.\n'
printf 'The firewall table stays loaded, so ordinary underlay traffic should remain blocked.\n'
read -r -p 'Press Enter after the GUI reports Idle. '

printf '\nTunnel IPv4 address after disconnect:\n'
tunnel_ipv4="$(ip -o -4 address show dev "$TUNNEL_INTERFACE" 2>&1 || true)"
if [[ -n "$tunnel_ipv4" ]]; then
    printf '%s\n' "$tunnel_ipv4"
else
    printf 'No IPv4 address remains on %s.\n' "$TUNNEL_INTERFACE"
fi
printf '\nPublic route after disconnect:\n'
disconnect_route="$(ip -4 route get 1.1.1.1 2>&1)"
printf '%s\n' "$disconnect_route"
printf '\nSentry-owned IPv4 routes after disconnect:\n'
owned_routes="$(ip -4 route show proto 200 2>&1)"
if [[ -n "$owned_routes" ]]; then
    printf '%s\n' "$owned_routes"
else
    printf 'No protocol-200 routes remain.\n'
fi
printf '\nVPN-link DNS after disconnect:\n'
disconnect_dns="$(resolvectl status "$TUNNEL_INTERFACE" 2>&1 || true)"
printf '%s\n' "$disconnect_dns"

if [[ -z "$tunnel_ipv4" ]] \
    && [[ "$disconnect_route" == *"dev $underlay"* ]] \
    && [[ -z "$owned_routes" ]] \
    && [[ "$disconnect_dns" == *"Current Scopes: none"* ]]; then
    disconnect_cleanup_ok=1
    printf '\nAddress, route, and VPN-link DNS cleanup checks passed.\n'
else
    printf '\nDisconnect cleanup needs review.\n'
fi

printf '\nPublic egress while disconnected and the temporary firewall remains active (expected to fail):\n'
if curl -4 --connect-timeout 3 --max-time 5 https://api.ipify.org; then
    printf '\nWARNING: ordinary public egress succeeded after disconnect while the firewall table was active.\n'
else
    printf '\nDisconnected public egress remained blocked while the table was active.\n'
    disconnect_blocked=1
fi

printf '\nRemoving the temporary test table and confirming route restoration.\n'
if sudo nft list table inet softether_sentry >/dev/null 2>&1; then
    sudo nft delete table inet softether_sentry || true
fi
if ! sudo nft list table inet softether_sentry >/dev/null 2>&1; then
    sudo systemctl stop "$ROLLBACK_UNIT.timer" >/dev/null 2>&1 || true
    sudo systemctl stop "$ROLLBACK_UNIT.service" >/dev/null 2>&1 || true
    sudo systemctl reset-failed "$ROLLBACK_UNIT.timer" "$ROLLBACK_UNIT.service" >/dev/null 2>&1 || true
    ROLLBACK_ARMED=0
    cleanup_ok=1
    ip -4 route get 1.1.1.1 || true
    printf 'Test table is gone; the rollback timer was stopped or already expired.\n'
    printf '\nPublic egress after removing the temporary table:\n'
    if curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
        post_cleanup_egress_ok=1
        printf '\nOrdinary VM egress resumed after table removal.\n'
    else
        printf '\nEgress did not resume after table removal. Check routes and DNS.\n'
    fi
else
    printf 'Could not confirm table removal. The rollback remains armed.\n'
fi

printf '\n=== End of report ===\n'
if [[ "$tunnel_egress_ok" -eq 1 && "$underlay_blocked" -eq 1 \
    && "$disconnect_blocked" -eq 1 && "$disconnect_cleanup_ok" -eq 1 \
    && "$cleanup_ok" -eq 1 && "$post_cleanup_egress_ok" -eq 1 ]]; then
    printf 'Firewall lifecycle result: PASS for this VM run.\n'
else
    printf 'Firewall lifecycle result: CHECK REQUIRED (tunnel_egress=%s, underlay_blocked=%s, disconnect_cleanup=%s, disconnected_blocked=%s, table_removed=%s, post_cleanup_egress=%s).\n' \
        "$tunnel_egress_ok" "$underlay_blocked" "$disconnect_cleanup_ok" \
        "$disconnect_blocked" "$cleanup_ok" "$post_cleanup_egress_ok"
fi
printf 'The same output is saved at %s\n' "$REPORT_FILE"
printf 'Please include the GUI disconnect and reconnect lines, especially DHCP cleanup status.\n'
read -r -p 'Press Enter to leave the report visible. '
[[ "$tunnel_egress_ok" -eq 1 && "$underlay_blocked" -eq 1 \
    && "$disconnect_blocked" -eq 1 && "$disconnect_cleanup_ok" -eq 1 \
    && "$cleanup_ok" -eq 1 && "$post_cleanup_egress_ok" -eq 1 ]]
