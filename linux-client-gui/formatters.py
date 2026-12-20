"""Pure display formatting helpers for the Linux client GUI."""

from __future__ import annotations

from datetime import datetime


def format_uptime(uptime_ms: int) -> str:
    if uptime_ms <= 0:
        return "—"
    seconds = uptime_ms // 1000
    days, seconds = divmod(seconds, 86_400)
    hours, seconds = divmod(seconds, 3_600)
    minutes = seconds // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return "<1m"


def format_speed(speed_bps: int) -> str:
    if speed_bps <= 0:
        return "—"
    return f"{speed_bps / 1_000_000:.1f} Mb/s"


def format_number(value: int) -> str:
    return f"{value:,}" if value > 0 else "—"


def format_timestamp(value: str | None) -> str:
    if not value:
        return "Never"
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except ValueError:
        return value
