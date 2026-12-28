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
unit_name="softether-fw-restart-${suffix}"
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

old_pid=$(systemctl show --property=MainPID --value softether-sentry.service)
if [[ ! $old_pid =~ ^[1-9][0-9]*$ ]]; then
  echo "The managed Sentry service is not running."
  exit 2
fi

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

echo "Sending SIGKILL to the managed Sentry process. systemd should restart it."
systemctl kill --kill-who=main --signal=SIGKILL softether-sentry.service
new_pid=0
for _attempt in $(seq 1 30); do
  new_pid=$(systemctl show --property=MainPID --value softether-sentry.service)
  if [[ $new_pid =~ ^[1-9][0-9]*$ ]] && [[ $new_pid != "$old_pid" ]] \
      && systemctl is-active --quiet softether-sentry.service; then
    break
  fi
  sleep 1
done
if [[ ! $new_pid =~ ^[1-9][0-9]*$ ]] || [[ $new_pid == "$old_pid" ]] \
    || ! systemctl is-active --quiet softether-sentry.service; then
  echo "Sentry did not restart with a new process. Leave the rollback timer armed."
  exit 1
fi
echo "Sentry restarted with process ${new_pid}. Confirm the GUI reports the firewall Active."
cat <<'EOF'

After the GUI status has refreshed, press Enter here. The script will verify
that the table remained present and direct egress is still blocked.
EOF
read -r

if ! nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table did not survive the service crash."
  exit 1
fi
expect_underlay_blocked

cat <<'EOF'

While leaving the firewall active, ask Sentry to clean up the old VPN path.
Use GUI Disconnect if it is enabled. If the SoftEther Client is already
stopped and Disconnect is unavailable, click Stop for the SoftEther Client
service instead. Then press Enter here.
EOF
read -r
if ! nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table disappeared during Disconnect."
  exit 1
fi
expect_underlay_blocked

cat <<'EOF'

In the GUI, explicitly Release the firewall, then press Enter here.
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
echo "The firewall survived Sentry's crash, then Release restored direct egress."
echo "Start the SoftEther Client service again when ready."
