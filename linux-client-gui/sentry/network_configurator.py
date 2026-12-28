"""Compose journaled VPN route and per-link DNS configuration."""

from __future__ import annotations

from typing import Protocol

from .dns_manager import DnsManagerError, SystemdResolvedManager
from .route_manager import IPv4RouteManager, RouteManagerError


class RouteManagerPort(Protocol):
    def apply_for_tunnel(self, *, relay_ip: str, tunnel_gateway: str,
                         tunnel_interface: str, tunnel_subnet: str) -> object: ...
    def recover(self) -> bool: ...
    @property
    def journal(self): ...


class DnsManagerPort(Protocol):
    def apply(self, interface: str, servers: tuple[str, ...]) -> None: ...
    def recover(self) -> bool: ...
    @property
    def journal(self): ...


class NetworkConfiguratorError(RuntimeError):
    """The route or DNS configuration failed and may need explicit cleanup."""


class SystemNetworkConfigurator:
    """Own exactly one IPv4 tunnel route plan and the VPN link's DNS settings."""

    def __init__(self, routes: IPv4RouteManager, dns: SystemdResolvedManager) -> None:
        self.routes = routes
        self.dns = dns

    @property
    def guarded(self) -> bool:
        """Whether a durable route or DNS journal still owns host settings."""
        return self.routes.journal.load() is not None or self.dns.journal.load() is not None

    def apply(self, *, relay_ip: str, interface: str, subnet: str,
              gateway: str | None, dns_servers: tuple[str, ...]) -> None:
        if gateway is None:
            raise NetworkConfiguratorError("The VPN DHCP lease did not provide a usable IPv4 gateway.")
        if not dns_servers:
            raise NetworkConfiguratorError("The VPN DHCP lease did not provide a DNS server.")
        if self.guarded:
            raise NetworkConfiguratorError(
                "Previous VPN routes or DNS settings remain journaled. Disconnect to restore them first."
            )
        self.routes.apply_for_tunnel(
            relay_ip=relay_ip,
            tunnel_gateway=gateway,
            tunnel_interface=interface,
            tunnel_subnet=subnet,
        )
        try:
            self.dns.apply(interface, dns_servers)
        except DnsManagerError as exc:
            if self.dns.journal.load() is not None:
                raise NetworkConfiguratorError(
                    f"DNS setup failed and its previous state could not be restored ({exc}); "
                    "the IPv4 route guard was retained."
                ) from exc
            try:
                self.routes.recover()
            except RouteManagerError as rollback_error:
                raise NetworkConfiguratorError(
                    f"DNS setup failed ({exc}); route rollback is still required ({rollback_error})."
                ) from exc
            raise NetworkConfiguratorError(f"VPN DNS setup failed: {exc}") from exc

    def release(self) -> None:
        """Restore resolver state before removing tunnel and relay routes."""
        try:
            self.dns.recover()
        except DnsManagerError as exc:
            raise NetworkConfiguratorError(
                f"VPN DNS restore failed; IPv4 route guard was retained: {exc}"
            ) from exc
        try:
            self.routes.recover()
        except RouteManagerError as exc:
            raise NetworkConfiguratorError(f"VPN route cleanup failed: {exc}") from exc

    def routes_present(self) -> bool:
        """Check actual journaled routes, distinct from journal existence."""
        try:
            return self.routes.journaled_routes_present()
        except RouteManagerError as exc:
            raise NetworkConfiguratorError(f"Could not verify journaled VPN routes: {exc}") from exc


__all__ = ["NetworkConfiguratorError", "SystemNetworkConfigurator"]
