#!/usr/bin/env bash
# Tests the active Sentry firewall while the SoftEther VPN moves from the
# primary to the backup underlay and back. Run only in the disposable VM.
# A five-minute timer restores the primary NetworkManager connection and
# removes only the Sentry firewall table as a dead-man rollback.

set +e

primary_conn=${1:-Wired connection 2}
primary_if=${2:-enp0s8}
backup_if=${3:-enp0s9}
backup_gw=${4:-10.0.4.1}
vpn_profile=${5:-SoftEtherGUI}
vpncmd=/usr/local/vpnclient/vpncmd
unit="softether-fw-backup-underlay-$(date +%s)-$$"
link_unit="${unit}-link"
firewall_unit="${unit}-firewall"
primary_was_down=0
link_timer_armed=0
firewall_timer_armed=0
test_no=0
failures=0

report() {
    test_no=$((test_no + 1))
    printf 'T%02d %s %s\n' "$test_no" "$1" "$2"
    if [ "$1" = FAIL ]; then
        failures=$((failures + 1))
    fi
}

vpn_status() {
    timeout 6s "$vpncmd" localhost /CLIENT /CMD AccountStatusGet "$vpn_profile" 2>&1
}

restore_primary() {
    if [ "$primary_was_down" -eq 1 ]; then
        if timeout 45s nmcli connection up "$primary_conn" >/dev/null 2>&1; then
            primary_was_down=0
            printf 'Primary connection restored by cleanup.\n'
        else
            printf 'WARN: primary restoration failed. The rollback timer remains armed.\n' >&2
        fi
    fi
    if [ "$primary_was_down" -eq 1 ]; then
        printf 'WARN: primary rollback timer remains armed as a safety measure.\n' >&2
    elif [ "$link_timer_armed" -eq 1 ]; then
        systemctl stop "$link_unit.timer" >/dev/null 2>&1
        link_timer_armed=0
    fi
    if [ "$primary_was_down" -eq 0 ] && [ "$failures" -eq 0 ] && [ "$firewall_timer_armed" -eq 1 ]; then
        systemctl stop "$firewall_unit.timer" >/dev/null 2>&1
        firewall_timer_armed=0
    fi
}

trap restore_primary EXIT
trap 'failures=$((failures + 1)); restore_primary; exit 130' INT TERM

if [ "$(id -u)" -ne 0 ]; then
    printf 'Run this script with sudo in the disposable client VM.\n' >&2
    exit 2
fi

printf 'Sentry firewall backup-underlay test at %s\n' "$(date '+%F %T %Z')"
printf 'Primary %s (%s), backup %s, VPN profile %s\n' "$primary_conn" "$primary_if" "$backup_if" "$vpn_profile"
printf 'This test temporarily takes the primary connection down. Keep the GUI open.\n'

if systemctl is-active --quiet softether-sentry.service; then
    report PASS 'Sentry service is active'
else
    report FAIL 'Sentry service is not active; no network changes made'
    exit 1
fi

if nft list table inet softether_sentry >/dev/null 2>&1; then
    report PASS 'Sentry firewall table is present; confirm GUI says Active'
else
    report FAIL 'Sentry firewall table is absent; enable it in the GUI first'
    exit 1
fi

connected=$(vpn_status)
if printf '%s' "$connected" | grep -q 'Connection Completed (Session Established)'; then
    report PASS 'SoftEther VPN profile is connected'
else
    report FAIL 'VPN profile is not connected; connect before testing'
    exit 1
fi

relay_ip=$(printf '%s\n' "$connected" | awk -F'|' '/Server Name/ {gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit}')
backup_gateway_route=$(ip -4 route get "$backup_gw" 2>/dev/null)
if [ -n "$relay_ip" ] && ip link show dev "$backup_if" >/dev/null 2>&1 && [ "$(cat "/sys/class/net/$backup_if/operstate" 2>/dev/null)" = up ] && ip -o -4 address show dev "$backup_if" | grep -Eq 'inet 10\.0\.4\.[0-9]+/24([[:space:]]|$)' && printf '%s' "$backup_gateway_route" | grep -q "dev $backup_if"; then
    report PASS "$backup_if has a 10.0.4.0/24 address and a route to $backup_gw"
else
    report FAIL 'backup underlay is not ready or relay address is unavailable'
    exit 1
fi

relay_before=$(ip -4 route get "$relay_ip" 2>/dev/null)
public_before=$(ip -4 route get 1.1.1.1 2>/dev/null)
if printf '%s' "$relay_before" | grep -q "dev $primary_if" && printf '%s' "$public_before" | grep -q 'dev vpn_vpngate'; then
    report PASS 'baseline relay route uses primary and public route uses vpn_vpngate'
else
    report FAIL "unexpected baseline routes (relay=${relay_before:-none}; public=${public_before:-none})"
    exit 1
fi

if curl -4 --connect-timeout 3 --max-time 12 -sS -o /dev/null https://api.ipify.org; then
    report PASS 'baseline public HTTPS succeeds through the VPN'
else
    report FAIL 'baseline VPN public HTTPS failed; no network changes made'
    exit 1
fi

if systemd-run --quiet --unit="$link_unit" --on-active=5m /usr/bin/nmcli connection up "$primary_conn"; then
    link_timer_armed=1
else
    report FAIL 'could not arm primary-link rollback timer'
    exit 1
fi
if systemd-run --quiet --unit="$firewall_unit" --on-active=5m /usr/sbin/nft delete table inet softether_sentry; then
    firewall_timer_armed=1
    report PASS 'five-minute rollback armed for primary link and firewall table'
else
    report FAIL 'could not arm firewall rollback timer; no network changes made'
    exit 1
fi

if nmcli connection down "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=1
    report PASS 'primary connection is down'
else
    report FAIL 'could not take the primary connection down'
    exit 1
fi

printf 'Waiting 15 seconds for the VPN and routes to settle on the backup link.\n'
sleep 15
connected_after=$(vpn_status)
relay_after=$(ip -4 route get "$relay_ip" 2>/dev/null)
public_after=$(ip -4 route get 1.1.1.1 2>/dev/null)
if printf '%s' "$relay_after" | grep -q "dev $backup_if"; then
    report PASS "relay route moved to backup $backup_if"
else
    report FAIL "relay route did not move to backup (${relay_after:-no route})"
fi

if nft list table inet softether_sentry >/dev/null 2>&1; then
    report PASS 'Sentry firewall table remains present during failover'
else
    report FAIL 'Sentry firewall table disappeared during failover'
fi

if printf '%s' "$connected_after" | grep -q 'Connection Completed (Session Established)' && printf '%s' "$public_after" | grep -q 'dev vpn_vpngate' && curl -4 --connect-timeout 3 --max-time 12 -sS -o /dev/null https://api.ipify.org; then
    report PASS 'VPN session and tunneled public HTTPS remain active over backup'
else
    report FAIL "VPN/tunnel egress failed over backup (public route=${public_after:-no route})"
fi

if ! curl -4 --interface "$backup_if" -k --connect-timeout 3 --max-time 5 -sS -o /dev/null https://1.1.1.1; then
    report PASS 'direct HTTPS bound to backup remains blocked by the firewall'
else
    report FAIL 'direct HTTPS bound to backup succeeded while firewall was active'
fi

if timeout 45s nmcli connection up "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=0
    sleep 3
    # Discard route lookup state retained from the backup period before
    # checking the DHCP-installed default routes and relay path.
    ip -4 route flush cache >/dev/null 2>&1
    connected_restored=$(vpn_status)
    relay_restored=$(ip -4 route get "$relay_ip" 2>/dev/null)
    public_restored=$(ip -4 route get 1.1.1.1 2>/dev/null)
    if printf '%s' "$relay_restored" | grep -q "dev $primary_if"; then
        report PASS "relay route returned to primary $primary_if"
    else
        report FAIL "relay route did not return to primary (${relay_restored:-no route})"
    fi
    if nft list table inet softether_sentry >/dev/null 2>&1 && printf '%s' "$connected_restored" | grep -q 'Connection Completed (Session Established)' && printf '%s' "$public_restored" | grep -q 'dev vpn_vpngate'; then
        report PASS 'firewall, VPN session, and tunnel route remain after primary restoration'
    else
        report FAIL "VPN/firewall state did not remain after restoration (public route=${public_restored:-no route})"
    fi
else
    report FAIL 'primary connection failed to restore; rollback timer remains armed'
fi

printf '\nResults: %s checks, %s failures.\n' "$test_no" "$failures"
if [ "$primary_was_down" -eq 0 ] && [ "$link_timer_armed" -eq 1 ]; then
    systemctl stop "$link_unit.timer" >/dev/null 2>&1
    link_timer_armed=0
fi
if [ "$primary_was_down" -eq 0 ] && [ "$failures" -eq 0 ] && [ "$firewall_timer_armed" -eq 1 ]; then
    systemctl stop "$firewall_unit.timer" >/dev/null 2>&1
    firewall_timer_armed=0
    printf 'Primary is restored; rollback timer stopped.\n'
elif [ "$firewall_timer_armed" -eq 1 ]; then
    printf 'Firewall rollback timer remains armed; Release or reconnect before it expires.\n' >&2
fi

exit "$failures"
