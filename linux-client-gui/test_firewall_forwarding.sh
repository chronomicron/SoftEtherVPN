#!/usr/bin/env bash
set -Eeuo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script with sudo from the client VM."
  exit 2
fi

for command_name in ip nft ping sysctl systemd-run systemctl; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "Required command is missing: $command_name"
    exit 2
  fi
done

if nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry firewall table is already present. Release it before this test."
  exit 2
fi

suffix=$(printf '%04x' "$(( $$ % 65536 ))")
namespace_a="sefw-a-${suffix}"
namespace_b="sefw-b-${suffix}"
host_a="sefa${suffix}"
host_b="sefb${suffix}"
peer_a="sepa${suffix}"
peer_b="sepb${suffix}"
unit_name="softether-fw-forward-${suffix}"
old_forwarding=$(sysctl -n net.ipv4.ip_forward)
rollback_timer_armed=0

expect_full_ping() {
  local output
  output=$(ip netns exec "$namespace_a" ping -q -c 3 -W 1 198.18.1.2 2>&1) || {
    printf '%s\n' "$output"
    return 1
  }
  printf '%s\n' "$output"
  grep -qE '3 packets transmitted, 3 received' <<<"$output"
}

cleanup() {
  set +e
  ip netns del "$namespace_a" >/dev/null 2>&1
  ip netns del "$namespace_b" >/dev/null 2>&1
  ip link del "$host_a" >/dev/null 2>&1
  ip link del "$host_b" >/dev/null 2>&1
  sysctl -q -w "net.ipv4.ip_forward=${old_forwarding}"
  if [[ $rollback_timer_armed -eq 0 ]]; then
    systemctl stop "${unit_name}.timer" >/dev/null 2>&1
  else
    echo "The five-minute rollback timer was left armed for safety."
  fi
}
trap cleanup EXIT INT TERM

ip netns add "$namespace_a"
ip netns add "$namespace_b"
ip link add "$host_a" type veth peer name "$peer_a"
ip link set "$peer_a" netns "$namespace_a"
ip link add "$host_b" type veth peer name "$peer_b"
ip link set "$peer_b" netns "$namespace_b"

ip link set "$host_a" up
ip address add 198.18.0.1/30 dev "$host_a"
ip link set "$host_b" up
ip address add 198.18.1.1/30 dev "$host_b"

ip -n "$namespace_a" link set lo up
ip -n "$namespace_a" link set "$peer_a" up
ip -n "$namespace_a" address add 198.18.0.2/30 dev "$peer_a"
ip -n "$namespace_a" route add 198.18.1.0/30 via 198.18.0.1
ip -n "$namespace_b" link set lo up
ip -n "$namespace_b" link set "$peer_b" up
ip -n "$namespace_b" address add 198.18.1.2/30 dev "$peer_b"
ip -n "$namespace_b" route add 198.18.0.0/30 via 198.18.1.1

sysctl -q -w net.ipv4.ip_forward=1

echo "Checking the isolated routed path before firewall Enable."
ip netns exec "$namespace_a" ping -q -c 1 -W 1 198.18.1.2 >/dev/null 2>&1 || true
if ! expect_full_ping; then
  echo "Baseline forwarding did not work. The firewall test was not run."
  exit 1
fi

systemd-run --unit="$unit_name" --on-active=5m /usr/sbin/nft delete table inet softether_sentry
rollback_timer_armed=1
cat <<'EOF'

The isolated forwarding path works. Use the GUI to enable the Sentry
firewall now, then press Enter here within five minutes.
EOF
read -r

if ! nft list chain inet softether_sentry forward >/dev/null 2>&1; then
  echo "The Sentry forward chain is missing. Release any table in the GUI."
  exit 1
fi

echo "Checking that the active firewall blocks the isolated forwarded flow."
if ip netns exec "$namespace_a" ping -c 2 -W 1 198.18.1.2; then
  echo "Forwarded traffic still passed while the Sentry firewall was active."
  exit 1
fi
echo "Forwarded traffic was blocked while the Sentry firewall was active."

cat <<'EOF'

Use the GUI to Release the Sentry firewall, then press Enter here within
five minutes. The test will confirm the isolated path works again.
EOF
read -r

if nft list table inet softether_sentry >/dev/null 2>&1; then
  echo "The Sentry table is still present. Release it before continuing."
  exit 1
fi
systemctl stop "${unit_name}.timer" >/dev/null 2>&1
rollback_timer_armed=0
if ! expect_full_ping; then
  echo "Forwarding did not recover after Release."
  echo "IPv4 forwarding setting: $(sysctl -n net.ipv4.ip_forward)"
  echo "nftables ruleset after Release:"
  nft list ruleset
  if command -v iptables >/dev/null 2>&1; then
    echo "IPv4 FORWARD policy and rules:"
    iptables -S FORWARD
  fi
  exit 1
fi

echo "Forwarded traffic passed again after Release."
rollback_timer_armed=0
