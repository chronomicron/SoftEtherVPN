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


def format_vpn_status_detail(
    vpn_detail: str,
    dhcp_status: object = "not_managed",
    dhcp_interface: object = None,
    dhcp_address: object = None,
    dhcp_detail: object = "",
    route_status: object = "not_managed",
    dns_status: object = "not_managed",
    firewall_status: object = "not_managed",
) -> str:
    """Explain VPN path and firewall state without implying boot protection."""
    phase = str(dhcp_status)
    if phase == "active":
        interface = str(dhcp_interface or "VPN adapter")
        address = str(dhcp_address or "address unknown")
        routes = "IPv4 system traffic is routed through the VPN." if str(route_status) == "active" else "IPv4 routes are not verified."
        dns = "DNS is using the VPN link." if str(dns_status) == "active" else "VPN DNS is not verified."
        suffix = f" Tunnel address {address} on {interface}. {routes} {dns} IPv6 routing is not managed."
    elif phase == "guarded":
        reason = str(dhcp_detail or "Previous Sentry network settings remain installed.")
        suffix = f" VPN route/DNS guard is retained. {reason} IPv6 routing is not managed."
    elif phase in {"failed", "recovery_failed"}:
        reason = str(dhcp_detail or "No additional details were returned.")
        suffix = f" Tunnel or network setup failed: {reason}"
    elif phase == "not_managed":
        reason = str(dhcp_detail or "")
        suffix = f" {reason}" if reason else " DHCP address setup is not managed here."
    elif phase == "idle":
        reason = str(dhcp_detail or "")
        suffix = f" DHCP is idle. {reason}" if reason else " DHCP is idle."
    else:
        suffix = f" DHCP status: {phase}."
    firewall = (
        " The Sentry connected-state firewall is active, but boot-time lockdown is not managed."
        if str(firewall_status) == "active"
        else " No Sentry firewall is active; direct traffic may leave outside the VPN."
        if str(firewall_status) in {"inactive", "not_managed"}
        else " Firewall status is unknown."
    )
    return f"{vpn_detail}{suffix}{firewall}"


def format_tray_status(
    vpn_status: object,
    server_ip: object = None,
    route_status: object = "not_managed",
    dns_status: object = "not_managed",
    firewall_status: object = "not_managed",
) -> str:
    """Summarize separately observed VPN, routing, DNS, and firewall state."""
    vpn = str(vpn_status).replace("_", " ").title()
    server = str(server_ip or "").strip()
    route = {
        "active": "IPv4 routed",
        "guarded": "IPv4 guarded",
        "failed": "IPv4 route failed",
    }.get(str(route_status), "IPv4 route unknown")
    dns = {
        "active": "DNS configured",
        "guarded": "DNS guarded",
        "failed": "DNS setup failed",
    }.get(str(dns_status), "DNS unknown")
    firewall = {
        "active": "Firewall active",
        "locked": "Firewall locked",
        "inactive": "Firewall inactive",
        "not_managed": "Firewall not managed",
        "unknown": "Firewall unknown",
    }.get(str(firewall_status), "Firewall unknown")
    server_detail = f" · {server}" if server else ""
    return f"VPN {vpn}{server_detail} · {route} · {dns} · {firewall}"
