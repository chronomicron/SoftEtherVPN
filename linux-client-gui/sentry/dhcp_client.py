"""Bound-interface DHCPv4 exchange logic for the future installed Sentry."""

from __future__ import annotations

import ipaddress
import secrets
import socket
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol

from .dhcp_packet import (
    DHCP_MAX_PACKET_BYTES,
    DhcpMessageType,
    DhcpPacket,
    DhcpPacketError,
    build_packet,
    matches_client,
    parse_packet,
)
from .lease import IPv4Lease, LeaseValidationError, parse_ipv4_lease, validate_no_subnet_overlap

DHCP_SERVER = ("255.255.255.255", 67)
DHCP_SERVER_PORT = 67
DHCP_CLIENT_PORT = 68
MAX_REJECTED_OFFERS = 3
MAX_IGNORED_PACKETS = 64
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


class DatagramSocket(Protocol):
    def setsockopt(self, level: int, option: int, value: int | bytes) -> None: ...

    def bind(self, address: tuple[str, int]) -> None: ...

    def settimeout(self, value: float | None) -> None: ...

    def sendto(self, data: bytes, address: tuple[str, int]) -> int: ...

    def recvfrom(self, buffer_size: int) -> tuple[bytes, tuple[str, int]]: ...

    def close(self) -> None: ...


class DhcpClientError(RuntimeError):
    """A DHCP exchange failed with a stable, user-reportable reason code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DhcpLeaseGrant:
    lease: IPv4Lease
    server_identifier: ipaddress.IPv4Address


class DhcpClient:
    """Run DHCPv4 on exactly one interface without applying OS configuration."""

    def __init__(
        self,
        interface: str,
        client_mac: bytes,
        network_snapshot: Callable[[], Iterable[ipaddress.IPv4Network]],
        *,
        socket_factory: Callable[..., DatagramSocket] = socket.socket,
        xid_factory: Callable[[], int] = lambda: secrets.randbits(32),
        monotonic: Callable[[], float] = time.monotonic,
        timeout_seconds: float = 8.0,
    ) -> None:
        if not _INTERFACE_RE.fullmatch(interface):
            raise ValueError("Invalid DHCP interface name.")
        if len(client_mac) != 6:
            raise ValueError("DHCP client MAC address must contain six bytes.")
        if timeout_seconds <= 0:
            raise ValueError("DHCP timeout must be positive.")
        self.interface = interface
        self.client_mac = client_mac
        self.network_snapshot = network_snapshot
        self.socket_factory = socket_factory
        self.xid_factory = xid_factory
        self.monotonic = monotonic
        self.timeout_seconds = timeout_seconds

    def _open_socket(self) -> DatagramSocket:
        connection: DatagramSocket | None = None
        try:
            connection = self.socket_factory(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            bind_option = getattr(socket, "SO_BINDTODEVICE", None)
            if bind_option is None:
                raise DhcpClientError("transport_unsupported", "SO_BINDTODEVICE is unavailable.")
            connection.setsockopt(socket.SOL_SOCKET, bind_option, self.interface.encode() + b"\0")
            connection.bind(("0.0.0.0", DHCP_CLIENT_PORT))
            connection.settimeout(self.timeout_seconds)
            return connection
        except DhcpClientError:
            if connection is not None:
                connection.close()
            raise
        except OSError as exc:
            if connection is not None:
                connection.close()
            raise DhcpClientError("transport_failed", f"Could not bind DHCP to {self.interface}: {exc}") from exc

    def _send(
        self,
        connection: DatagramSocket,
        packet: bytes,
        destination: tuple[str, int],
    ) -> None:
        try:
            connection.sendto(packet, destination)
        except OSError as exc:
            raise DhcpClientError("transport_failed", f"Could not send DHCP on {self.interface}: {exc}") from exc

    def _receive(
        self,
        connection: DatagramSocket,
        xid: int,
        accepted_types: set[DhcpMessageType],
    ) -> DhcpPacket:
        deadline = self.monotonic() + self.timeout_seconds
        ignored_packets = 0
        while True:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise DhcpClientError("dhcp_timeout", "No matching DHCP server response arrived in time.")
            try:
                connection.settimeout(remaining)
                raw, _source = connection.recvfrom(DHCP_MAX_PACKET_BYTES + 1)
            except socket.timeout as exc:
                raise DhcpClientError("dhcp_timeout", "No matching DHCP server response arrived in time.") from exc
            except OSError as exc:
                raise DhcpClientError("transport_failed", f"Could not receive DHCP on {self.interface}: {exc}") from exc
            try:
                packet = parse_packet(raw)
            except DhcpPacketError:
                ignored_packets += 1
                if ignored_packets >= MAX_IGNORED_PACKETS:
                    raise DhcpClientError(
                        "invalid_response", "Too many malformed DHCP replies were received."
                    )
                continue
            if matches_client(packet, xid, self.client_mac) and packet.message_type in accepted_types:
                return packet
            ignored_packets += 1
            if ignored_packets >= MAX_IGNORED_PACKETS:
                raise DhcpClientError(
                    "invalid_response", "Too many unrelated DHCP replies were received."
                )

    def _validate_packet_lease(
        self, packet: DhcpPacket, relay_ip: str
    ) -> DhcpLeaseGrant:
        if (
            packet.server_identifier is None
            or packet.subnet_mask is None
            or packet.lease_seconds is None
        ):
            raise DhcpClientError("lease_rejected", "DHCP reply omitted required lease fields.")
        try:
            lease = parse_ipv4_lease(
                str(packet.offered_address),
                str(packet.subnet_mask),
                str(packet.lease_seconds),
                relay_ip,
            )
            validate_no_subnet_overlap(lease, self.network_snapshot())
        except LeaseValidationError as exc:
            raise DhcpClientError("lease_rejected", str(exc)) from exc
        except (OSError, ValueError, TypeError) as exc:
            raise DhcpClientError(
                "network_inspect_failed", f"Could not validate local network state: {exc}"
            ) from exc
        return DhcpLeaseGrant(lease, packet.server_identifier)

    def _decline(self, connection: DatagramSocket, xid: int, packet: DhcpPacket) -> None:
        if packet.server_identifier is None or packet.offered_address.is_unspecified:
            return
        decline = build_packet(
            DhcpMessageType.DECLINE,
            xid,
            self.client_mac,
            requested_ip=packet.offered_address,
            server_identifier=packet.server_identifier,
        )
        self._send(connection, decline, DHCP_SERVER)

    def acquire(self, relay_ip: str) -> DhcpLeaseGrant:
        """Discover, select a valid offer, request it, and validate its ACK."""
        xid = self.xid_factory()
        connection = self._open_socket()
        try:
            discover = build_packet(DhcpMessageType.DISCOVER, xid, self.client_mac)
            self._send(connection, discover, DHCP_SERVER)
            rejected = 0
            selected_offer: tuple[DhcpPacket, DhcpLeaseGrant] | None = None
            for _ in range(MAX_REJECTED_OFFERS):
                try:
                    offer = self._receive(
                        connection,
                        xid,
                        {DhcpMessageType.OFFER, DhcpMessageType.NAK},
                    )
                except DhcpClientError as exc:
                    if exc.code == "dhcp_timeout" and rejected:
                        raise DhcpClientError(
                            "lease_rejected", "DHCP server offered no valid lease."
                        ) from exc
                    raise
                if offer.message_type is DhcpMessageType.NAK:
                    raise DhcpClientError("dhcp_nak", "DHCP server rejected the discovery request.")
                try:
                    offered_grant = self._validate_packet_lease(offer, relay_ip)
                except DhcpClientError as exc:
                    if exc.code != "lease_rejected":
                        raise
                    self._decline(connection, xid, offer)
                    rejected += 1
                    continue
                selected_offer = (offer, offered_grant)
                break
            if selected_offer is None:
                raise DhcpClientError("lease_rejected", "No valid DHCP offer was received.")

            offer, offered_grant = selected_offer
            request = build_packet(
                DhcpMessageType.REQUEST,
                xid,
                self.client_mac,
                requested_ip=offered_grant.lease.address.ip,
                server_identifier=offered_grant.server_identifier,
            )
            self._send(connection, request, DHCP_SERVER)
            reply = self._receive(
                connection,
                xid,
                {DhcpMessageType.ACK, DhcpMessageType.NAK},
            )
            if reply.message_type is DhcpMessageType.NAK:
                raise DhcpClientError("dhcp_nak", "DHCP server rejected the requested lease.")
            try:
                grant = self._validate_packet_lease(reply, relay_ip)
            except DhcpClientError as exc:
                if exc.code == "lease_rejected":
                    self._decline(connection, xid, reply)
                raise
            if grant.server_identifier != offered_grant.server_identifier:
                self._decline(connection, xid, reply)
                raise DhcpClientError(
                    "server_changed", "A different DHCP server answered the selected offer."
                )
            if grant.lease.address.ip != offered_grant.lease.address.ip:
                self._decline(connection, xid, reply)
                raise DhcpClientError("lease_rejected", "DHCP ACK changed the offered address.")
            return grant
        finally:
            connection.close()

    def renew(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant:
        """Renew a bound lease directly with its server, without applying it."""
        xid = self.xid_factory()
        connection = self._open_socket()
        try:
            request = build_packet(
                DhcpMessageType.REQUEST,
                xid,
                self.client_mac,
                client_ip=grant.lease.address.ip,
                broadcast=False,
            )
            destination = (str(grant.server_identifier), DHCP_SERVER_PORT)
            self._send(connection, request, destination)
            reply = self._receive(
                connection,
                xid,
                {DhcpMessageType.ACK, DhcpMessageType.NAK},
            )
            if reply.message_type is DhcpMessageType.NAK:
                raise DhcpClientError("dhcp_nak", "DHCP server rejected lease renewal.")
            renewed = self._validate_packet_lease(reply, relay_ip)
            if renewed.server_identifier != grant.server_identifier:
                raise DhcpClientError("server_changed", "A different DHCP server answered renewal.")
            if renewed.lease.address.ip != grant.lease.address.ip:
                self._decline(connection, xid, reply)
                raise DhcpClientError("lease_rejected", "DHCP renewal changed the bound address.")
            return renewed
        finally:
            connection.close()

    def rebind(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant:
        """Rebind an unrenewed lease by broadcasting its current address."""
        xid = self.xid_factory()
        connection = self._open_socket()
        try:
            request = build_packet(
                DhcpMessageType.REQUEST,
                xid,
                self.client_mac,
                client_ip=grant.lease.address.ip,
                broadcast=True,
            )
            self._send(connection, request, DHCP_SERVER)
            reply = self._receive(
                connection,
                xid,
                {DhcpMessageType.ACK, DhcpMessageType.NAK},
            )
            if reply.message_type is DhcpMessageType.NAK:
                raise DhcpClientError("dhcp_nak", "DHCP server rejected lease rebind.")
            rebound = self._validate_packet_lease(reply, relay_ip)
            if rebound.lease.address.ip != grant.lease.address.ip:
                self._decline(connection, xid, reply)
                raise DhcpClientError("lease_rejected", "DHCP rebind changed the bound address.")
            return rebound
        finally:
            connection.close()

    def release(self, grant: DhcpLeaseGrant) -> None:
        """Send a DHCPRELEASE to the server that granted the current lease."""
        xid = self.xid_factory()
        connection = self._open_socket()
        try:
            release = build_packet(
                DhcpMessageType.RELEASE,
                xid,
                self.client_mac,
                server_identifier=grant.server_identifier,
                client_ip=grant.lease.address.ip,
                broadcast=False,
            )
            self._send(
                connection,
                release,
                (str(grant.server_identifier), DHCP_SERVER_PORT),
            )
        finally:
            connection.close()
