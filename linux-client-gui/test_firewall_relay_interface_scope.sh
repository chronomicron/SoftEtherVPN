#!/usr/bin/env bash
set -euo pipefail

UNDERLAY="${1:-}"
RELAY_IP="${2:-}"
RELAY_PORT="${3:-443}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
RULES_FILE="$(mktemp /tmp/softether-relay-scope.XXXXXX.nft)"
trap 'rm -f "$RULES_FILE"' EXIT

# Resolve the local sentry package regardless of the caller's working directory.
cd -- "$SCRIPT_DIR"

if [[ -z "$UNDERLAY" || -z "$RELAY_IP" ]] || ! [[ "$RELAY_PORT" =~ ^[0-9]{1,5}$ ]] || (( RELAY_PORT < 1 || RELAY_PORT > 65535 )); then
    printf 'Usage: %s <current-underlay-interface> <connected-relay-ip> [relay-tcp-port]\n' "$0" >&2
    exit 2
fi
if [[ ! -x "$PYTHON" ]]; then
    printf 'Project Python environment not found at %s\n' "$PYTHON" >&2
    exit 2
fi

printf 'Connected firewall relay-interface scope check\n'
printf 'This is read-only. It renders the proposed table and checks nft syntax.\n'
"$PYTHON" -m sentry.manual_firewall_policy \
    --underlay "$UNDERLAY" --tunnel vpn_vpngate \
    --relay "$RELAY_IP" --port "$RELAY_PORT" >"$RULES_FILE"

grep -F "meta skuid 0 ip daddr $RELAY_IP tcp dport $RELAY_PORT accept comment \"VPN relay TCP\"" "$RULES_FILE"
grep -F "meta skuid 0 ip daddr $RELAY_IP meta l4proto udp accept comment \"VPN relay UDP acceleration\"" "$RULES_FILE"
grep -F "ip saddr $RELAY_IP ct state established,related accept comment \"VPN relay replies\"" "$RULES_FILE"
if grep -Eq "(oifname|iifname) \"$UNDERLAY\".*$RELAY_IP" "$RULES_FILE"; then
    printf 'Relay allowances are still tied to %s.\n' "$UNDERLAY" >&2
    exit 1
fi
grep -F "oifname \"$UNDERLAY\" udp sport 68 udp dport 67" "$RULES_FILE"
grep -F "iifname \"$UNDERLAY\" udp sport 67 udp dport 68" "$RULES_FILE"
sudo nft --check --file "$RULES_FILE"

printf '\nThe selected relay TCP/UDP exceptions are interface-independent.\n'
printf 'Only root-owned local sockets can use the relay exceptions.\n'
printf 'DHCP exceptions and the Sentry-owned relay route still use %s.\n' "$UNDERLAY"
printf 'This is not complete underlay migration. Prepare and test a second uplink separately before relying on it.\n'
