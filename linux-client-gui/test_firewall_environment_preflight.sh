#!/usr/bin/env bash
set -u

# Read-only inventory for deciding which remaining live firewall checks can
# actually run in this VM. This script never changes links, firewall state,
# routes, DNS, or VPN state.

if [[ ${EUID} -ne 0 ]]; then
    printf 'Run with sudo from the client VM.\n' >&2
    exit 2
fi

underlay=${1:-enp0s8}
if ! ip link show dev "$underlay" >/dev/null 2>&1; then
    printf 'FAIL underlay interface %s does not exist. Pass the correct interface name.\n' "$underlay" >&2
    exit 2
fi

printf 'Firewall environment preflight (read-only)\n'
printf 'Underlay: %s\n\n' "$underlay"

printf '=== Sentry and VPN ===\n'
printf 'Sentry service: '
systemctl is-active softether-sentry.service 2>/dev/null || true
printf 'VPN account: '
if [[ -x /usr/local/vpnclient/vpncmd ]]; then
    /usr/local/vpnclient/vpncmd localhost /CLIENT /CMD AccountStatusGet SoftEtherGUI 2>&1 \
        | grep -E 'Session Status|Error occurred' | tail -n 2 || true
else
    printf 'vpncmd not found\n'
fi
printf 'Sentry table: '
if nft list table inet softether_sentry >/dev/null 2>&1; then
    printf 'present\n'
else
    printf 'absent\n'
fi

printf '\n=== Firewall managers and existing tables ===\n'
for service in ufw.service firewalld.service docker.service; do
    printf '%-18s active=' "$service"
    systemctl is-active "$service" 2>/dev/null || true
    printf '%-18s enabled=' ''
    systemctl is-enabled "$service" 2>/dev/null || true
done
printf 'nftables tables:\n'
nft list tables 2>&1 || true
if command -v iptables-save >/dev/null 2>&1; then
    printf 'iptables rules summary:\n'
    iptables-save 2>/dev/null | grep -E '^(\*|:INPUT|:OUTPUT|:FORWARD|-A )' | head -n 20 || true
fi

printf '\n=== IPv6 underlay baseline ===\n'
printf 'IPv6 addresses on %s:\n' "$underlay"
ip -6 -brief address show dev "$underlay" || true
printf 'IPv6 default route:\n'
ip -6 route show default
printf 'Route to public IPv6 test address:\n'
ip -6 route get 2606:4700:4700::1111 2>&1 || true
printf 'Numeric-IP HTTPS probe (no firewall changes):\n'
if curl -6 --interface "$underlay" --connect-timeout 4 --max-time 8 -k -I \
    'https://[2606:4700:4700::1111]/' 2>&1; then
    printf 'BASELINE_IPV6_EGRESS=available\n'
else
    printf 'BASELINE_IPV6_EGRESS=unavailable\n'
fi

printf '\nInventory complete. No system state was changed.\n'
printf '\033[1;33mNEXT: Send back this complete output. Do not change firewall or VPN state for this inventory.\033[0m\n'
