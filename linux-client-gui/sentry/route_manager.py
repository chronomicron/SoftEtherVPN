"""Journaled, service-owned IPv4 route application for the VPN tunnel.

Routes are added with a dedicated protocol number and are never replaced.
Recovery removes only journaled routes that still carry Sentry's marker.
This module does not configure DNS, IPv6, or firewall policy.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .route_plan import (
    IPv4TunnelRoutePlan,
    RoutePlanError,
    RouteSpec,
    parse_underlay_route_get,
    plan_ipv4_tunnel_routes,
)

IP_COMMAND = "/usr/sbin/ip"
SENTRY_ROUTE_PROTOCOL = 200
ROUTE_VERIFY_TARGET = "1.1.1.1"
JOURNAL_VERSION = 1
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_TUNNEL_DESTINATIONS = {
    ipaddress.IPv4Network("0.0.0.0/1"),
    ipaddress.IPv4Network("128.0.0.0/1"),
}


class RouteManagerError(RuntimeError):
    """A route operation failed or an existing route could not be owned safely."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RouteJournal:
    path: Path

    def load(self) -> tuple[RouteSpec, ...] | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise RouteManagerError("route_journal_read_failed", f"Could not read route journal: {exc}") from exc
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != JOURNAL_VERSION:
                raise ValueError("unsupported journal format")
            routes = data.get("routes")
            if not isinstance(routes, list) or len(routes) != 3:
                raise ValueError("journal must contain exactly three routes")
            parsed = tuple(_route_from_json(route) for route in routes)
            if parsed[0].destination.prefixlen != 32 or {
                parsed[1].destination,
                parsed[2].destination,
            } != _TUNNEL_DESTINATIONS:
                raise ValueError("journal route order or destinations are invalid")
            return parsed
        except (TypeError, ValueError, ipaddress.AddressValueError) as exc:
            raise RouteManagerError("route_journal_invalid", f"Route journal is invalid: {exc}") from exc

    def save(self, routes: Sequence[RouteSpec]) -> None:
        parent = self.path.parent
        temp_path: Path | None = None
        data = {
            "version": JOURNAL_VERSION,
            "routes": [_route_to_json(route) for route in routes],
        }
        try:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=parent,
                prefix=f".{self.path.name}.", delete=False,
            ) as journal_file:
                temp_path = Path(journal_file.name)
                os.fchmod(journal_file.fileno(), 0o600)
                json.dump(data, journal_file, sort_keys=True, separators=(",", ":"))
                journal_file.write("\n")
                journal_file.flush()
                os.fsync(journal_file.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
            directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as exc:
            raise RouteManagerError("route_journal_write_failed", f"Could not persist route journal: {exc}") from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def clear(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
            directory_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as exc:
            raise RouteManagerError("route_journal_clear_failed", f"Could not clear route journal: {exc}") from exc


def _route_to_json(route: RouteSpec) -> dict[str, object]:
    return {
        "destination": str(route.destination),
        "gateway": str(route.gateway) if route.gateway is not None else None,
        "interface": route.interface,
    }


def _route_from_json(value: object) -> RouteSpec:
    if not isinstance(value, dict):
        raise ValueError("route entry is not an object")
    destination_text = value.get("destination")
    gateway_text = value.get("gateway")
    interface = value.get("interface")
    if not isinstance(destination_text, str) or not isinstance(interface, str):
        raise ValueError("route entry fields are invalid")
    if gateway_text is not None and not isinstance(gateway_text, str):
        raise ValueError("route gateway is invalid")
    if _INTERFACE_RE.fullmatch(interface) is None:
        raise ValueError("route interface failed validation")
    destination = ipaddress.IPv4Network(destination_text, strict=True)
    gateway = None if gateway_text is None else ipaddress.IPv4Address(gateway_text)
    if gateway is not None and (
        gateway.is_unspecified or gateway.is_multicast or gateway.is_loopback or gateway.is_link_local
    ):
        raise ValueError("route gateway is not usable unicast")
    if destination.prefixlen != 32 and destination not in _TUNNEL_DESTINATIONS:
        raise ValueError("route destination is unsupported")
    return RouteSpec(destination, gateway, interface)


def _default_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


class IPv4RouteManager:
    """Apply and remove the exact IPv4 routes recorded in a root-owned journal."""

    def __init__(
        self,
        journal: RouteJournal,
        *,
        runner: Callable[[Sequence[str]], Any] = _default_runner,
        ip_command: str = IP_COMMAND,
    ) -> None:
        self.journal = journal
        self.runner = runner
        self.ip_command = ip_command

    def apply_for_tunnel(
        self,
        *,
        relay_ip: str,
        tunnel_gateway: str,
        tunnel_interface: str,
        tunnel_subnet: str,
    ) -> IPv4TunnelRoutePlan:
        underlay = self._capture_underlay(relay_ip)
        try:
            plan = plan_ipv4_tunnel_routes(
                relay_ip=relay_ip,
                underlay_gateway=(str(underlay.gateway) if underlay.gateway is not None else None),
                underlay_interface=underlay.interface,
                tunnel_gateway=tunnel_gateway,
                tunnel_interface=tunnel_interface,
                tunnel_subnet=tunnel_subnet,
            )
        except RoutePlanError as exc:
            raise RouteManagerError("route_plan_invalid", str(exc)) from exc
        self.apply_plan(plan)
        return plan

    def apply_plan(self, plan: IPv4TunnelRoutePlan) -> None:
        if self.journal.load() is not None:
            raise RouteManagerError(
                "route_journal_busy", "An earlier Sentry route journal must be recovered first."
            )
        for route in plan.apply_order:
            self._require_route_absent(route)
        # The complete rollback set is durable before the first route is added.
        self.journal.save(plan.apply_order)
        try:
            for route in plan.apply_order:
                self._run(self._add_command(route), "route_apply_failed")
                if not self._route_is_owned(route):
                    raise RouteManagerError(
                        "route_verify_failed", f"Sentry route {route.destination} did not verify."
                    )
            self.verify_active_paths(plan)
        except (RouteManagerError, OSError, subprocess.TimeoutExpired) as exc:
            try:
                self.recover()
            except RouteManagerError as rollback_error:
                raise RouteManagerError(
                    "route_rollback_failed", f"{exc}; rollback still needs attention: {rollback_error}"
                ) from exc
            if isinstance(exc, RouteManagerError):
                raise
            raise RouteManagerError("route_apply_failed", f"Could not apply VPN routes: {exc}") from exc

    def verify_active_paths(self, plan: IPv4TunnelRoutePlan) -> None:
        """Check that route lookup selects the underlay for the relay and VPN for public IPv4."""
        relay_ip = str(plan.relay_route.destination.network_address)
        relay_path = self._lookup(relay_ip)
        if relay_path.interface != plan.relay_route.interface or relay_path.gateway != plan.relay_route.gateway:
            raise RouteManagerError(
                "route_path_verify_failed",
                f"VPN relay path resolves to {relay_path.interface} via {relay_path.gateway or 'on-link'}, "
                f"expected {plan.relay_route.interface} via {plan.relay_route.gateway or 'on-link'}.",
            )

        public_ip = next(
            candidate
            for candidate in (ROUTE_VERIFY_TARGET, "8.8.8.8", "9.9.9.9")
            if candidate != relay_ip
        )
        public_path = self._lookup(public_ip)
        tunnel_route = plan.tunnel_routes[0]
        if public_path.interface != tunnel_route.interface or public_path.gateway != tunnel_route.gateway:
            raise RouteManagerError(
                "route_path_verify_failed",
                f"Public IPv4 route lookup for {public_ip} resolves to {public_path.interface} "
                f"via {public_path.gateway or 'on-link'}, expected VPN interface "
                f"{tunnel_route.interface} via {tunnel_route.gateway}.",
            )

    def journaled_routes_present(self) -> bool:
        """Verify every route in the durable guard journal is live and owned."""
        routes = self.journal.load()
        if routes is None:
            return False
        return all(self._route_is_owned(route) for route in routes)

    def _lookup(self, address: str):
        result = self._run(
            [self.ip_command, "-j", "-4", "route", "get", address],
            "route_path_verify_failed",
        )
        try:
            return parse_underlay_route_get(result.stdout)
        except RoutePlanError as exc:
            raise RouteManagerError("route_path_verify_failed", str(exc)) from exc

    def recover(self) -> bool:
        routes = self.journal.load()
        if routes is None:
            return False
        for route in reversed(routes):
            if not self._route_is_owned(route):
                if self._route_exists(route.destination):
                    raise RouteManagerError(
                        "route_ownership_lost",
                        f"Route {route.destination} exists but no longer matches Sentry's journal. It was left unchanged.",
                    )
                continue
            self._run(self._delete_command(route), "route_remove_failed")
            if self._route_is_owned(route):
                raise RouteManagerError(
                    "route_remove_verify_failed", f"Sentry route {route.destination} remains installed."
                )
        self.journal.clear()
        return True

    def _capture_underlay(self, relay_ip: str):
        try:
            relay = ipaddress.IPv4Address(relay_ip)
        except (ipaddress.AddressValueError, TypeError) as exc:
            raise RouteManagerError("invalid_relay", "VPN relay must be IPv4.") from exc
        result = self._run(
            [self.ip_command, "-j", "-4", "route", "get", str(relay)],
            "underlay_route_lookup_failed",
        )
        try:
            return parse_underlay_route_get(result.stdout)
        except RoutePlanError as exc:
            raise RouteManagerError("underlay_route_invalid", str(exc)) from exc

    def _require_route_absent(self, route: RouteSpec) -> None:
        result = self._run(
            [self.ip_command, "-j", "-4", "route", "show", "exact", str(route.destination)],
            "route_inspect_failed",
        )
        try:
            entries = json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as exc:
            raise RouteManagerError("route_inspect_failed", "ip returned invalid route JSON.") from exc
        if not isinstance(entries, list):
            raise RouteManagerError("route_inspect_failed", "ip returned unexpected route data.")
        if entries:
            raise RouteManagerError(
                "route_conflict",
                f"A route for {route.destination} already exists. Sentry did not replace it. "
                f"Inspect it with `ip -4 route show exact {route.destination}` before retrying. "
                "Sentry will not remove it automatically.",
            )

    def _route_is_owned(self, expected: RouteSpec) -> bool:
        entries = self._route_entries(expected.destination)
        return any(_entry_matches_route(entry, expected) for entry in entries)

    def _route_exists(self, destination: ipaddress.IPv4Network) -> bool:
        return bool(self._route_entries(destination))

    def _route_entries(self, destination: ipaddress.IPv4Network) -> list[object]:
        result = self._run(
            [self.ip_command, "-j", "-4", "route", "show", "exact", str(destination)],
            "route_inspect_failed",
        )
        try:
            entries = json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as exc:
            raise RouteManagerError("route_inspect_failed", "ip returned invalid route JSON.") from exc
        if not isinstance(entries, list):
            raise RouteManagerError("route_inspect_failed", "ip returned unexpected route data.")
        return entries

    def _run(self, argv: Sequence[str], code: str) -> Any:
        try:
            result = self.runner(argv)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RouteManagerError(code, f"Could not run ip route operation: {exc}") from exc
        if result.returncode != 0:
            detail = str(result.stderr).strip() or "ip route command failed."
            raise RouteManagerError(code, detail)
        return result

    def _add_command(self, route: RouteSpec) -> list[str]:
        command = [self.ip_command, "-4", "route", "add", str(route.destination)]
        if route.gateway is not None:
            command.extend(("via", str(route.gateway)))
        command.extend(("dev", route.interface, "proto", str(SENTRY_ROUTE_PROTOCOL)))
        return command

    def _delete_command(self, route: RouteSpec) -> list[str]:
        command = [self.ip_command, "-4", "route", "del", str(route.destination)]
        if route.gateway is not None:
            command.extend(("via", str(route.gateway)))
        command.extend(("dev", route.interface, "proto", str(SENTRY_ROUTE_PROTOCOL)))
        return command


def _entry_matches_route(value: object, expected: RouteSpec) -> bool:
    if not isinstance(value, dict):
        return False
    protocol = value.get("protocol", value.get("proto"))
    if str(protocol) != str(SENTRY_ROUTE_PROTOCOL):
        return False
    raw_destination = value.get("dst")
    try:
        destination = ipaddress.IPv4Network(str(raw_destination), strict=False)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError, TypeError):
        return False
    if destination != expected.destination:
        return False
    if value.get("dev") != expected.interface:
        return False
    gateway = value.get("gateway")
    return gateway == (str(expected.gateway) if expected.gateway is not None else None)


__all__ = ["IPv4RouteManager", "RouteJournal", "RouteManagerError"]
