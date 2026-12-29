"""Pure display formatting helpers for the Linux client GUI."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QCoreApplication


def _tr(source: str) -> str:
    return QCoreApplication.translate("", source)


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
        return _tr("Never")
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
        routes = _tr("IPv4 system traffic is routed through the VPN.") if str(route_status) == "active" else _tr("IPv4 routes are not verified.")
        dns = _tr("DNS is using the VPN link.") if str(dns_status) == "active" else _tr("VPN DNS is not verified.")
        suffix = _tr(" Tunnel address {address} on {interface}. {routes} {dns} IPv6 routing is not managed.").format(address=address, interface=interface, routes=routes, dns=dns)
    elif phase == "guarded":
        reason = str(dhcp_detail or _tr("Previous Sentry network settings remain installed."))
        suffix = _tr(" VPN route/DNS guard is retained. {reason} IPv6 routing is not managed.").format(reason=reason)
    elif phase in {"failed", "recovery_failed"}:
        reason = str(dhcp_detail or _tr("No additional details were returned."))
        suffix = _tr(" Tunnel or network setup failed: {reason}").format(reason=reason)
    elif phase == "not_managed":
        reason = str(dhcp_detail or "")
        suffix = f" {reason}" if reason else _tr(" DHCP address setup is not managed here.")
    elif phase == "idle":
        reason = str(dhcp_detail or "")
        suffix = _tr(" DHCP is idle. {reason}").format(reason=reason) if reason else _tr(" DHCP is idle.")
    else:
        suffix = _tr(" DHCP status: {phase}.").format(phase=phase)
    firewall = (
        _tr(" The Sentry connected-state firewall is active, but boot-time lockdown is not managed.")
        if str(firewall_status) == "active"
        else _tr(" No Sentry firewall is active; direct traffic may leave outside the VPN.")
        if str(firewall_status) in {"inactive", "not_managed"}
        else _tr(" Firewall status is unknown.")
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
    vpn = {
        "connected": _tr("Connected"),
        "connecting": _tr("Connecting"),
        "disconnected": _tr("Disconnected"),
        "idle": _tr("Idle"),
        "unknown": _tr("Unknown"),
    }.get(str(vpn_status), _tr("Unknown"))
    server = str(server_ip or "").strip()
    route = {
        "active": _tr("IPv4 routed"),
        "guarded": _tr("IPv4 guarded"),
        "failed": _tr("IPv4 route failed"),
    }.get(str(route_status), _tr("IPv4 route unknown"))
    dns = {
        "active": _tr("DNS configured"),
        "guarded": _tr("DNS guarded"),
        "failed": _tr("DNS setup failed"),
    }.get(str(dns_status), _tr("DNS unknown"))
    firewall = {
        "active": _tr("Firewall active"),
        "locked": _tr("Firewall locked"),
        "inactive": _tr("Firewall inactive"),
        "not_managed": _tr("Firewall not managed"),
        "unknown": _tr("Firewall unknown"),
    }.get(str(firewall_status), _tr("Firewall unknown"))
    server_detail = f" · {server}" if server else ""
    return _tr("VPN {vpn}{server} · {route} · {dns} · {firewall}").format(
        vpn=vpn, server=server_detail, route=route, dns=dns, firewall=firewall
    )
