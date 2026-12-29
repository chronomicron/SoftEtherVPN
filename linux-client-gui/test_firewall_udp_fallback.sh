#!/usr/bin/env bash
set -euo pipefail

UNDERLAY="${1:-}"
RELAY_IP="${2:-}"
TUNNEL_INTERFACE="vpn_vpngate"
TABLE_NAME="softether_udp_probe"
ROLLBACK_UNIT="softether-udp-probe-$(date +%s)-${RANDOM}"
RULES_FILE=""
ROLLBACK_ARMED=0
TABLE_APPLIED=0

if [[ -z "$UNDERLAY" || -z "$RELAY_IP" ]]; then
    printf 'Usage: %s <underlay-interface> <connected-relay-ip>\n' "$0" >&2
    printf 'Example: %s enp0s8 219.100.37.118\n' "$0" >&2
    exit 2
fi
if [[ ! "$UNDERLAY" =~ ^[A-Za-z0-9_.:-]{1,15}$ ]]; then
    printf 'Invalid underlay interface name.\n' >&2
    exit 2
fi
if ! python3 -c 'import ipaddress,sys; ipaddress.IPv4Address(sys.argv[1])' "$RELAY_IP" 2>/dev/null; then
    printf 'Relay address must be a valid IPv4 address.\n' >&2
    exit 2
fi
cleanup() {
    if [[ "$TABLE_APPLIED" -eq 1 ]] && sudo nft list table inet "$TABLE_NAME" >/dev/null 2>&1; then
        sudo nft delete table inet "$TABLE_NAME" || true
    fi
    if [[ "$ROLLBACK_ARMED" -eq 1 ]]; then
        sudo systemctl stop "$ROLLBACK_UNIT.timer" "$ROLLBACK_UNIT.service" >/dev/null 2>&1 || true
        sudo systemctl reset-failed "$ROLLBACK_UNIT.timer" "$ROLLBACK_UNIT.service" >/dev/null 2>&1 || true
    fi
    if [[ -n "$RULES_FILE" ]]; then
        rm -f "$RULES_FILE"
    fi
}
trap cleanup EXIT INT TERM

printf 'Temporary UDP-acceleration block test for the client VM.\n'
printf 'The existing Sentry table remains in place. Only UDP to %s on %s is blocked.\n' "$RELAY_IP" "$UNDERLAY"
printf 'A five-minute timer removes only table inet %s.\n\n' "$TABLE_NAME"

if sudo nft list table inet "$TABLE_NAME" >/dev/null 2>&1; then
    printf 'Test table inet %s already exists. Inspect it before continuing.\n' "$TABLE_NAME" >&2
    exit 1
fi
if ! sudo nft list table inet softether_sentry >/dev/null 2>&1; then
    printf 'Sentry firewall table is not active. Enable it in the GUI before this test.\n' >&2
    exit 1
fi

VPN_STATUS="$(sudo /usr/local/vpnclient/vpncmd localhost /CLIENT /CMD AccountStatusGet SoftEtherGUI 2>&1 || true)"
if [[ "$VPN_STATUS" != *"Connection Completed (Session Established)"* ]]; then
    printf 'SoftEtherGUI account is not connected. Nothing changed.\n%s\n' "$VPN_STATUS" >&2
    exit 1
fi

PUBLIC_ROUTE="$(ip -4 route get 1.1.1.1 2>&1)"
RELAY_ROUTE="$(ip -4 route get "$RELAY_IP" 2>&1)"
printf 'Public route: %s\n' "$PUBLIC_ROUTE"
printf 'Relay route:  %s\n' "$RELAY_ROUTE"
if [[ "$PUBLIC_ROUTE" != *"dev $TUNNEL_INTERFACE"* ]]; then
    printf 'Public IPv4 route is not using %s. Nothing changed.\n' "$TUNNEL_INTERFACE" >&2
    exit 1
fi
if [[ "$RELAY_ROUTE" != *"dev $UNDERLAY"* ]]; then
    printf 'Relay route is not using %s. Nothing changed.\n' "$UNDERLAY" >&2
    exit 1
fi

printf '\nChecking baseline VPN egress.\n'
if ! curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nBaseline VPN egress failed. Nothing changed.\n' >&2
    exit 1
fi
printf '\n\n'

RULES_FILE="$(mktemp /tmp/softether-udp-probe.XXXXXX.nft)"
cat >"$RULES_FILE" <<EOF
table inet $TABLE_NAME {
    chain input {
        type filter hook input priority -9; policy accept;
        iifname "$UNDERLAY" ip saddr $RELAY_IP meta l4proto udp counter drop comment "temporary UDP fallback probe"
    }
    chain output {
        type filter hook output priority -9; policy accept;
        oifname "$UNDERLAY" ip daddr $RELAY_IP meta l4proto udp counter drop comment "temporary UDP fallback probe"
    }
}
EOF

printf 'Checking the temporary rules.\n'
sudo nft --check --file "$RULES_FILE"
printf 'Arm rollback, then apply the temporary UDP block.\n'
read -r -p 'Press Enter to continue, or Ctrl+C to cancel. '
sudo systemd-run --unit="$ROLLBACK_UNIT" --on-active=5m \
    /usr/sbin/nft delete table inet "$TABLE_NAME"
ROLLBACK_ARMED=1
TABLE_APPLIED=1
sudo nft --file "$RULES_FILE"

printf '\nUDP to the relay is now blocked in both directions.\n'
printf 'Keep the VPN and Sentry firewall active. Generate normal traffic for about two minutes,\n'
printf 'such as playing the same radio stream. Then return here and press Enter.\n'
read -r -p 'Press Enter after the traffic period. '

printf '\nTemporary UDP-block counters:\n'
sudo nft -a list table inet "$TABLE_NAME" || true
printf '\nSentry VPN and firewall status:\n'
sudo /usr/local/vpnclient/vpncmd localhost /CLIENT /CMD AccountStatusGet SoftEtherGUI \
    | grep -E 'Session Status|Server Name|Port Number|Number of TCP Connections' || true
sudo nft list table inet softether_sentry | sed -n '1,8p'

printf '\nVPN egress during the UDP block:\n'
if curl -4 --connect-timeout 5 --max-time 12 https://api.ipify.org; then
    printf '\nVPN egress succeeded while UDP to the relay was blocked.\n'
else
    printf '\nVPN egress failed while UDP to the relay was blocked.\n'
fi
printf '\nDirect underlay egress during the UDP block (expected to fail):\n'
if curl -4 --interface "$UNDERLAY" --connect-timeout 3 --max-time 5 -k -I https://1.1.1.1; then
    printf '\nWARNING: direct underlay request succeeded.\n'
else
    printf '\nDirect underlay request remained blocked.\n'
fi

printf '\nRemoving only the temporary UDP test table.\n'
cleanup
TABLE_APPLIED=0
ROLLBACK_ARMED=0
printf 'The Sentry firewall table was left untouched.\n'
