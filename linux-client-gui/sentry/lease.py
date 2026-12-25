"""Backend-independent validation for untrusted VPN DHCP leases."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from collections.abc import Iterable

MIN_LEASE_SECONDS = 300
MAX_LEASE_SECONDS = 24 * 60 * 60


class LeaseValidationError(ValueError):
    """A DHCP lease field or network relationship failed validation."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class IPv4Lease:
    address: ipaddress.IPv4Interface
    lifetime_seconds: int


def parse_ipv4_lease(
    address_text: str,
    subnet_mask_text: str,
    lifetime_text: str,
    relay_ip_text: str,
) -> IPv4Lease:
    """Parse a lease, requiring relay identity and a bounded safe lifetime."""
    if not relay_ip_text:
        raise LeaseValidationError("invalid_relay", "VPN relay address is required.")
    try:
        relay = ipaddress.IPv4Address(relay_ip_text)
    except ipaddress.AddressValueError as exc:
        raise LeaseValidationError("invalid_relay", "VPN relay address is invalid.") from exc

    try:
        mask_value = int(ipaddress.IPv4Address(subnet_mask_text))
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError) as exc:
        raise LeaseValidationError("invalid_lease", "IPv4 subnet mask is invalid.") from exc
    inverse_mask = (~mask_value) & 0xFFFFFFFF
    if inverse_mask & (inverse_mask + 1):
        raise LeaseValidationError("invalid_lease", "IPv4 subnet mask is not contiguous.")
    prefix = mask_value.bit_count()
    if not 8 <= prefix <= 30:
        raise LeaseValidationError("invalid_lease", "IPv4 prefix must be between /8 and /30.")

    try:
        address = ipaddress.IPv4Address(address_text)
    except ipaddress.AddressValueError as exc:
        raise LeaseValidationError("invalid_lease", "IPv4 lease address is invalid.") from exc
    lease_address = ipaddress.IPv4Interface(f"{address}/{prefix}")
    if (
        address.is_unspecified
        or address.is_multicast
        or address.is_loopback
        or address.is_link_local
    ):
        raise LeaseValidationError("invalid_lease", "Lease address is not usable unicast.")
    if address in (lease_address.network.network_address, lease_address.network.broadcast_address):
        raise LeaseValidationError("invalid_lease", "Lease address is the subnet network or broadcast address.")
    if relay in lease_address.network:
        raise LeaseValidationError(
            "relay_subnet_overlap",
            f"Lease subnet {lease_address.network} contains VPN relay {relay}.",
        )

    try:
        offered_lifetime = int(lifetime_text)
    except (TypeError, ValueError) as exc:
        raise LeaseValidationError("invalid_lifetime", "DHCP lease lifetime is invalid.") from exc
    if offered_lifetime < MIN_LEASE_SECONDS:
        raise LeaseValidationError(
            "invalid_lifetime",
            f"DHCP lease lifetime is shorter than {MIN_LEASE_SECONDS} seconds.",
        )
    lifetime = min(offered_lifetime, MAX_LEASE_SECONDS)
    return IPv4Lease(lease_address, lifetime)


def validate_no_subnet_overlap(
    lease: IPv4Lease, existing_networks: Iterable[ipaddress.IPv4Network]
) -> None:
    """Reject a lease subnet that overlaps any supplied local network/route."""
    for network in existing_networks:
        if lease.address.network.overlaps(network):
            raise LeaseValidationError(
                "subnet_overlap",
                f"Lease subnet {lease.address.network} overlaps existing network {network}.",
            )


def validate_default_gateway(
    lease: IPv4Lease, gateway: ipaddress.IPv4Address
) -> ipaddress.IPv4Address:
    """Validate a relay-advertised gateway without installing any route."""
    network = lease.address.network
    if (
        gateway.is_unspecified
        or gateway.is_multicast
        or gateway.is_loopback
        or gateway.is_link_local
        or gateway not in network
        or gateway
        in {
            network.network_address,
            network.broadcast_address,
            lease.address.ip,
        }
    ):
        raise LeaseValidationError(
            "invalid_gateway",
            f"DHCP gateway {gateway} is not a usable address in lease subnet {network}.",
        )
    return gateway
