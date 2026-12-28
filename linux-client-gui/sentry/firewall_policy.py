"""Pure nftables policy builder for an isolated connected-lockdown test.

This module only validates inputs and renders a ruleset. It does not execute
nft, load rules, or change the host firewall.
"""

from __future__ import annotations

import ipaddress
import re

SENTRY_TABLE = "softether_sentry"
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


class FirewallPolicyError(ValueError):
    """A firewall policy input cannot be represented safely."""


def _validate_interface(value: str, field_name: str) -> str:
    if not isinstance(value, str) or _INTERFACE_RE.fullmatch(value) is None:
        raise FirewallPolicyError(f"{field_name} is not a valid Linux interface name.")
    return value


def connected_lockdown_rules(
    *,
    underlay_interface: str,
    tunnel_interface: str,
    relay_ip: str,
    relay_port: int,
    ownership_comment: str = "SoftEther Sentry connected lockdown test",
) -> str:
    """Render a connected-state, default-drop test policy.

    The policy allows loopback, traffic routed through the active VPN adapter,
    the pinned IPv4 relay endpoint, and underlay DHCP. Forwarded traffic is
    dropped. It does not allow the VPN Gate catalog fetch and is not intended
    for startup lockdown. The caller must supply a currently connected relay
    and the exact interfaces.
    """
    underlay = _validate_interface(underlay_interface, "Underlay interface")
    tunnel = _validate_interface(tunnel_interface, "VPN interface")
    if underlay == tunnel:
        raise FirewallPolicyError("Underlay and VPN interfaces must be different.")
    try:
        relay = ipaddress.IPv4Address(relay_ip)
    except (ipaddress.AddressValueError, TypeError) as exc:
        raise FirewallPolicyError("VPN relay must be a valid IPv4 address.") from exc
    if relay.is_unspecified or relay.is_multicast or relay.is_loopback or relay.is_link_local:
        raise FirewallPolicyError("VPN relay must be usable unicast IPv4.")
    if isinstance(relay_port, bool) or not isinstance(relay_port, int) or not 1 <= relay_port <= 65535:
        raise FirewallPolicyError("VPN relay port must be an integer from 1 to 65535.")
    if (
        not isinstance(ownership_comment, str)
        or not ownership_comment
        or len(ownership_comment) > 128
        or any(ord(character) < 32 or character == '"' for character in ownership_comment)
    ):
        raise FirewallPolicyError("Firewall ownership comment is invalid.")

    return f'''table inet {SENTRY_TABLE} {{
    comment "{ownership_comment}"

    chain input {{
        type filter hook input priority -10; policy drop;
        ct state invalid drop comment "drop invalid packets"
        iifname "lo" accept comment "loopback"
        iifname "{tunnel}" ct state established,related accept comment "VPN connection replies"
        iifname "{tunnel}" meta l4proto ipv6-icmp icmpv6 type {{ nd-neighbor-solicit, nd-neighbor-advert }} accept comment "VPN IPv6 neighbor discovery"
        iifname "{underlay}" ip saddr {relay} ct state established,related accept comment "VPN relay replies"
        iifname "{underlay}" udp sport 67 udp dport 68 accept comment "underlay DHCP replies"
    }}

    chain output {{
        type filter hook output priority -10; policy drop;
        ct state invalid drop comment "drop invalid packets"
        oifname "lo" accept comment "loopback"
        oifname "{tunnel}" accept comment "VPN interface"
        oifname "{underlay}" ip daddr {relay} tcp dport {relay_port} accept comment "VPN relay TCP"
        oifname "{underlay}" ip daddr {relay} meta l4proto udp accept comment "VPN relay UDP acceleration"
        oifname "{underlay}" udp sport 68 udp dport 67 accept comment "underlay DHCP requests"
    }}

    chain forward {{
        type filter hook forward priority -10; policy drop;
        ct state invalid drop comment "drop invalid forwarded packets"
    }}
}}
'''


__all__ = ["FirewallPolicyError", "SENTRY_TABLE", "connected_lockdown_rules"]
