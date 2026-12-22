#!/usr/bin/env python3
"""Address-only ISC dhclient hook for the manual VPN adapter experiment.

This helper is deliberately not wired into the GUI or Sentry monitor. It accepts
lease information from dhclient, validates the proposed address against the
local routing table and VPN relay, then changes only an IPv4 address on the
expected SoftEther adapter. DHCP routes, DNS, and all other options are ignored.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

VPN_INTERFACE = "vpn_vpngate"
IP_COMMAND = "/usr/sbin/ip"
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def _result(ok: bool, code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"ok": ok, "code": code, "message": message, **details}


def _prefix_from_mask(mask: str) -> int:
    try:
        network = ipaddress.IPv4Network(f"0.0.0.0/{mask}")
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError) as exc:
        raise ValueError("invalid IPv4 subnet mask") from exc
    prefix = network.prefixlen
    if not 8 <= prefix <= 30:
        raise ValueError("IPv4 prefix must be between /8 and /30")
    return prefix


def _lease_address(env: Mapping[str, str], prefix: str) -> ipaddress.IPv4Interface:
    address_text = env.get(f"{prefix}ip_address", "")
    mask_text = env.get(f"{prefix}subnet_mask", "")
    try:
        address = ipaddress.IPv4Address(address_text)
        mask_prefix = _prefix_from_mask(mask_text)
        lease = ipaddress.IPv4Interface(f"{address}/{mask_prefix}")
    except (ipaddress.AddressValueError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    if address.is_unspecified or address.is_multicast or address.is_loopback or address.is_link_local:
        raise ValueError("lease address is not a usable unicast address")
    if address in (lease.network.network_address, lease.network.broadcast_address):
        raise ValueError("lease address cannot be the subnet network or broadcast address")
    return lease


def _json_output(result: Any, description: str) -> list[dict[str, Any]]:
    if result.returncode != 0:
        raise RuntimeError(f"could not inspect {description}: {result.stderr.strip()}")
    try:
        parsed = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"invalid JSON while inspecting {description}") from exc
    if not isinstance(parsed, list) or any(not isinstance(item, dict) for item in parsed):
        raise RuntimeError(f"unexpected data while inspecting {description}")
    return parsed


def _overlap_error(
    lease: ipaddress.IPv4Interface,
    env: Mapping[str, str],
    runner: Callable[..., Any],
) -> tuple[str, str] | None:
    addresses = _json_output(
        runner([IP_COMMAND, "-j", "-4", "address", "show"]), "IPv4 addresses"
    )
    for device in addresses:
        if device.get("ifname") == VPN_INTERFACE:
            continue
        info = device.get("addr_info", [])
        if not isinstance(info, list):
            raise RuntimeError("unexpected address information")
        for address in info:
            if not isinstance(address, dict) or address.get("family") != "inet":
                continue
            try:
                current = ipaddress.IPv4Interface(
                    f"{address['local']}/{address['prefixlen']}"
                )
            except (KeyError, ValueError) as exc:
                raise RuntimeError("could not validate an existing IPv4 address") from exc
            if lease.network.overlaps(current.network):
                return "subnet_overlap", f"Lease subnet {lease.network} overlaps {device.get('ifname')} ({current.network})."

    routes = _json_output(
        runner([IP_COMMAND, "-j", "-4", "route", "show", "table", "main"]),
        "IPv4 routes",
    )
    for route in routes:
        if route.get("dev") == VPN_INTERFACE or route.get("dst") in (None, "default"):
            continue
        try:
            network = ipaddress.IPv4Network(route["dst"], strict=False)
        except (KeyError, ValueError) as exc:
            raise RuntimeError("could not validate an existing IPv4 route") from exc
        if lease.network.overlaps(network):
            return "subnet_overlap", f"Lease subnet {lease.network} overlaps existing route {network}."

    relay_text = env.get("SOFTETHER_VPN_RELAY_IP", "")
    if relay_text:
        try:
            relay = ipaddress.IPv4Address(relay_text)
        except ipaddress.AddressValueError:
            return "invalid_relay", "The configured VPN relay address is invalid."
        if relay in lease.network:
            return "relay_subnet_overlap", f"Lease subnet {lease.network} contains VPN relay {relay}."
    return None


def handle_dhclient_event(
    env: Mapping[str, str] | None = None,
    *,
    runner: Callable[..., Any] = _run_ip,
) -> dict[str, Any]:
    """Handle a single dhclient hook event using only `ip address` mutations."""
    values = os.environ if env is None else env
    interface = values.get("interface", "")
    if not _INTERFACE_RE.fullmatch(interface):
        return _result(False, "invalid_interface", "Invalid adapter name.")
    if interface != VPN_INTERFACE:
        return _result(False, "wrong_interface", f"Refusing to modify adapter {interface!r}.")

    reason = values.get("reason", "")
    if reason in {"EXPIRE", "FAIL", "RELEASE", "STOP"}:
        try:
            lease = _lease_address(values, "old_")
        except ValueError:
            return _result(True, "no_previous_address", "No valid previous lease address to remove.")
        command = [IP_COMMAND, "-4", "address", "del", str(lease), "dev", VPN_INTERFACE]
        result = runner(command)
        if result.returncode != 0 and "Cannot find device" not in result.stderr:
            return _result(False, "address_remove_failed", result.stderr.strip() or "Could not remove the VPN adapter address.")
        return _result(True, "address_removed", f"Removed {lease} from {VPN_INTERFACE}.", address=str(lease))

    if reason not in {"BOUND", "REBOOT", "RENEW", "REBIND", "TIMEOUT"}:
        return _result(True, "ignored", f"Ignored dhclient event {reason!r}.")

    try:
        lease = _lease_address(values, "new_")
    except ValueError as exc:
        return _result(False, "invalid_lease", f"Refusing invalid lease: {exc}.")
    try:
        overlap = _overlap_error(lease, values, runner)
    except RuntimeError as exc:
        return _result(False, "inspection_failed", str(exc))
    if overlap:
        return _result(False, overlap[0], overlap[1])

    command = [IP_COMMAND, "-4", "address", "replace", str(lease), "dev", VPN_INTERFACE]
    result = runner(command)
    if result.returncode != 0:
        return _result(False, "address_apply_failed", result.stderr.strip() or "Could not apply the VPN adapter address.")
    return _result(
        True,
        "address_applied",
        f"Applied {lease} to {VPN_INTERFACE}; no explicit routes or DNS were configured.",
        address=str(lease),
    )


def main() -> int:
    result = handle_dhclient_event()
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
