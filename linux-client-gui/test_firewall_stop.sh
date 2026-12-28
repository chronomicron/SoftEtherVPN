#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  echo "Usage: sudo $0 <underlay-interface> <connected-relay-ip>"
}

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script with sudo from the client VM."
  exit 2
fi
if [[ $# -ne 2 ]]; then
  usage
  exit 2
fi

underlay=$1
relay_ip=$2
for command_name in ip nft curl systemd-run systemctl; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "Required command is missing: $command_name"
    exit 2
  fi
done

if nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table is already present. Release it before this test."
  exit 2
fi

relay_path=$(ip -4 route get "$relay_ip")
if [[ " $relay_path " != *" dev ${underlay} "* ]]; then
  echo "The connected relay route does not use ${underlay}: ${relay_path}"
  exit 2
fi

suffix=$(printf '%04x' "$(( $$ % 65536 ))")
unit_name="softether-fw-stop-${suffix}"
rollback_timer_armed=0

cleanup() {
  if [[ $rollback_timer_armed -eq 1 ]]; then
    echo "The five-minute firewall rollback timer was left armed for safety."
  else
    systemctl stop "${unit_name}.timer" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

expect_underlay_blocked() {
  echo "Checking that direct numeric-IP egress is blocked on ${underlay}."
  if curl -4 -k --silent --show-error --interface "$underlay" \
      --connect-timeout 3 --max-time 5 -I https://1.1.1.1; then
    echo "Direct underlay traffic unexpectedly succeeded."
    return 1
  fi
  echo "Direct underlay traffic was blocked."
}

systemd-run --unit="$unit_name" --on-active=5m /usr/sbin/nft delete table inet softether_sentry
rollback_timer_armed=1
cat <<'EOF'

The relay route uses the selected underlay. In the GUI, enable the Sentry
firewall, then press Enter here within five minutes.
EOF
read -r

if ! nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table is missing."
  exit 1
fi
expect_underlay_blocked

cat <<'EOF'

In the GUI, click Stop for the SoftEther VPN Client service. Then press
Enter here to check that the firewall remains active and direct traffic
stays blocked.
EOF
read -r

if ! nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table disappeared after Stop."
  exit 1
fi
ip -4 route get 1.1.1.1
expect_underlay_blocked
echo "The Sentry firewall table remained active after Stop."

cat <<'EOF'

In the GUI, explicitly Release the Sentry firewall, then press Enter here.
The script will confirm direct traffic resumes.
EOF
read -r

if nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table is still present. Release it before continuing."
  exit 1
fi
systemctl stop "${unit_name}.timer" >/dev/null 2>&1
rollback_timer_armed=0
if ! curl -4 -k --silent --show-error --interface "$underlay" \
    --connect-timeout 3 --max-time 10 -I https://1.1.1.1; then
  echo "Direct underlay traffic did not resume after Release."
  exit 1
fi
echo "Direct underlay traffic resumed after Release."
echo "The test is complete. Start the SoftEther Client service again when ready."
