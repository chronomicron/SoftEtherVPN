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

from sentry.lease import LeaseValidationError, parse_ipv4_lease, validate_no_subnet_overlap

VPN_INTERFACE = "vpn_vpngate"
IP_COMMAND = "/usr/sbin/ip"
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def _result(ok: bool, code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"ok": ok, "code": code, "message": message, **details}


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


def _existing_networks(runner: Callable[..., Any]) -> list[ipaddress.IPv4Network]:
    networks: list[ipaddress.IPv4Network] = []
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
            networks.append(current.network)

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
        networks.append(network)
    return networks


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
            old_address = ipaddress.IPv4Address(values.get("old_ip_address", ""))
            old_prefix = ipaddress.IPv4Network(
                f"0.0.0.0/{values.get('old_subnet_mask', '')}"
            ).prefixlen
            if not 8 <= old_prefix <= 30:
                raise ValueError("old prefix outside supported range")
            lease_address = ipaddress.IPv4Interface(f"{old_address}/{old_prefix}")
        except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, ValueError):
            return _result(True, "no_previous_address", "No valid previous lease address to remove.")
        command = [IP_COMMAND, "-4", "address", "del", str(lease_address), "dev", VPN_INTERFACE]
        result = runner(command)
        if result.returncode != 0 and "Cannot find device" not in result.stderr:
            return _result(False, "address_remove_failed", result.stderr.strip() or "Could not remove the VPN adapter address.")
        return _result(True, "address_removed", f"Removed {lease_address} from {VPN_INTERFACE}.", address=str(lease_address))

    if reason in {"REBOOT", "TIMEOUT"}:
        return _result(False, "stale_lease_event", f"Refusing to apply address from {reason} event.")
    if reason not in {"BOUND", "RENEW", "REBIND"}:
        return _result(True, "ignored", f"Ignored dhclient event {reason!r}.")

    try:
        lease = parse_ipv4_lease(
            values.get("new_ip_address", ""),
            values.get("new_subnet_mask", ""),
            values.get("new_dhcp_lease_time", ""),
            values.get("SOFTETHER_VPN_RELAY_IP", ""),
        )
        validate_no_subnet_overlap(lease, _existing_networks(runner))
    except LeaseValidationError as exc:
        return _result(False, exc.code, f"Refusing invalid lease: {exc}.")
    except RuntimeError as exc:
        return _result(False, "inspection_failed", str(exc))

    command = [
        IP_COMMAND,
        "-4",
        "address",
        "replace",
        str(lease.address),
        "dev",
        VPN_INTERFACE,
        "valid_lft",
        str(lease.lifetime_seconds),
        "preferred_lft",
        str(lease.lifetime_seconds),
    ]
    result = runner(command)
    if result.returncode != 0:
        return _result(False, "address_apply_failed", result.stderr.strip() or "Could not apply the VPN adapter address.")
    return _result(
        True,
        "address_applied",
        f"Applied {lease.address} to {VPN_INTERFACE}; no explicit routes or DNS were configured.",
        address=str(lease.address),
        lifetime_seconds=lease.lifetime_seconds,
    )


def main() -> int:
    result = handle_dhclient_event()
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
