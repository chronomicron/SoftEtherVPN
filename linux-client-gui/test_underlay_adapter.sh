#!/usr/bin/env bash
# Read-only checks for the client VM's isolated SoftEtherFailover NAT adapter.
# The final public egress probe runs only when the VPN is disconnected and the
# Sentry firewall table is absent.

set +e

iface=${1:-enp0s9}
gateway=${2:-10.0.4.1}
expected_prefix=${3:-10.0.4.}
vpncmd=/usr/local/vpnclient/vpncmd

pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; }
skip() { printf 'SKIP %s\n' "$1"; }

printf 'Underlay adapter checks for %s at %s\n' "$iface" "$(date '+%F %T %Z')"

if systemctl is-active --quiet softether-sentry.service; then
    pass 'Sentry service is active'
else
    fail 'Sentry service is not active'
fi

if sudo -n nft list table inet softether_sentry >/dev/null 2>&1; then
    firewall_state=active
    pass 'Sentry firewall table is active'
elif sudo -n nft list tables >/dev/null 2>&1; then
    firewall_state=inactive
    pass 'Sentry firewall table is absent'
else
    firewall_state=unknown
    skip 'Sentry firewall state could not be read without prompting for sudo'
fi

if ip link show dev "$iface" >/dev/null 2>&1; then
    pass "$iface exists"
else
    fail "$iface is missing"
fi

if [ "$(cat "/sys/class/net/$iface/operstate" 2>/dev/null)" = up ]; then
    pass "$iface carrier is up"
else
    fail "$iface carrier is not up"
fi

if ip -o -4 address show dev "$iface" | grep -Eq "inet ${expected_prefix}[0-9]+/24([[:space:]]|$)"; then
    pass "$iface has an address in ${expected_prefix}0/24"
else
    fail "$iface has no address in ${expected_prefix}0/24"
fi

if ip -4 route show "${expected_prefix}0/24" dev "$iface" | grep -q .; then
    pass "connected ${expected_prefix}0/24 route uses $iface"
else
    fail "connected ${expected_prefix}0/24 route is missing"
fi

if ip -4 route show default | grep -q 'dev enp0s8 .*metric 101'; then
    pass 'primary default route remains on enp0s8 (metric 101)'
else
    fail 'primary default route on enp0s8 was not found'
fi

if ip -4 route show default | grep -q "dev $iface .*metric 102"; then
    pass "backup default route is on $iface (metric 102)"
else
    fail "backup default route on $iface was not found"
fi

if ping -I "$iface" -c 1 -W 2 "$gateway" >/dev/null 2>&1; then
    pass "$iface reaches gateway $gateway"
else
    fail "$iface cannot reach gateway $gateway"
fi

vpn_state=unknown
if [ -x "$vpncmd" ]; then
    vpn_status=$(timeout 6 sudo -n "$vpncmd" localhost /CLIENT /CMD AccountStatusGet SoftEtherGUI 2>/dev/null)
    if printf '%s' "$vpn_status" | grep -q 'Connection Completed (Session Established)'; then
        vpn_state=connected
    elif printf '%s' "$vpn_status" | grep -q 'specified VPN Connection Setting is not connected'; then
        vpn_state=disconnected
    fi
fi

if [ "$firewall_state" = inactive ] && [ "$vpn_state" = disconnected ]; then
    if curl -4 --interface "$iface" --connect-timeout 3 --max-time 6 -k -sS -o /dev/null https://1.1.1.1; then
        pass "$iface completes a numeric-IP HTTPS request while VPN and Sentry firewall are off"
    else
        fail "$iface numeric-IP HTTPS request failed"
    fi
else
    skip "external egress probe withheld (VPN=$vpn_state, Sentry firewall=$firewall_state)"
fi
