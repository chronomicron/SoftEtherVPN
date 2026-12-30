#!/usr/bin/env bash
set -Eeuo pipefail

# Checks whether a fresh GUI-managed VPN Gate session can be established over
# the backup underlay while Sentry's connected-state firewall stays active.
# Run only in the disposable client VM. Never removes unrelated firewall state.

readonly PRIMARY_CONN="${1:-Wired connection 2}"
readonly PRIMARY_IF="${2:-enp0s8}"
readonly BACKUP_IF="${3:-enp0s9}"
readonly BACKUP_GW="${4:-10.0.4.1}"
readonly PROFILE="${5:-SoftEtherGUI}"
readonly VPNCMD="/usr/local/vpnclient/vpncmd"
readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PYTHON="$SCRIPT_DIR/.venv/bin/python"
readonly UNIT="softether-fw-backup-reconnect-$(date +%s)-$$"
readonly LINK_TIMER="${UNIT}-link.timer"
readonly FIREWALL_TIMER="${UNIT}-firewall.timer"

primary_down=0
link_timer_armed=0
firewall_timer_armed=0

fail() {
    printf 'FAIL %s\n' "$*" >&2
    exit 1
}

vpn_status() {
    timeout 6s "$VPNCMD" localhost /CLIENT /CMD AccountStatusGet "$PROFILE" 2>&1 || true
}

print_diagnostics() {
    printf '\nReconnect failure snapshot at %s\n' "$(date '+%F %T %Z')"
    printf '\nSoftEther profile status:\n'
    vpn_status | grep -E 'Session Status|Server Name|Port Number|Error occurred|Connection to the server failed' || true
    printf '\nSentry-owned routes:\n'
    ip -4 route show proto 200 || true
    printf '\nRelay route lookup:\n'
    ip -4 route get "$relay_ip" 2>&1 || true
    printf '\nPublic route lookup:\n'
    ip -4 route get 1.1.1.1 2>&1 || true
    printf '\nVPN DNS probe:\n'
    resolvectl query api.ipify.org 2>&1 || true
    printf '\nSentry firewall table check:\n'
    nft list table inet softether_sentry 2>&1 || true
    if [[ -x "$PYTHON" ]]; then
        printf '\nSentry status:\n'
        "$PYTHON" - <<'PY' || true
from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

try:
    status = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=8)
except Exception as exc:
    print(f"status request failed: {exc}")
else:
    for key in (
        "vpn_connection", "vpn_detail", "dhcp_status", "dhcp_detail",
        "route_status", "dns_status", "firewall_status", "firewall_detail",
    ):
        print(f"{key}: {status.get(key)}")
PY
    fi
}

cleanup() {
    if (( primary_down )); then
        printf '\nRestoring primary connection %s.\n' "$PRIMARY_CONN"
        if timeout 45s nmcli connection up "$PRIMARY_CONN" >/dev/null 2>&1; then
            primary_down=0
        else
            printf 'WARN: primary restore failed. The link rollback timer remains armed.\n' >&2
        fi
    fi
    if (( ! primary_down && link_timer_armed )); then
        systemctl stop "$LINK_TIMER" >/dev/null 2>&1 || true
        link_timer_armed=0
    fi
    if (( ! firewall_timer_armed )); then
        return
    fi
    if ! nft list table inet softether_sentry >/dev/null 2>&1; then
        systemctl stop "$FIREWALL_TIMER" >/dev/null 2>&1 || true
        firewall_timer_armed=0
    else
        printf 'WARN: Sentry firewall remains active. Release it in the GUI.\n' >&2
        printf 'WARN: Firewall rollback remains armed as %s\n' "$FIREWALL_TIMER" >&2
    fi
}

trap cleanup EXIT
trap 'exit 130' INT TERM

if [[ "$EUID" -ne 0 ]]; then
    printf 'Run this script with sudo in the disposable client VM.\n' >&2
    exit 2
fi
printf 'Preflight only until all checks pass. The test will not change links or arm timers unless the VPN, firewall, route, and HTTPS baseline are healthy.\n'
printf 'If the VPN drops while the firewall is active, do not try another Connect while guarded. Use Disconnect/Clear Guard, then Release the firewall before restoring ordinary connectivity.\n\n'
if ! systemctl is-active --quiet softether-sentry.service; then
    fail 'Sentry service is not active.'
fi
if ! nft list table inet softether_sentry >/dev/null 2>&1; then
    fail 'Sentry firewall table is absent. Enable it in the GUI first.'
fi
if ! ip link show dev "$BACKUP_IF" >/dev/null 2>&1 || \
   ! ip -o -4 address show dev "$BACKUP_IF" | grep -Eq 'inet 10\.0\.4\.[0-9]+/24([[:space:]]|$)' || \
   ! ip -4 route get "$BACKUP_GW" | grep -q "dev $BACKUP_IF"; then
    fail "$BACKUP_IF must be up with its 10.0.4.0/24 address and gateway route."
fi

connected="$(vpn_status)"
if ! grep -q 'Connection Completed (Session Established)' <<<"$connected"; then
    fail "VPN profile $PROFILE is not connected. Connect it before testing."
fi
relay_ip="$(awk -F'|' '/Server Name/ {gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit}' <<<"$connected")"
if [[ -z "$relay_ip" ]] || ! ip -4 route get "$relay_ip" | grep -q "dev $PRIMARY_IF"; then
    fail 'The connected relay does not currently route over the primary interface.'
fi
if ! ip -4 route get 1.1.1.1 | grep -q 'dev vpn_vpngate'; then
    fail 'The public IPv4 route is not using vpn_vpngate.'
fi
if ! curl -4 --connect-timeout 3 --max-time 12 -sS -o /dev/null https://api.ipify.org; then
    print_diagnostics
    fail 'Baseline VPN HTTPS probe failed.'
fi

printf 'Sentry firewall backup-underlay reconnect test\n'
printf 'Relay %s; primary %s (%s); backup %s via %s\n' \
    "$relay_ip" "$PRIMARY_CONN" "$PRIMARY_IF" "$BACKUP_IF" "$BACKUP_GW"
printf 'This tests a new VPN connection over backup after the existing session drops.\n'
printf 'A five-minute timer restores the primary and another removes only the Sentry table.\n'
read -r -p 'Press Enter to arm rollback timers and take the primary down, or Ctrl+C to cancel. '

systemd-run --quiet --unit="${UNIT}-link" --on-active=5m \
    /usr/bin/nmcli connection up "$PRIMARY_CONN" || fail 'Could not arm primary-link rollback.'
link_timer_armed=1
systemd-run --quiet --unit="${UNIT}-firewall" --on-active=5m \
    /usr/sbin/nft delete table inet softether_sentry || fail 'Could not arm firewall rollback.'
firewall_timer_armed=1

if ! nmcli connection down "$PRIMARY_CONN" >/dev/null; then
    fail 'Could not take the primary connection down.'
fi
primary_down=1
sleep 15

if ! ip -4 route get "$relay_ip" | grep -q "dev $BACKUP_IF"; then
    fail "Relay route did not move to $BACKUP_IF."
fi
if ! nft list table inet softether_sentry >/dev/null 2>&1; then
    fail 'Sentry firewall table disappeared during primary loss.'
fi
if curl -4 --interface "$BACKUP_IF" -k --connect-timeout 3 --max-time 5 \
    -sS -o /dev/null https://1.1.1.1; then
    fail 'Direct HTTPS through the backup underlay succeeded while locked.'
fi
printf 'PASS relay route uses %s, firewall remains active, and direct backup HTTPS is blocked.\n' "$BACKUP_IF"

if grep -q 'Connection Completed (Session Established)' <<<"$(vpn_status)"; then
    printf 'INFO Existing VPN session survived the interface change.\n'
else
    printf 'INFO Existing VPN session dropped as expected when its underlay address changed.\n'
fi
printf '\nIn the GUI, use Disconnect/Clear Guard to clean stale route/DNS state while\n'
printf 'leaving the firewall active. Then Connect the same VPN Gate relay again.\n'
printf 'Wait for Connected and active DHCP/routes/DNS, then return here.\n'
if ! read -r -t 210 -p 'Press Enter after reconnect succeeds, or wait for rollback: '; then
    fail 'Reconnect confirmation timed out; rollback remains armed.'
fi

connected_after="$(vpn_status)"
if ! grep -q 'Connection Completed (Session Established)' <<<"$connected_after"; then
    print_diagnostics
    fail 'VPN profile is not connected after the GUI reconnect attempt.'
fi
if ! ip -4 route get "$relay_ip" | grep -q "dev $BACKUP_IF"; then
    print_diagnostics
    fail 'Relay route after reconnect does not use the backup interface.'
fi
public_after="$(ip -4 route get 1.1.1.1 2>&1 || true)"
if ! grep -q 'dev vpn_vpngate' <<<"$public_after"; then
    print_diagnostics
    fail 'Public route after reconnect does not use vpn_vpngate.'
fi
if ! curl -4 --connect-timeout 3 --max-time 12 -sS -o /dev/null https://api.ipify.org; then
    print_diagnostics
    fail 'Public VPN HTTPS failed after reconnect.'
fi
if curl -4 --interface "$BACKUP_IF" -k --connect-timeout 3 --max-time 5 \
    -sS -o /dev/null https://1.1.1.1; then
    print_diagnostics
    fail 'Direct backup HTTPS succeeded after reconnect while the firewall was active.'
fi
if ! nft list table inet softether_sentry >/dev/null 2>&1; then
    print_diagnostics
    fail 'Sentry firewall table is absent after reconnect.'
fi
printf 'PASS fresh VPN connection uses backup; tunneled HTTPS works and direct backup HTTPS stays blocked.\n'

printf '\nIn the GUI, Disconnect the VPN and wait for DHCP/routes/DNS to report idle/restored.\n'
if ! read -r -t 120 -p 'Press Enter after cleanup completes, or wait for rollback: '; then
    fail 'Network cleanup confirmation timed out; rollback remains armed.'
fi
if grep -q 'Connection Completed (Session Established)' <<<"$(vpn_status)"; then
    fail 'VPN still appears connected. Disconnect it in the GUI before restoring primary.'
fi

if ! timeout 45s nmcli connection up "$PRIMARY_CONN" >/dev/null; then
    fail 'Could not restore the primary connection; link rollback remains armed.'
fi
primary_down=0
ip -4 route flush cache >/dev/null 2>&1 || true
if ! ip -4 route get "$relay_ip" | grep -q "dev $PRIMARY_IF"; then
    fail 'Relay route did not return to the primary interface after cleanup.'
fi
printf 'PASS VPN cleanup completed and primary route is restored.\n'

printf 'In the GUI, click Release and wait for firewall Inactive.\n'
if ! read -r -t 90 -p 'Press Enter after Release completes, or wait for rollback: '; then
    fail 'Firewall release confirmation timed out; rollback remains armed.'
fi
if nft list table inet softether_sentry >/dev/null 2>&1; then
    fail 'Sentry firewall table remains present after GUI Release.'
fi
systemctl stop "$FIREWALL_TIMER" >/dev/null 2>&1 || true
firewall_timer_armed=0
systemctl stop "$LINK_TIMER" >/dev/null 2>&1 || true
link_timer_armed=0
printf 'PASS firewall released, both links restored, and rollback timers stopped.\n'
