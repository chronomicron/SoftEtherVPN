from __future__ import annotations

import pytest

from sentry.firewall_policy import FirewallPolicyError, connected_lockdown_rules


def test_connected_policy_is_default_drop_and_limits_underlay_egress():
    rules = connected_lockdown_rules(
        underlay_interface="enp0s8",
        tunnel_interface="vpn_vpngate",
        relay_ip="219.100.37.118",
        relay_port=443,
    )

    assert 'table inet softether_sentry {' in rules
    assert 'type filter hook input priority -10; policy drop;' in rules
    assert 'type filter hook output priority -10; policy drop;' in rules
    assert 'type filter hook forward priority -10; policy drop;' in rules
    assert 'ct state invalid drop comment "drop invalid forwarded packets"' in rules
    assert 'ct state invalid drop comment "drop invalid packets"' in rules
    assert 'iifname "vpn_vpngate" ct state established,related accept' in rules
    assert 'iifname "vpn_vpngate" meta l4proto ipv6-icmp icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert } accept' in rules
    assert 'iifname "vpn_vpngate" accept' not in rules
    assert 'oifname "vpn_vpngate" accept' in rules
    assert 'ip saddr 219.100.37.118 ct state established,related accept comment "VPN relay replies"' in rules
    assert 'meta skuid 0 ip daddr 219.100.37.118 tcp dport 443 accept comment "VPN relay TCP"' in rules
    assert 'meta skuid 0 ip daddr 219.100.37.118 meta l4proto udp accept comment "VPN relay UDP acceleration"' in rules
    assert 'oifname "enp0s8" ip daddr 219.100.37.118' not in rules
    assert 'iifname "enp0s8" ip saddr 219.100.37.118' not in rules
    assert 'oifname "enp0s8" udp sport 68 udp dport 67 accept' in rules
    assert 'oifname "enp0s8" ip daddr 0.0.0.0/0 accept' not in rules
    assert 'flush ruleset' not in rules


@pytest.mark.parametrize(
    ("underlay", "tunnel", "relay", "port"),
    [
        ("bad iface", "vpn0", "219.100.37.118", 443),
        ("enp0s8", "enp0s8", "219.100.37.118", 443),
        ("enp0s8", "vpn0", "not-an-ip", 443),
        ("enp0s8", "vpn0", "0.0.0.0", 443),
        ("enp0s8", "vpn0", "219.100.37.118", 0),
        ("enp0s8", "vpn0", "219.100.37.118", True),
    ],
)
def test_connected_policy_rejects_invalid_inputs(underlay, tunnel, relay, port):
    with pytest.raises(FirewallPolicyError):
        connected_lockdown_rules(
            underlay_interface=underlay,
            tunnel_interface=tunnel,
            relay_ip=relay,
            relay_port=port,
        )
