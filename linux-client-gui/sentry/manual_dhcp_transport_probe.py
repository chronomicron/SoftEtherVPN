"""Manual probe for the built-in DHCP packet transport.

By default, this helper sends one DISCOVER and observes a valid OFFER on one
explicitly named SoftEther adapter. Its opt-in acquire-release mode completes a
full DHCP exchange and sends DHCPRELEASE; an additional option performs one
immediate renewal. Address application is separately opt-in. The helper never
changes the default route or DNS.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .dhcp_address import AddressJournal, AddressManagerError, DhcpAddressManager
from .dhcp_client import DhcpClient, DhcpClientError

IP_COMMAND = "/usr/sbin/ip"
_VPN_INTERFACE_RE = re.compile(r"^vpn_[A-Za-z0-9_.:-]{1,10}$")


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


def _probe_journal_path() -> Path:
    """Return a root-owned runtime journal path scoped to the invoking user."""
    invoking_uid = os.environ.get("SUDO_UID", str(os.getuid()))
    if not invoking_uid.isdecimal():
        raise OSError("Could not determine the invoking user's numeric ID.")
    return Path(f"/run/softether-gui-dhcp-probe-{invoking_uid}.json")


def _acquire_release(
    client: DhcpClient,
    interface: str,
    relay_ip: str,
    *,
    address_manager: DhcpAddressManager | None = None,
    renew_once: bool = False,
) -> None:
    """Acquire and release a lease, optionally applying only its adapter address."""
    grant = client.acquire(relay_ip)
    release_grant = grant
    errors: list[str] = []
    try:
        if address_manager is not None:
            address_manager.apply(interface, grant)
            print(f"Address applied and verified: {grant.lease.address} on {interface}.")
        if renew_once:
            renewed = client.renew(grant, relay_ip)
            release_grant = renewed
            if address_manager is not None:
                address_manager.apply(interface, renewed)
                print(f"Renewed address applied and verified: {renewed.lease.address} on {interface}.")
            print(
                f"DHCP renewal ACK received: address={renewed.lease.address}, "
                f"lease={renewed.lease.lifetime_seconds}s."
            )
        print(
            f"ACK received: address={release_grant.lease.address}, "
            f"server={release_grant.server_identifier}, "
            f"lease={release_grant.lease.lifetime_seconds}s."
        )
    except (AddressManagerError, DhcpClientError) as exc:
        errors.append(f"DHCP renewal or address apply failed: {exc}")

    try:
        print("Sending DHCPRELEASE.")
        client.release(release_grant)
        print("DHCPRELEASE sent successfully.")
    except DhcpClientError as exc:
        errors.append(f"DHCPRELEASE failed: {exc}")

    if address_manager is not None:
        try:
            removed = address_manager.release()
            if removed:
                print(f"Removed the journaled address from {interface}.")
        except AddressManagerError as exc:
            errors.append(f"Local address cleanup failed: {exc}")
    print(
        "No default route or DNS was configured; Linux may create a connected "
        "subnet route while the address is applied."
    )
    if errors:
        raise DhcpClientError("probe_cleanup_failed", "; ".join(errors))


def network_snapshot(
    interface: str,
    *,
    runner: Callable[[Sequence[str]], Any] = _run_ip,
    ip_command: str = IP_COMMAND,
) -> tuple[ipaddress.IPv4Network, ...]:
    """Read other interfaces' IPv4 subnets and non-default routes."""
    address_result = runner([ip_command, "-j", "-4", "address", "show"])
    if address_result.returncode != 0:
        raise OSError(address_result.stderr.strip() or "Could not inspect local IPv4 addresses.")
    route_result = runner([ip_command, "-j", "-4", "route", "show"])
    if route_result.returncode != 0:
        raise OSError(route_result.stderr.strip() or "Could not inspect local IPv4 routes.")

    try:
        devices = json.loads(address_result.stdout)
        routes = json.loads(route_result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise OSError("The ip utility returned invalid JSON.") from exc
    if not isinstance(devices, list) or not isinstance(routes, list):
        raise OSError("The ip utility returned an unexpected JSON structure.")

    networks: set[ipaddress.IPv4Network] = set()
    target_interface_networks: set[ipaddress.IPv4Network] = set()
    for device in devices:
        if not isinstance(device, dict):
            continue
        is_target_interface = device.get("ifname") == interface
        addresses = device.get("addr_info", [])
        if not isinstance(addresses, list):
            raise OSError("The ip utility returned malformed address data.")
        for address in addresses:
            if not isinstance(address, dict) or address.get("family") != "inet":
                continue
            try:
                address_network = ipaddress.IPv4Interface(
                    f"{address['local']}/{address['prefixlen']}"
                ).network
                if is_target_interface:
                    target_interface_networks.add(address_network)
                else:
                    networks.add(address_network)
            except (KeyError, ValueError, TypeError) as exc:
                raise OSError("Could not parse a local IPv4 address.") from exc

    for route in routes:
        if not isinstance(route, dict):
            raise OSError("The ip utility returned malformed route data.")
        destination = route.get("dst")
        if destination in (None, "default"):
            continue
        if not isinstance(destination, str):
            raise OSError("The ip utility returned an invalid route destination.")
        try:
            network = ipaddress.ip_network(destination, strict=False)
        except ValueError as exc:
            raise OSError("Could not parse a local route destination.") from exc
        if isinstance(network, ipaddress.IPv4Network):
            # The address-only probe may already have applied this lease. Ignore
            # only the matching kernel-connected route for that address; other
            # routes on the VPN adapter still participate in overlap checks.
            if route.get("dev") == interface and network in target_interface_networks:
                continue
            networks.add(network)
    return tuple(sorted(networks, key=lambda item: (int(item.network_address), item.prefixlen)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Probe DHCP on a SoftEther adapter without configuring the OS."
    )
    parser.add_argument("--interface", required=True, help="SoftEther TAP interface, e.g. vpn_vpngate")
    parser.add_argument("--relay", required=True, help="IPv4 address of the connected VPN relay")
    parser.add_argument(
        "--acquire-release",
        action="store_true",
        help=(
            "run DISCOVER/OFFER/REQUEST/ACK, then send DHCPRELEASE; "
            "never apply the address or routes/DNS"
        ),
    )
    parser.add_argument(
        "--apply-address",
        action="store_true",
        help=(
            "with --acquire-release, apply the validated IPv4 address to the "
            "VPN adapter, then remove that exact address after DHCPRELEASE"
        ),
    )
    parser.add_argument(
        "--renew-once",
        action="store_true",
        help=(
            "with --acquire-release, perform one immediate DHCP renewal before release; "
            "use with --apply-address to verify address refresh too"
        ),
    )
    args = parser.parse_args(argv)
    if _VPN_INTERFACE_RE.fullmatch(args.interface) is None:
        parser.error("interface must be a vpn_* SoftEther adapter name")
    if args.apply_address and not args.acquire_release:
        parser.error("--apply-address requires --acquire-release")
    if args.renew_once and not args.acquire_release:
        parser.error("--renew-once requires --acquire-release")
    try:
        relay_ip = ipaddress.IPv4Address(args.relay)
    except ipaddress.AddressValueError:
        parser.error("relay must be a valid IPv4 address")

    try:
        link_result = _run_ip([IP_COMMAND, "-j", "link", "show", "dev", args.interface])
        if link_result.returncode != 0:
            raise OSError(link_result.stderr.strip() or "Could not inspect the VPN adapter.")
        link_data = json.loads(link_result.stdout)
        if not isinstance(link_data, list):
            raise OSError("The ip utility returned unexpected adapter data.")
        device = next(
            item
            for item in link_data
            if isinstance(item, dict) and item.get("ifname") == args.interface
        )
        flags = device.get("flags", [])
        if not isinstance(flags, list) or "UP" not in flags:
            raise OSError(f"VPN adapter {args.interface} is not up.")
        mac = bytes.fromhex(device["address"].replace(":", ""))
        if len(mac) != 6:
            raise ValueError("adapter MAC address must contain six bytes")
        client = DhcpClient(
            args.interface,
            mac,
            lambda: network_snapshot(args.interface),
        )
        if args.apply_address:
            print(
                f"Address test: DHCP packets will use {args.interface}; the validated "
                "address will be applied temporarily, then removed. The default route "
                "and DNS will not be changed."
            )
        elif args.acquire_release:
            print(
                f"Probe only: DHCP packets will use {args.interface}; "
                "no address, route, or DNS will be configured."
            )
        else:
            print(
                f"Probe only: DHCP packets will use {args.interface}; "
                "no lease, address, route, or DNS will be configured."
            )
        if args.acquire_release:
            manager = None
            if args.apply_address:
                if os.geteuid() != 0:
                    raise OSError("--apply-address requires running the probe with sudo.")
                manager = DhcpAddressManager(AddressJournal(_probe_journal_path()))
                manager.recover()
            _acquire_release(
                client,
                args.interface,
                str(relay_ip),
                address_manager=manager,
                renew_once=args.renew_once,
            )
        else:
            offer = client.inspect_offer(str(relay_ip))
            print(
                f"OFFER received (no lease requested): address={offer.lease.address}, "
                f"server={offer.server_identifier}, offered-lifetime={offer.lease.lifetime_seconds}s"
            )
        return 0
    except (
        DhcpClientError,
        AddressManagerError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
    ) as exc:
        print(f"DHCP transport probe failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
