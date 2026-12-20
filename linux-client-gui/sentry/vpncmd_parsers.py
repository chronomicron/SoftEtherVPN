"""Pure parsers for status text returned by SoftEther's vpncmd utility."""

from __future__ import annotations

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
