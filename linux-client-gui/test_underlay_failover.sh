#!/usr/bin/env bash
# Controlled route failover test for the SoftEther client VM.
# It requires the managed VPN to be disconnected and the Sentry firewall table
# to be absent. A systemd timer and EXIT trap restore the primary connection.

set +e

primary_conn=${1:-Wired connection 2}
primary_if=${2:-enp0s8}
backup_if=${3:-enp0s9}
backup_gw=${4:-10.0.4.1}
backup_prefix=${5:-10.0.4.}
vpncmd=/usr/local/vpnclient/vpncmd
unit="softether-underlay-failover-$$"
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

printf 'Underlay failover test at %s\n' "$(date '+%F %T %Z')"
printf 'Primary %s (%s), backup %s (%s0/24)\n' "$primary_conn" "$primary_if" "$backup_if" "$backup_prefix"

if nft list table inet softether_sentry >/dev/null 2>&1; then
    firewall_state=active
    report FAIL 'Sentry firewall table is active; test refused before changing links'
    skip_remaining 'unsafe preflight state'
    exit 1
else
    firewall_state=inactive
    report PASS 'Sentry firewall table is absent'
fi

vpn_output=$(timeout 6s "$vpncmd" localhost /CLIENT /CMD AccountStatusGet SoftEtherGUI 2>&1)
if printf '%s' "$vpn_output" | grep -q 'Connection Completed (Session Established)'; then
    vpn_state=connected
elif printf '%s' "$vpn_output" | grep -qiE 'Error code: 37|specified VPN Connection Setting is not connected|does not exist'; then
    vpn_state=disconnected
elif ! pgrep -x vpnclient >/dev/null 2>&1; then
    vpn_state=disconnected
else
    vpn_state=unknown
fi

if [ "$vpn_state" = disconnected ]; then
    report PASS 'SoftEther VPN Gate profile is disconnected'
else
    report FAIL "VPN state is $vpn_state; test refused before changing links"
    skip_remaining 'VPN state is not confirmed disconnected'
    exit 1
fi

if ip link show dev "$backup_if" >/dev/null 2>&1; then
    report PASS "$backup_if exists"
else
    report FAIL "$backup_if is missing"
    skip_remaining 'backup interface missing'
    exit 1
fi

if [ "$(cat "/sys/class/net/$backup_if/operstate" 2>/dev/null)" = up ] && ip -o -4 address show dev "$backup_if" | grep -Eq "inet ${backup_prefix}[0-9]+/24([[:space:]]|$)"; then
    report PASS "$backup_if is up with a ${backup_prefix}0/24 address"
else
    report FAIL "$backup_if is not ready with a ${backup_prefix}0/24 address"
    skip_remaining 'backup interface not ready'
    exit 1
fi

route_before=$(ip -4 route get 1.1.1.1 2>/dev/null)
if ip -4 route show default | grep -q "dev $primary_if " && ip -4 route show default | grep -q "dev $backup_if " && printf '%s' "$route_before" | grep -q "dev $primary_if"; then
    report PASS 'both default routes exist and the primary route is preferred'
else
    report FAIL "both routes must exist and $primary_if must be preferred (${route_before:-no route})"
    skip_remaining 'route preflight failed'
    exit 1
fi

if ping -I "$backup_if" -c 1 -W 2 "$backup_gw" >/dev/null 2>&1; then
    report PASS "$backup_if reaches gateway $backup_gw"
else
    report FAIL "$backup_if cannot reach gateway $backup_gw"
    skip_remaining 'backup gateway not reachable'
    exit 1
fi

if curl -4 --interface "$backup_if" --connect-timeout 3 --max-time 6 -k -sS -o /dev/null https://1.1.1.1; then
    report PASS "$backup_if has numeric-IP HTTPS connectivity before failover"
else
    report FAIL "$backup_if cannot complete numeric-IP HTTPS before failover"
    skip_remaining 'backup egress preflight failed'
    exit 1
fi

if systemd-run --quiet --unit="$unit" --on-active=2m /usr/bin/nmcli connection up "$primary_conn"; then
    timer_armed=1
else
    report FAIL 'could not arm primary-link rollback timer'
    skip_remaining 'rollback timer unavailable'
    exit 1
fi

if nmcli connection down "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=1
    report PASS "primary connection $primary_conn is down; rollback timer armed"
else
    report FAIL "could not take primary connection $primary_conn down"
    skip_remaining 'primary link unchanged'
    exit 1
fi

sleep 3
route=$(ip -4 route get 1.1.1.1 2>/dev/null)
if printf '%s' "$route" | grep -q "dev $backup_if" && printf '%s' "$route" | grep -q "src ${backup_prefix}[0-9][0-9]*" && curl -4 --interface "$backup_if" --connect-timeout 3 --max-time 6 -k -sS -o /dev/null https://1.1.1.1; then
    report PASS 'default route moved to backup and numeric-IP HTTPS still works'
else
    report FAIL "backup failover check failed (${route:-no route})"
fi

if timeout 45s nmcli connection up "$primary_conn" >/dev/null 2>&1; then
    primary_was_down=0
    sleep 2
    primary_state=$(nmcli -g GENERAL.STATE device show "$primary_if" 2>/dev/null)
    route_after=$(ip -4 route get 8.8.8.8 2>/dev/null)
    if printf '%s' "$primary_state" | grep -q '^100 ' && printf '%s' "$route_after" | grep -q "dev $primary_if"; then
        report PASS 'primary connection restored and preferred route returned'
    else
        defaults_after=$(ip -4 route show default | tr '\n' ';')
        report FAIL "primary connection came up but fresh route did not prefer it (${route_after:-no route}; defaults=${defaults_after:-none})"
    fi
else
    report FAIL 'primary connection did not restore; rollback timer remains armed'
fi

if [ "$timer_armed" -eq 1 ] && [ "$primary_was_down" -eq 0 ]; then
    systemctl stop "$unit.timer" >/dev/null 2>&1
    timer_armed=0
fi
