#!/usr/bin/env bash
# Tests a fresh GUI-managed VPN connection over the backup NAT adapter.
# The test requires the Sentry firewall to be absent and the profile
# disconnected. A five-minute timer and EXIT trap restore the primary link.

set +e

primary_conn=${1:-Wired connection 2}
primary_if=${2:-enp0s8}
backup_if=${3:-enp0s9}
backup_gw=${4:-10.0.4.1}
vpn_profile=${5:-SoftEtherGUI}
vpncmd=/usr/local/vpnclient/vpncmd
unit="softether-vpn-backup-underlay-$$"
test_no=0
primary_was_down=0
timer_armed=0

report() {
    test_no=$((test_no + 1))
    printf 'T%02d %s %s\n' "$test_no" "$1" "$2"
}

skip_remaining() {
    while [ "$test_no" -lt 10 ]; do
        report SKIP "$1"
    done
}

vpn_status() {
    timeout 6s "$vpncmd" localhost /CLIENT /CMD AccountStatusGet "$vpn_profile" 2>&1
}

restore_primary() {
    if [ "$primary_was_down" -eq 1 ]; then
        if timeout 45s nmcli connection up "$primary_conn" >/dev/null 2>&1; then
            primary_was_down=0
        else
            printf 'WARN primary restore attempt failed; rollback timer remains armed\n' >&2
        fi
    fi
    if [ "$timer_armed" -eq 1 ] && [ "$primary_was_down" -eq 0 ]; then
        systemctl stop "$unit.timer" >/dev/null 2>&1
        timer_armed=0
    elif [ "$timer_armed" -eq 1 ]; then
        printf 'WARN primary rollback timer remains armed\n' >&2
    fi
}

trap restore_primary EXIT
trap 'restore_primary; exit 130' INT TERM

printf 'VPN-on-backup-underlay test at %s\n' "$(date '+%F %T %Z')"
printf 'Primary %s (%s), backup %s, profile %s\n' "$primary_conn" "$primary_if" "$backup_if" "$vpn_profile"

if nft list table inet softether_sentry >/dev/null 2>&1; then
    report FAIL 'Sentry firewall table is active; test refused before changing links'
    skip_remaining 'unsafe preflight state'
    exit 1
else
    report PASS 'Sentry firewall table is absent'
fi

initial_status=$(vpn_status)
if printf '%s' "$initial_status" | grep -q 'Connection Completed (Session Established)'; then
    report FAIL 'VPN profile is already connected; test refused before changing links'
    skip_remaining 'VPN profile must be disconnected at start'
    exit 1
elif printf '%s' "$initial_status" | grep -qiE 'Error code: 37|specified VPN Connection Setting is not connected|does not exist' || ! pgrep -x vpnclient >/dev/null 2>&1; then
    report PASS 'VPN profile is disconnected'
else
    report FAIL 'VPN state could not be confirmed; test refused before changing links'
    skip_remaining 'VPN state is unknown'
    exit 1
fi

if systemctl is-active --quiet softether-sentry.service; then
    report PASS 'Sentry service is active'
else
    report FAIL 'Sentry service is not active'
    skip_remaining 'Sentry is unavailable'
    exit 1
fi

if ip link show dev "$backup_if" >/dev/null 2>&1 && [ "$(cat "/sys/class/net/$backup_if/operstate" 2>/dev/null)" = up ] && ip -o -4 address show dev "$backup_if" | grep -Eq 'inet 10\.0\.4\.[0-9]+/24([[:space:]]|$)'; then
    report PASS "$backup_if has carrier and a 10.0.4.0/24 address"
else
    report FAIL "$backup_if is not ready"
    skip_remaining 'backup interface not ready'
    exit 1
fi

route_before=$(ip -4 route get 1.1.1.1 2>/dev/null)
if ip -4 route show default | grep -q "dev $primary_if " && ip -4 route show default | grep -q "dev $backup_if " && printf '%s' "$route_before" | grep -q "dev $primary_if"; then
    report PASS 'primary is preferred and backup default route is present'
else
    report FAIL "primary route preflight failed (${route_before:-no route})"
    skip_remaining 'route preflight failed'
    exit 1
fi

if ping -I "$backup_if" -c 1 -W 2 "$backup_gw" >/dev/null 2>&1 && curl -4 --interface "$backup_if" --connect-timeout 3 --max-time 6 -k -sS -o /dev/null https://1.1.1.1; then
    report PASS 'backup gateway and direct numeric-IP HTTPS are reachable'
else
    report FAIL 'backup underlay preflight failed'
    skip_remaining 'backup underlay unavailable'
    exit 1
fi

if systemd-run --quiet --unit="$unit" --on-active=5m /usr/bin/nmcli connection up "$primary_conn"; then
    timer_armed=1
else
    report FAIL 'could not arm primary-link rollback timer'
    skip_remaining 'rollback timer unavailable'
    exit 1
fi

if nmcli connection down "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=1
    report PASS 'primary link is down; five-minute rollback timer is armed'
else
    report FAIL 'could not take the primary link down'
    skip_remaining 'primary link unchanged'
    exit 1
fi

printf '\nConnect the VPN Gate profile in the GUI now. Wait for Connected and for Sentry to report the VPN route/DNS active.\n'
if ! read -r -t 240 -p 'Press Enter after the VPN is connected, or wait for rollback: '; then
    report FAIL 'timed out waiting for the GUI connection'
    skip_remaining 'GUI connection was not confirmed'
    exit 1
fi

connected_status=$(vpn_status)
if printf '%s' "$connected_status" | grep -q 'Connection Completed (Session Established)'; then
    report PASS 'VPN Gate profile established a session'
else
    report FAIL 'VPN Gate profile did not establish a session'
    skip_remaining 'VPN session unavailable'
    exit 1
fi

relay_ip=$(printf '%s\n' "$connected_status" | awk -F'|' '/Server Name/ {gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit}')
relay_route=$(ip -4 route get "$relay_ip" 2>/dev/null)
public_route=$(ip -4 route get 1.1.1.1 2>/dev/null)
if [ -n "$relay_ip" ] && printf '%s' "$relay_route" | grep -q "dev $backup_if" && printf '%s' "$public_route" | grep -q 'dev vpn_vpngate' && curl -4 --connect-timeout 3 --max-time 12 -sS -o /dev/null https://api.ipify.org; then
    report PASS "relay route uses $backup_if and public route/HTTPS use vpn_vpngate"
else
    report FAIL "VPN path check failed (relay=${relay_route:-unknown}; public=${public_route:-unknown})"
fi

if timeout 45s nmcli connection up "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=0
    sleep 2
    connected_after=$(vpn_status)
    public_after=$(ip -4 route get 8.8.8.8 2>/dev/null)
    if printf '%s' "$connected_after" | grep -q 'Connection Completed (Session Established)' && printf '%s' "$public_after" | grep -q 'dev vpn_vpngate'; then
        report PASS 'primary restored and VPN session/public route remain active'
    else
        report FAIL "primary restored but VPN/session route changed (${public_after:-no public route})"
    fi
else
    report FAIL 'primary connection did not restore; rollback timer remains armed'
fi
