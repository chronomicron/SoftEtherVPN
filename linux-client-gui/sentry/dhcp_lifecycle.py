"""Lease renewal and expiry scheduling for the installed Sentry service.

The service event loop calls ``poll`` when ``seconds_until_action`` reaches
zero. This module does not start threads, sleep, or change routes and DNS.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from .dhcp_address import AddressManagerError, DhcpAddressManager
from .dhcp_client import DhcpClientError, DhcpLeaseGrant

_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_T1_NUMERATOR = 1
_T1_DENOMINATOR = 2
_T2_NUMERATOR = 7
_T2_DENOMINATOR = 8
DEFAULT_RETRY_SECONDS = 60


class LeaseClient(Protocol):
    def acquire(self, relay_ip: str) -> DhcpLeaseGrant: ...

    def renew(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant: ...

    def rebind(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant: ...

    def release(self, grant: DhcpLeaseGrant) -> None: ...


class LifecycleEvent(StrEnum):
    ACQUIRED = "acquired"
    RENEWED = "renewed"
    REBOUND = "rebound"
    RETRY_SCHEDULED = "retry_scheduled"
    REJECTED = "lease_rejected"
    EXPIRED = "expired"


@dataclass(frozen=True)
class LeaseLifecycleResult:
    event: LifecycleEvent
    address: str | None
    retry_in_seconds: int | None = None
    detail: str = ""


class LeaseLifecycleError(RuntimeError):
    """Lease setup or local address ownership could not be completed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class DhcpLeaseLifecycle:
    """Manage a single DHCP lease without owning an event-loop thread.

    The caller must periodically call ``poll`` using the delay returned by
    ``seconds_until_action``. Renewal uses DHCP's default T1 (one half of the
    lease) and T2 (seven eighths); failed exchanges are retried no later than
    T2/expiry. The kernel address lifetime is refreshed only after a valid ACK.
    """

    def __init__(
        self,
        client: LeaseClient,
        address_manager: DhcpAddressManager,
        interface: str,
        relay_ip: str,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        retry_seconds: int = DEFAULT_RETRY_SECONDS,
    ) -> None:
        if _INTERFACE_RE.fullmatch(interface) is None:
            raise ValueError("Invalid VPN adapter name.")
        if not 1 <= retry_seconds <= 300:
            raise ValueError("Lease retry interval must be between 1 and 300 seconds.")
        self.client = client
        self.address_manager = address_manager
        self.interface = interface
        self.relay_ip = relay_ip
        self.monotonic = monotonic
        self.retry_seconds = retry_seconds
        self._grant: DhcpLeaseGrant | None = None
        self._started_at: float | None = None
        self._next_attempt_at: float | None = None

    @property
    def active_grant(self) -> DhcpLeaseGrant | None:
        return self._grant

    @property
    def expires_at(self) -> float | None:
        if self._grant is None or self._started_at is None:
            return None
        return self._started_at + self._grant.lease.lifetime_seconds

    @property
    def renew_at(self) -> float | None:
        if self._grant is None or self._started_at is None:
            return None
        lifetime = self._grant.lease.lifetime_seconds
        return self._started_at + max(1, lifetime * _T1_NUMERATOR // _T1_DENOMINATOR)

    @property
    def rebind_at(self) -> float | None:
        if self._grant is None or self._started_at is None:
            return None
        lifetime = self._grant.lease.lifetime_seconds
        return self._started_at + max(1, lifetime * _T2_NUMERATOR // _T2_DENOMINATOR)

    def seconds_until_action(self) -> float | None:
        """Return the delay until ``poll`` should run, or None when idle."""
        if self._grant is None or self._next_attempt_at is None:
            return None
        return max(0.0, self._next_attempt_at - self.monotonic())

    def start(self) -> LeaseLifecycleResult:
        if self._grant is not None:
            raise LeaseLifecycleError("lease_already_active", "A DHCP lease is already active.")
        try:
            grant = self.client.acquire(self.relay_ip)
        except DhcpClientError as exc:
            raise LeaseLifecycleError(exc.code, str(exc)) from exc
        # Start the lease clock as soon as the ACK has been validated. Time
        # spent configuring the local address still consumes the server lease.
        acquired_at = self.monotonic()

        try:
            self.address_manager.apply(self.interface, grant)
        except AddressManagerError as exc:
            # Undo only the address manager's exact write-ahead record, and
            # relinquish the remote lease if local setup could not complete.
            cleanup_messages: list[str] = []
            try:
                self.address_manager.recover()
            except AddressManagerError as cleanup_error:
                cleanup_messages.append(f"address cleanup failed: {cleanup_error}")
            try:
                self.client.release(grant)
            except DhcpClientError as cleanup_error:
                cleanup_messages.append(f"remote DHCP release failed: {cleanup_error}")
            suffix = f"; {'; '.join(cleanup_messages)}" if cleanup_messages else ""
            raise LeaseLifecycleError(exc.code, f"{exc}{suffix}") from exc

        self._grant = grant
        self._started_at = acquired_at
        self._next_attempt_at = self.renew_at
        return LeaseLifecycleResult(
            LifecycleEvent.ACQUIRED,
            str(grant.lease.address),
            detail=f"Lease acquired for {grant.lease.lifetime_seconds} seconds.",
        )

    def poll(self) -> LeaseLifecycleResult | None:
        """Perform one due renewal/rebind attempt, or clear an expired lease."""
        grant = self._grant
        now = self.monotonic()
        if grant is None or self._started_at is None:
            return None
        expires_at = self.expires_at
        rebind_at = self.rebind_at
        assert expires_at is not None and rebind_at is not None
        if now < (self._next_attempt_at or float("inf")):
            return None
        if now >= expires_at:
            self.address_manager.release()
            address = str(grant.lease.address)
            self._clear_state()
            return LeaseLifecycleResult(
                LifecycleEvent.EXPIRED,
                address,
                detail="DHCP lease expired; the journaled adapter address was removed.",
            )

        is_rebind = now >= rebind_at
        operation = self.client.rebind if is_rebind else self.client.renew
        try:
            renewed = operation(grant, self.relay_ip)
        except DhcpClientError as exc:
            if exc.code in {"dhcp_nak", "lease_rejected", "server_changed"}:
                self.address_manager.release()
                address = str(grant.lease.address)
                self._clear_state()
                return LeaseLifecycleResult(
                    LifecycleEvent.REJECTED,
                    address,
                    detail=f"DHCP server rejected or changed the active lease: {exc}",
                )
            retry_at = min(now + self.retry_seconds, expires_at)
            self._next_attempt_at = retry_at
            return LeaseLifecycleResult(
                LifecycleEvent.RETRY_SCHEDULED,
                str(grant.lease.address),
                max(0, int(retry_at - now)),
                str(exc),
            )

        try:
            self.address_manager.apply(self.interface, renewed)
        except AddressManagerError as exc:
            try:
                self.address_manager.recover()
            finally:
                self._clear_state()
            raise LeaseLifecycleError(exc.code, str(exc)) from exc

        self._grant = renewed
        self._started_at = self.monotonic()
        self._next_attempt_at = self.renew_at
        event = LifecycleEvent.REBOUND if is_rebind else LifecycleEvent.RENEWED
        return LeaseLifecycleResult(
            event,
            str(renewed.lease.address),
            detail=f"Lease {event.value}; lifetime is {renewed.lease.lifetime_seconds} seconds.",
        )

    def stop(self) -> bool:
        """Release remotely when possible and always remove the local address."""
        grant = self._grant
        if grant is None:
            return False
        remote_error: DhcpClientError | None = None
        try:
            self.client.release(grant)
        except DhcpClientError as exc:
            remote_error = exc
        self.address_manager.release()
        self._clear_state()
        if remote_error is not None:
            raise LeaseLifecycleError(remote_error.code, str(remote_error)) from remote_error
        return True

    def _clear_state(self) -> None:
        self._grant = None
        self._started_at = None
        self._next_attempt_at = None
