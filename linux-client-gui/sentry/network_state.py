"""Read-only Linux network facts used by Sentry's DHCP lease owner."""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

IP_COMMAND = "/usr/sbin/ip"


def linux_interface_name_for_nic(nic_name: str) -> str:
    """Derive SoftEther's Linux TAP name using Cedar/VLanUnix.c rules."""
    cleaned = nic_name.strip()
    if not cleaned or re.fullmatch(r"[A-Za-z0-9_.-]+", cleaned) is None:
        raise OSError("SoftEther adapter name cannot be mapped safely to a Linux interface.")
    # GenerateTunName() lowercases the adapter name, prefixes `vpn_`, then
    # truncates the result to Linux's IFNAMSIZ minus its terminating NUL.
    return f"vpn_{cleaned.lower()}"[:15]


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


def interface_mac(
    interface: str,
    *,
    runner: Callable[[Sequence[str]], Any] = _run_ip,
    ip_command: str = IP_COMMAND,
) -> bytes:
    """Return a valid, currently-up Ethernet address for one exact interface."""
    result = runner([ip_command, "-j", "link", "show", "dev", interface])
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or "Could not inspect the VPN adapter.")
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, list):
            raise ValueError("unexpected adapter data")
        device = next(
            item for item in data
            if isinstance(item, dict) and item.get("ifname") == interface
        )
        flags = device.get("flags", [])
        address = device.get("address")
        if not isinstance(flags, list) or "UP" not in flags:
            raise ValueError(f"VPN adapter {interface} is not up")
        if not isinstance(address, str):
            raise ValueError("VPN adapter has no hardware address")
        mac = bytes.fromhex(address.replace(":", ""))
        if len(mac) != 6 or mac == b"\0" * 6 or mac[0] & 1:
            raise ValueError("VPN adapter hardware address is not unicast Ethernet")
        return mac
    except (StopIteration, TypeError, ValueError, KeyError) as exc:
        raise OSError(f"Could not read a usable MAC address for {interface}: {exc}") from exc


def interface_for_mac(
    mac: bytes,
    *,
    runner: Callable[[Sequence[str]], Any] = _run_ip,
    ip_command: str = IP_COMMAND,
) -> str:
    """Find exactly one up Linux interface matching a SoftEther adapter MAC."""
    if len(mac) != 6 or mac == b"\0" * 6 or mac[0] & 1:
        raise OSError("SoftEther returned an invalid virtual adapter MAC address.")
    result = runner([ip_command, "-j", "link", "show"])
    if result.returncode != 0:
        raise OSError(result.stderr.strip() or "Could not list Linux network interfaces.")
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, list):
            raise ValueError("unexpected interface data")
        matches = []
        for device in data:
            if not isinstance(device, dict):
                raise ValueError("malformed interface data")
            if not isinstance(device.get("address"), str):
                continue
            device_mac = bytes.fromhex(device["address"].replace(":", ""))
            if device_mac != mac:
                continue
            if "UP" not in device.get("flags", []):
                raise ValueError("matching VPN adapter is not up")
            name = device.get("ifname")
            if not isinstance(name, str) or not name:
                raise ValueError("matching VPN adapter has no interface name")
            matches.append(name)
        if len(matches) != 1:
            raise ValueError("expected exactly one up Linux interface with the VPN adapter MAC")
        return matches[0]
    except (TypeError, ValueError, KeyError) as exc:
        raise OSError(f"Could not correlate SoftEther adapter to a Linux interface: {exc}") from exc


def network_snapshot(
    interface: str,
    *,
    runner: Callable[[Sequence[str]], Any] = _run_ip,
    ip_command: str = IP_COMMAND,
    ignore_sentry_tunnel_routes: bool = False,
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
    target_networks: set[ipaddress.IPv4Network] = set()
    for device in devices:
        if not isinstance(device, dict):
            raise OSError("The ip utility returned malformed address data.")
        is_target = device.get("ifname") == interface
        addresses = device.get("addr_info", [])
        if not isinstance(addresses, list):
            raise OSError("The ip utility returned malformed address data.")
        for address in addresses:
            if not isinstance(address, dict) or address.get("family") != "inet":
                continue
            try:
                subnet = ipaddress.IPv4Interface(
                    f"{address['local']}/{address['prefixlen']}"
                ).network
            except (KeyError, TypeError, ValueError) as exc:
                raise OSError("Could not parse a local IPv4 address.") from exc
            (target_networks if is_target else networks).add(subnet)

    for route in routes:
        if not isinstance(route, dict):
            raise OSError("The ip utility returned malformed route data.")
        destination = route.get("dst")
        if destination in (None, "default"):
            continue
        if not isinstance(destination, str):
            raise OSError("The ip utility returned an invalid route destination.")
        if (
            ignore_sentry_tunnel_routes
            and route.get("dev") == interface
            and str(route.get("protocol", route.get("proto", ""))) == "200"
            and destination in {"0.0.0.0/1", "128.0.0.0/1"}
        ):
            continue
        try:
            parsed_network = ipaddress.ip_network(destination, strict=False)
        except ValueError as exc:
            raise OSError("Could not parse a local route destination.") from exc
        if isinstance(parsed_network, ipaddress.IPv4Network):
            if route.get("dev") == interface and parsed_network in target_networks:
                continue
            networks.add(parsed_network)
    return tuple(sorted(networks, key=lambda item: (int(item.network_address), item.prefixlen)))
