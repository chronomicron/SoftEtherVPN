"""Pure route-stage planning for an IPv4 SoftEther tunnel.

This module only describes candidate routes. It never invokes ``ip`` or
changes the host routing table.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_TUNNEL_ROUTE_DESTINATIONS = (
    ipaddress.IPv4Network("0.0.0.0/1"),
    ipaddress.IPv4Network("128.0.0.0/1"),
)


class RoutePlanError(ValueError):
    """A route plan contains invalid, ambiguous, or conflicting inputs."""


@dataclass(frozen=True)
class RouteSpec:
    destination: ipaddress.IPv4Network
    gateway: ipaddress.IPv4Address
    interface: str


@dataclass(frozen=True)
class IPv4TunnelRoutePlan:
    relay_route: RouteSpec
    tunnel_routes: tuple[RouteSpec, RouteSpec]
    preserves_existing_default_route: bool = True


def _parse_host_address(value: str, label: str) -> ipaddress.IPv4Address:
    try:
        address = ipaddress.IPv4Address(value)
    except (ipaddress.AddressValueError, TypeError) as exc:
        raise RoutePlanError(f"{label} must be an IPv4 address.") from exc
    if address.is_unspecified or address.is_multicast or address.is_loopback or address.is_link_local:
        raise RoutePlanError(f"{label} must be usable unicast IPv4.")
    return address


def _validate_interface(value: str, label: str) -> str:
    if not isinstance(value, str) or _INTERFACE_RE.fullmatch(value) is None:
        raise RoutePlanError(f"{label} is not a valid Linux interface name.")
    return value


def plan_ipv4_tunnel_routes(
    *,
    relay_ip: str,
    underlay_gateway: str,
    underlay_interface: str,
    tunnel_gateway: str,
    tunnel_interface: str,
    tunnel_subnet: str,
) -> IPv4TunnelRoutePlan:
    """Describe a relay pin and split-default routes without applying them."""
    relay = _parse_host_address(relay_ip, "VPN relay")
    underlay = _parse_host_address(underlay_gateway, "Physical gateway")
    tunnel_next_hop = _parse_host_address(tunnel_gateway, "VPN gateway")
    physical_device = _validate_interface(underlay_interface, "Physical interface")
    tunnel_device = _validate_interface(tunnel_interface, "VPN interface")
    if physical_device == tunnel_device:
        raise RoutePlanError("Physical and VPN interfaces must be different.")
    try:
        subnet = ipaddress.IPv4Network(tunnel_subnet, strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, TypeError) as exc:
        raise RoutePlanError("VPN lease subnet must be a valid IPv4 network.") from exc
    if not 8 <= subnet.prefixlen <= 30:
        raise RoutePlanError("VPN lease subnet prefix must be between /8 and /30.")
    if relay in subnet:
        raise RoutePlanError("VPN relay address overlaps the VPN lease subnet.")
    if (
        tunnel_next_hop not in subnet
        or tunnel_next_hop in {subnet.network_address, subnet.broadcast_address}
    ):
        raise RoutePlanError("VPN gateway must be a usable address inside the VPN lease subnet.")

    relay_route = RouteSpec(
        ipaddress.IPv4Network(f"{relay}/32"), underlay, physical_device
    )
    tunnel_routes = tuple(
        RouteSpec(destination, tunnel_next_hop, tunnel_device)
        for destination in _TUNNEL_ROUTE_DESTINATIONS
    )
    return IPv4TunnelRoutePlan(relay_route, tunnel_routes)


__all__ = [
    "IPv4TunnelRoutePlan",
    "RoutePlanError",
    "RouteSpec",
    "plan_ipv4_tunnel_routes",
]
