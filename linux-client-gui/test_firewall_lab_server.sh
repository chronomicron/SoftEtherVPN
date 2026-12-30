#!/usr/bin/env bash
set -euo pipefail

readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly PYTHON="$SCRIPT_DIR/.venv/bin/python"
readonly VPNCMD="/usr/local/vpnclient/vpncmd"
readonly UNDERLAY="enp0s3"
readonly TUNNEL="vpn_lab6"
readonly SERVER="192.168.77.1"
readonly SERVER_PORT="443"
readonly CLIENT_V4="192.168.77.2"
readonly TABLE_FAMILY="inet"
readonly TABLE_NAME="softether_lab_firewall_probe"
readonly UNIT="softether-fw-lab-probe-$(date +%s)-$$"
readonly TIMER="${UNIT}.timer"

# The CLI modules are imported from the project package. Make invocation from
# any caller directory behave the same as invocation from the project folder.
cd -- "$SCRIPT_DIR"

table_may_exist=0

cleanup() {
    if (( table_may_exist )); then
        /usr/sbin/nft delete table "$TABLE_FAMILY" "$TABLE_NAME" >/dev/null 2>&1 || true
    fi
    systemctl stop "$TIMER" >/dev/null 2>&1 || true
}

fail() {
    printf 'FAIL %s\n' "$*" >&2
    exit 1
}

if [[ "$EUID" -ne 0 ]]; then
    printf 'Run with sudo so the temporary firewall and IPv6 test state can be managed.\n' >&2
    exit 2
fi
if [[ ! -x "$PYTHON" || ! -x "$VPNCMD" ]]; then
    printf 'The project virtual environment or SoftEther vpncmd was not found.\n' >&2
    exit 2
fi
if [[ "$(cat "/sys/class/net/$UNDERLAY/operstate" 2>/dev/null || true)" != "up" ]] || \
   ! /usr/sbin/ip -o -4 address show dev "$UNDERLAY" | grep -q " $CLIENT_V4/24"; then
    fail "$UNDERLAY must be up with $CLIENT_V4/24 on the isolated SoftEtherLab network."
fi
if ! /usr/sbin/ip link show dev "$TUNNEL" >/dev/null 2>&1; then
    fail "$TUNNEL is missing. Connect the lab-ipv6 profile in VM Lab Debug first."
fi
if ! "$VPNCMD" localhost /CLIENT /CMD AccountStatusGet lab-ipv6 2>&1 | \
     grep -q 'Connection Completed (Session Established)'; then
    fail 'The lab-ipv6 profile is not connected. Connect it in VM Lab Debug first.'
fi
if ! /usr/sbin/ip -4 route get "$SERVER" | grep -q "dev $UNDERLAY"; then
    fail "The lab server route must use $UNDERLAY."
fi
if /usr/sbin/nft list tables | grep -q .; then
    fail 'Existing nftables tables were found. This lab probe requires an empty nftables baseline.'
fi
if ! "$PYTHON" -m sentry.manual_firewall_preflight; then
    fail 'A known firewall manager or existing firewall rule was detected; no lab policy was applied.'
fi
trap cleanup EXIT INT TERM

printf 'Isolated lab-server firewall policy test\n'
printf 'Underlay: %s to server %s:%s; VPN tunnel: %s\n' \
    "$UNDERLAY" "$SERVER" "$SERVER_PORT" "$TUNNEL"
printf 'This uses a separate temporary table, not the GUI-managed Sentry firewall.\n'
printf 'It does not add addresses or routes. The server capture can observe the\n'
printf 'existing SoftEther session and the test TCP probe on the isolated lab link.\n'
printf 'The rollback timer deletes only %s %s.\n\n' "$TABLE_FAMILY" "$TABLE_NAME"

rules="$($PYTHON - <<'PY'
from sentry.firewall_policy import connected_lockdown_rules

rules = connected_lockdown_rules(
    underlay_interface="enp0s3",
    tunnel_interface="vpn_lab6",
    relay_ip="192.168.77.1",
    relay_port=443,
    ownership_comment="SoftEther isolated lab firewall probe",
)
print(rules.replace("table inet softether_sentry", "table inet softether_lab_firewall_probe", 1), end="")
PY
)"
printf '%s\n' "$rules" | /usr/sbin/nft --check --file - || fail 'nft syntax check failed.'

systemd-run --unit="$UNIT" --on-active=5m /usr/sbin/nft delete table \
    "$TABLE_FAMILY" "$TABLE_NAME"
table_may_exist=1
printf '\nApplying the temporary default-drop policy. It allows only the lab relay\n'
printf 'on the underlay, traffic on %s, loopback, and underlay DHCP.\n' "$TUNNEL"
printf 'Press Enter to apply, or Ctrl+C to cancel. '
read -r
printf '%s\n' "$rules" | /usr/sbin/nft --file -

printf '\nChecking that a new TCP connection to the lab server relay is allowed.\n'
if "$PYTHON" - <<'PY'
import socket

connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
connection.settimeout(3)
try:
    connection.connect(("192.168.77.1", 443))
finally:
    connection.close()
PY
then
    printf 'PASS new TCP connection to %s:%s succeeded.\n' "$SERVER" "$SERVER_PORT"
else
    fail 'The allowed lab-server TCP connection failed.'
fi

if "$VPNCMD" localhost /CLIENT /CMD AccountStatusGet lab-ipv6 2>&1 | \
   grep -q 'Connection Completed (Session Established)'; then
    printf 'PASS the existing lab VPN session remains established.\n'
else
    fail 'The lab VPN session was lost while the temporary policy was active.'
fi

printf '\nChecking that direct numeric-IP HTTPS on the NAT underlay is blocked.\n'
if curl -4 --interface enp0s8 --connect-timeout 3 --max-time 5 -k -I https://1.1.1.1; then
    fail 'Direct underlay HTTPS unexpectedly succeeded.'
else
    printf 'PASS direct underlay HTTPS was blocked.\n'
fi

printf '\nRemoving only the lab probe table.\n'
cleanup
table_may_exist=0
systemctl stop "$TIMER" >/dev/null 2>&1 || true
trap - EXIT INT TERM
printf 'PASS lab firewall probe cleaned up; Sentry firewall table was never touched.\n'
