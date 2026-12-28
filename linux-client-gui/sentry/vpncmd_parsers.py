"""Pure parsers for status text returned by SoftEther's vpncmd utility."""

from __future__ import annotations

import ipaddress
import re
from typing import Literal

ConnectionTextState = Literal["connected", "connecting", "disconnected", "unknown"]

CONNECTING_MARKERS = (
    "trying to connect",
    "connection to vpn server started",
    "negotiating",
    "authenticating user",
    "retrying",
)
DISCONNECTED_MARKERS = ("not connected", "not established", "disconnected")
ESTABLISHED_MARKERS = (
    "connection established",
    "connection is established",
    "connection completed (session established)",
)


def connection_text_state(message: str) -> ConnectionTextState:
    text = message.casefold()
    if any(marker in text for marker in ESTABLISHED_MARKERS):
        return "connected"
    if any(marker in text for marker in CONNECTING_MARKERS):
        return "connecting"
    if any(marker in text for marker in DISCONNECTED_MARKERS):
        return "disconnected"
    return "unknown"


def connection_is_established(message: str) -> bool:
    return connection_text_state(message) == "connected"


def certificate_was_rejected(message: str) -> bool:
    text = message.casefold()
    return "cert" in text and any(word in text for word in ("trust", "verif", "valid"))


def vpncmd_has_table_value(output: str, field_name: str, expected_value: str) -> bool:
    """Match a complete SoftEther Item|Value table cell, case-insensitively."""
    expected = expected_value.strip().casefold()
    field = field_name.strip().casefold()
    if not field or not expected:
        return False
    for line in output.splitlines():
        left, separator, right = line.partition("|")
        if separator and left.strip().casefold() == field and right.strip().casefold() == expected:
            return True
    return False


def vpncmd_table_value(output: str, field_name: str) -> str | None:
    """Return one exact SoftEther Item|Value field when it occurs once."""
    field = field_name.strip().casefold()
    if not field:
        return None
    values = [
        right.strip()
        for line in output.splitlines()
        for left, separator, right in (line.partition("|"),)
        if separator and left.strip().casefold() == field
    ]
    return values[0] if len(values) == 1 and values[0] else None


def vpncmd_active_account_names(output: str) -> tuple[str, ...]:
    """Return SoftEther connection profiles whose AccountList state is active."""
    active_states = {"connected", "connecting", "retrying", "connection to vpn server started"}
    active: list[str] = []
    current_name: str | None = None
    for line in output.splitlines():
        left, separator, right = line.partition("|")
        if not separator:
            continue
        field = left.strip().casefold()
        value = right.strip()
        if field == "vpn connection setting name":
            current_name = value
        elif field == "status" and current_name and value.casefold() in active_states:
            active.append(current_name)
    return tuple(active)


def vpncmd_server_ipv4(output: str) -> str | None:
    """Return the connected VPN server's IPv4 address from AccountStatusGet."""
    value = vpncmd_table_value(output, "Server Name")
    if value is None:
        return None
    host, separator, port = value.partition(":")
    if separator and (not port.isdecimal() or not 1 <= int(port) <= 65535):
        return None
    try:
        return str(ipaddress.IPv4Address(host.strip()))
    except ipaddress.AddressValueError:
        return None


def vpncmd_nic_mac(output: str, nic_name: str) -> bytes | None:
    """Extract the unicast MAC for the requested `NicGetSetting` result."""
    device_name = vpncmd_table_value(output, "Device Name")
    address = vpncmd_table_value(output, "MAC Address")
    if device_name is None or device_name.casefold() != nic_name.strip().casefold():
        return None
    if address is None or re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", address) is None:
        return None
    mac = bytes.fromhex(address.replace(":", ""))
    if mac == b"\0" * 6 or mac[0] & 1:
        return None
    return mac
