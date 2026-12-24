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


class DhcpNetworkSession:
    """Own one adapter's lease and exact local address for the service lifetime."""

    def __init__(
        self,
        address_manager: DhcpAddressManager,
        lifecycle_factory: Callable[[str, str], LeaseLifecyclePort] | None = None,
    ) -> None:
        self.address_manager = address_manager
        self.lifecycle_factory = lifecycle_factory or self._make_lifecycle
        self.lifecycle: LeaseLifecyclePort | None = None
        self.interface: str | None = None
        self.relay_ip: str | None = None
        self._status = DhcpSessionStatus("not_ready", detail="Sentry recovery has not run.")
        self._recovered = False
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
                result = lifecycle.start()
            except (LeaseLifecycleError, OSError, ValueError) as exc:
                self.lifecycle = None
                self.interface = None
                self.relay_ip = None
                self._status = DhcpSessionStatus("failed", detail=f"DHCP address setup failed: {exc}")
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
            return self._status

    def poll(self) -> DhcpSessionStatus:
        """Advance renewal, rebind, or expiry from the Sentry service loop."""
        with self._lock:
            lifecycle = self.lifecycle
            if lifecycle is None:
                return self._status
            try:
                result = lifecycle.poll()
            except (LeaseLifecycleError, AddressManagerError, OSError) as exc:
                self.lifecycle = None
                self.interface = None
                self.relay_ip = None
                self._status = DhcpSessionStatus("failed", detail=f"DHCP lifecycle failed: {exc}")
                return self._status
            if result is None:
                return self._status
            if result.event in {LifecycleEvent.EXPIRED, LifecycleEvent.REJECTED}:
                self.lifecycle = None
                self.interface = None
                self.relay_ip = None
                self._status = self._status_from_result("idle", None, None, result)
            else:
                grant = lifecycle.active_grant
                self._status = self._status_from_result(
                    "active",
                    self.interface,
                    self.relay_ip,
                    result,
                    grant.lease.lifetime_seconds if grant is not None else None,
                )
            return self._status

    def stop(self) -> DhcpSessionStatus:
        """Release remotely when possible and always remove the owned address."""
        with self._lock:
            lifecycle = self.lifecycle
            if lifecycle is None:
                return self._status
            try:
                stopped = lifecycle.stop()
            except (LeaseLifecycleError, AddressManagerError, OSError) as exc:
                self.lifecycle = None
                self.interface = None
                self.relay_ip = None
                self._status = DhcpSessionStatus("failed", detail=f"DHCP cleanup failed: {exc}")
                return self._status
            self.lifecycle = None
            self.interface = None
            self.relay_ip = None
            self._status = DhcpSessionStatus(
                "idle", detail="DHCP lease released and the journaled adapter address was removed."
                if stopped
                else "No active DHCP lease was present."
            )
            return self._status

    def _make_lifecycle(self, interface: str, relay_ip: str) -> DhcpLeaseLifecycle:
        from .dhcp_client import DhcpClient

        client_mac = interface_mac(interface)
        client = DhcpClient(
            interface,
            client_mac,
            lambda: network_snapshot(interface),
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
