"""Service-owned lifecycle for one SoftEther adapter DHCP lease.

This object composes the packet client, address journal, and lease timer behind
one start, poll, stop, and recovery boundary. The managed Sentry event loop is
the caller. It deliberately does not install routes or configure DNS.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass
import threading
from typing import Protocol

from .dhcp_address import AddressManagerError, DhcpAddressManager
from .dhcp_client import DhcpLeaseGrant
from .dhcp_lifecycle import (
    DhcpLeaseLifecycle,
    LeaseLifecycleError,
    LeaseLifecycleResult,
    LifecycleEvent,
)
from .network_state import interface_mac, network_snapshot
from .network_configurator import NetworkConfiguratorError, SystemNetworkConfigurator

_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


class LeaseLifecyclePort(Protocol):
    """Operations the service owner needs from one lease lifecycle."""

    @property
    def active_grant(self) -> DhcpLeaseGrant | None: ...

    def start(self) -> LeaseLifecycleResult: ...

    def poll(self) -> LeaseLifecycleResult | None: ...

    def stop(self) -> bool: ...

    def seconds_until_action(self) -> float | None: ...


@dataclass(frozen=True)
class DhcpSessionStatus:
    phase: str
    interface: str | None = None
    relay_ip: str | None = None
    address: str | None = None
    lifetime_seconds: int | None = None
    detail: str = ""
    route_status: str = "not_managed"
    dns_status: str = "not_managed"


class DhcpNetworkSession:
    """Own one adapter's lease and exact local address for the service lifetime."""

    def __init__(
        self,
        address_manager: DhcpAddressManager,
        lifecycle_factory: Callable[[str, str], LeaseLifecyclePort] | None = None,
        network_configurator: SystemNetworkConfigurator | None = None,
    ) -> None:
        self.address_manager = address_manager
        self.lifecycle_factory = lifecycle_factory or self._make_lifecycle
        self.network_configurator = network_configurator
        self.lifecycle: LeaseLifecyclePort | None = None
        self.interface: str | None = None
        self.relay_ip: str | None = None
        self._status = DhcpSessionStatus("not_ready", detail="Sentry recovery has not run.")
        self._recovered = False
        self._cleanup_phase: str | None = None
        self._cleanup_detail = ""
        self._configured_lease: tuple[str, str | None, tuple[str, ...]] | None = None
        self._lock = threading.RLock()

    @property
    def status(self) -> DhcpSessionStatus:
        with self._lock:
            return self._status

    def seconds_until_action(self) -> float | None:
        """Expose the next timer deadline to the owning service loop."""
        with self._lock:
            if self.lifecycle is None:
                return None
            return self.lifecycle.seconds_until_action()

    def recover(self) -> DhcpSessionStatus:
        """Remove a journaled address after a service restart before reuse."""
        with self._lock:
            try:
                recovered = self.address_manager.recover()
            except AddressManagerError as exc:
                self._status = DhcpSessionStatus(
                    "recovery_failed",
                    detail=f"Could not recover the previous DHCP address: {exc}",
                )
                return self._status
            self._recovered = True
            if self.network_configurator is not None and self.network_configurator.guarded:
                self._status = DhcpSessionStatus(
                    "guarded",
                    detail=(
                        "Previous VPN route or DNS settings remain installed after Sentry restart. "
                        "They are being retained to avoid direct-network fallback. Use Disconnect to restore them."
                    ),
                    route_status="guarded",
                    dns_status="guarded",
                )
                return self._status
            detail = (
                "Removed the previous journaled VPN address during Sentry startup."
                if recovered
                else ""
            )
            self._status = DhcpSessionStatus("idle", detail=detail)
            return self._status

    def report_start_failure(self, detail: str) -> DhcpSessionStatus:
        """Retain a pre-DHCP setup failure in Sentry status for the GUI."""
        with self._lock:
            if self.lifecycle is not None or not self._recovered:
                return self._status
            self._status = DhcpSessionStatus("failed", detail=detail)
            return self._status

    def start(self, interface: str, relay_ip: str) -> DhcpSessionStatus:
        """Acquire and apply one validated address on the selected VPN adapter."""
        with self._lock:
            if not self._recovered:
                return self._status
            if self.network_configurator is not None and self.network_configurator.guarded:
                return DhcpSessionStatus(
                    "guarded", interface, str(relay_ip),
                    detail="Previous VPN route or DNS settings remain installed. Disconnect to restore them.",
                    route_status="guarded", dns_status="guarded",
                )
            if not isinstance(interface, str) or _INTERFACE_RE.fullmatch(interface) is None:
                return DhcpSessionStatus("failed", detail="Invalid VPN adapter name.")
            try:
                relay = ipaddress.IPv4Address(relay_ip)
                if relay.is_unspecified or relay.is_multicast or relay.is_loopback or relay.is_link_local:
                    raise ValueError("relay address is not usable unicast")
            except (ipaddress.AddressValueError, TypeError, ValueError):
                return DhcpSessionStatus("failed", detail="Invalid VPN relay IPv4 address.")
            if self.lifecycle is not None:
                return DhcpSessionStatus(
                    "busy",
                    self.interface,
                    self.relay_ip,
                    self._status.address,
                    self._status.lifetime_seconds,
                    "A DHCP lease is already active on the Sentry-managed adapter.",
                )
            try:
                lifecycle = self.lifecycle_factory(interface, str(relay))
                self.interface = interface
                self.relay_ip = str(relay)
                result = lifecycle.start()
            except (LeaseLifecycleError, OSError, ValueError) as exc:
                self._begin_local_cleanup("failed", f"DHCP address setup failed: {exc}")
                return self._status
            self.lifecycle = lifecycle
            self.interface = interface
            self.relay_ip = str(relay)
            grant = lifecycle.active_grant
            self._status = self._status_from_result(
                "active",
                interface,
                str(relay),
                result,
                grant.lease.lifetime_seconds if grant is not None else None,
            )
            if self.network_configurator is not None:
                if grant is None:
                    return self._fail_configured_session(lifecycle, "DHCP returned no active lease details.")
                try:
                    self.network_configurator.apply(
                        relay_ip=str(relay),
                        interface=interface,
                        subnet=str(grant.lease.address.network),
                        gateway=str(grant.default_gateway) if grant.default_gateway else None,
                        dns_servers=tuple(str(item) for item in grant.dns_servers),
                    )
                except NetworkConfiguratorError as exc:
                    return self._fail_configured_session(lifecycle, str(exc))
                self._status = DhcpSessionStatus(
                    "active", interface, str(relay), str(grant.lease.address),
                    grant.lease.lifetime_seconds,
                    "VPN IPv4 routes and per-link DNS are configured. IPv6 routing is not managed.",
                    "active", "active",
                )
                self._configured_lease = (
                    str(grant.lease.address),
                    str(grant.default_gateway) if grant.default_gateway else None,
                    tuple(str(item) for item in grant.dns_servers),
                )
            return self._status

    def poll(self) -> DhcpSessionStatus:
        """Advance renewal, rebind, or expiry from the Sentry service loop."""
        with self._lock:
            lifecycle = self.lifecycle
            if self._status.phase == "cleanup_pending":
                return self._retry_local_cleanup()
            if lifecycle is None:
                return self._status
            try:
                result = lifecycle.poll()
            except (LeaseLifecycleError, AddressManagerError, OSError) as exc:
                self._begin_local_cleanup("failed", f"DHCP lifecycle failed: {exc}")
                return self._status
            if result is None:
                return self._status
            if result.event in {LifecycleEvent.EXPIRED, LifecycleEvent.REJECTED}:
                self.lifecycle = None
                self.interface = None
                self.relay_ip = None
                guarded = self.network_configurator is not None and self.network_configurator.guarded
                self._status = DhcpSessionStatus(
                    "guarded" if guarded else "idle",
                    address=result.address,
                    detail=(
                        "DHCP lease expired or was rejected. VPN route/DNS guard remains installed; "
                        "use Disconnect to restore it."
                        if guarded else result.detail or result.event.value
                    ),
                    route_status="guarded" if guarded else "not_managed",
                    dns_status="guarded" if guarded else "not_managed",
                )
            else:
                grant = lifecycle.active_grant
                if self.network_configurator is not None and grant is not None:
                    renewed_config = (
                        str(grant.lease.address),
                        str(grant.default_gateway) if grant.default_gateway else None,
                        tuple(str(item) for item in grant.dns_servers),
                    )
                    if self._configured_lease is not None and renewed_config != self._configured_lease:
                        self._begin_local_cleanup(
                            "failed",
                            "DHCP renewal changed the VPN address, gateway, or DNS options. "
                            "The IPv4 route/DNS guard is retained until Disconnect.",
                        )
                        return self._status
                self._status = self._status_from_result(
                    "active",
                    self.interface,
                    self.relay_ip,
                    result,
                    grant.lease.lifetime_seconds if grant is not None else None,
                )
                if self.network_configurator is not None:
                    self._status = DhcpSessionStatus(
                        self._status.phase, self._status.interface, self._status.relay_ip,
                        self._status.address, self._status.lifetime_seconds,
                        self._status.detail, "active", "active",
                    )
            return self._status

    def stop(self) -> DhcpSessionStatus:
        """Release remotely when possible and always remove the owned address."""
        with self._lock:
            if (
                self._status.phase == "idle"
                and self._status.route_status == "restored"
                and self._status.dns_status == "restored"
            ):
                return self._status
            if self._status.phase == "cleanup_pending":
                self._cleanup_phase = "idle"
                self._cleanup_detail = "DHCP cleanup completed; the journaled adapter address was removed."
                cleaned = self._retry_local_cleanup()
                if cleaned.phase in {"idle", "failed", "vpn_lost", "guarded"}:
                    return self._release_network_configuration()
                return cleaned
            lifecycle = self.lifecycle
            if lifecycle is None:
                try:
                    self.address_manager.recover()
                except AddressManagerError as exc:
                    self._status = DhcpSessionStatus(
                        "cleanup_pending",
                        self.interface,
                        self.relay_ip,
                        self._status.address,
                        self._status.lifetime_seconds,
                        f"Journaled VPN address cleanup needs attention: {exc}",
                        self._status.route_status,
                        self._status.dns_status,
                    )
                    return self._status
                self._status = DhcpSessionStatus(
                    "idle", detail="No active DHCP lease was present."
                )
                return self._release_network_configuration()
            try:
                stopped = lifecycle.stop()
            except (LeaseLifecycleError, AddressManagerError, OSError) as exc:
                self._begin_local_cleanup("failed", f"DHCP cleanup failed: {exc}")
                return self._status
            self.lifecycle = None
            self._configured_lease = None
            self.interface = None
            self.relay_ip = None
            status = DhcpSessionStatus(
                "idle", detail="DHCP lease released and the journaled adapter address was removed."
                if stopped
                else "No active DHCP lease was present."
            )
            self._status = status
            return self._release_network_configuration()

    def vpn_lost(self) -> DhcpSessionStatus:
        """Remove the owned address locally after SoftEther reports tunnel loss.

        Remote DHCPRELEASE is deliberately skipped because the tunnel is no
        longer available. The exact address journal remains the authority for
        local cleanup, and failures are retried by the service poll loop.
        """
        with self._lock:
            if self._status.phase == "cleanup_pending":
                self._cleanup_phase = "vpn_lost"
                self._cleanup_detail = (
                    "SoftEther VPN session was lost; the journaled adapter address was removed."
                )
                return self._retry_local_cleanup()
            if self.lifecycle is None:
                return self._status
            self._begin_local_cleanup(
                "vpn_lost",
                "SoftEther VPN session was lost; the journaled adapter address was removed.",
            )
            return self._status

    def shutdown_preserving_guard(self) -> DhcpSessionStatus:
        """Stop DHCP/address ownership while retaining route/DNS journals.

        A systemd Sentry restart is not a user's request to restore ordinary
        networking. Keep the IPv4 route/DNS guard durable across that boundary.
        """
        with self._lock:
            lifecycle = self.lifecycle
            if lifecycle is not None:
                try:
                    lifecycle.stop()
                except (LeaseLifecycleError, AddressManagerError, OSError) as exc:
                    self.lifecycle = None
                    self._status = DhcpSessionStatus(
                        "cleanup_pending", self.interface, self.relay_ip,
                        self._status.address, self._status.lifetime_seconds,
                        f"Sentry is stopping; DHCP/address cleanup needs attention: {exc}",
                        "guarded", "guarded",
                    )
                    return self._status
            self.lifecycle = None
            try:
                self.address_manager.recover()
            except AddressManagerError as exc:
                self._status = DhcpSessionStatus(
                    "cleanup_pending", self.interface, self.relay_ip,
                    self._status.address, self._status.lifetime_seconds,
                    f"Sentry is stopping; journaled VPN address cleanup needs attention: {exc}",
                    "guarded", "guarded",
                )
                return self._status
            guarded = self.network_configurator is not None and self.network_configurator.guarded
            self._configured_lease = None
            self.interface = None
            self.relay_ip = None
            self._status = DhcpSessionStatus(
                "guarded" if guarded else "idle",
                detail=(
                    "Sentry stopped; the route/DNS guard remains journaled for the next Sentry start."
                    if guarded else "Sentry stopped with no route/DNS guard to retain."
                ),
                route_status="guarded" if guarded else "not_managed",
                dns_status="guarded" if guarded else "not_managed",
            )
            return self._status

    def _begin_local_cleanup(self, phase: str, detail: str) -> None:
        self.lifecycle = None
        self._configured_lease = None
        self._cleanup_phase = phase
        self._cleanup_detail = detail
        self._retry_local_cleanup()

    def _retry_local_cleanup(self) -> DhcpSessionStatus:
        """Retry removal from the durable journal without contacting the relay."""
        try:
            self.address_manager.recover()
        except AddressManagerError as exc:
            self._status = DhcpSessionStatus(
                "cleanup_pending",
                self.interface,
                self.relay_ip,
                self._status.address,
                self._status.lifetime_seconds,
                f"{self._cleanup_detail} Local address cleanup still needs attention: {exc}",
            )
            return self._status

        phase = self._cleanup_phase or "failed"
        detail = self._cleanup_detail
        if phase == "vpn_lost":
            detail = "SoftEther VPN session was lost; the journaled adapter address was removed."
        elif phase == "failed":
            detail = f"{detail} Local address cleanup completed."
        self.interface = None
        self.relay_ip = None
        self._cleanup_phase = None
        self._cleanup_detail = ""
        configurator = self.network_configurator
        guarded = configurator is not None and configurator.guarded
        route_status = "guarded" if guarded else "not_managed"
        if configurator is not None and guarded and phase == "vpn_lost":
            try:
                if not configurator.routes_present():
                    route_status = "unknown"
                    detail = (
                        "SoftEther VPN session was lost; the journaled adapter address was removed. "
                        "Sentry's route journal remains, but the VPN routes are not all present. "
                        "Direct traffic may use the underlay unless the Sentry firewall is active. "
                        "Use Disconnect to restore network settings."
                    )
            except NetworkConfiguratorError as exc:
                route_status = "unknown"
                detail = (
                    "SoftEther VPN session was lost; the journaled adapter address was removed. "
                    f"Sentry could not verify the VPN route guard: {exc} "
                    "Direct traffic may use the underlay unless the Sentry firewall is active. "
                    "Use Disconnect to restore network settings."
                )
        elif guarded:
            detail = f"{detail} VPN route/DNS guard remains journaled; use Disconnect to restore it."
        self._status = DhcpSessionStatus(
            "guarded" if guarded else phase,
            detail=detail,
            route_status=route_status,
            dns_status="guarded" if guarded else "not_managed",
        )
        return self._status

    def _fail_configured_session(
        self, lifecycle: LeaseLifecyclePort, detail: str
    ) -> DhcpSessionStatus:
        """Release the lease after a route/DNS setup error and retain any guard."""
        try:
            lifecycle.stop()
            self.address_manager.recover()
        except (LeaseLifecycleError, AddressManagerError, OSError) as cleanup_error:
            detail = f"{detail} DHCP/address cleanup also needs attention: {cleanup_error}"
        self.lifecycle = None
        guarded = self.network_configurator is not None and self.network_configurator.guarded
        self._status = DhcpSessionStatus(
            "guarded" if guarded else "failed",
            self.interface,
            self.relay_ip,
            detail=detail + (" Route/DNS guard remains installed; use Disconnect to restore it." if guarded else ""),
            route_status="guarded" if guarded else "failed",
            dns_status="guarded" if guarded else "failed",
        )
        return self._status

    def _release_network_configuration(self) -> DhcpSessionStatus:
        if self.network_configurator is None:
            return self._status
        try:
            self.network_configurator.release()
        except NetworkConfiguratorError as exc:
            self._status = DhcpSessionStatus(
                "cleanup_pending", detail=f"VPN route/DNS cleanup needs attention: {exc}",
                route_status="guarded", dns_status="guarded",
            )
            return self._status
        route_dns_detail = "VPN DNS and Sentry-owned routes were restored."
        cleanup_detail = self._status.detail
        if cleanup_detail:
            route_dns_detail = f"{cleanup_detail} {route_dns_detail}"
        self._status = DhcpSessionStatus(
            "idle", detail=route_dns_detail,
            route_status="restored", dns_status="restored",
        )
        return self._status

    def _make_lifecycle(self, interface: str, relay_ip: str) -> DhcpLeaseLifecycle:
        from .dhcp_client import DhcpClient

        client_mac = interface_mac(interface)
        client = DhcpClient(
            interface,
            client_mac,
            lambda: network_snapshot(
                interface,
                ignore_sentry_tunnel_routes=self.network_configurator is not None,
            ),
        )
        return DhcpLeaseLifecycle(client, self.address_manager, interface, relay_ip)

    @staticmethod
    def _status_from_result(
        phase: str,
        interface: str | None,
        relay_ip: str | None,
        result: LeaseLifecycleResult,
        lifetime_seconds: int | None = None,
    ) -> DhcpSessionStatus:
        grant_address = result.address
        return DhcpSessionStatus(
            phase,
            interface,
            relay_ip,
            grant_address,
            lifetime_seconds,
            result.detail or result.event.value,
        )
