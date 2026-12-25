"""Bound-interface DHCPv4 exchange logic for the future installed Sentry."""

from __future__ import annotations

import ipaddress
import secrets
import socket
import re
import struct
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
from .lease import (
    IPv4Lease,
    LeaseValidationError,
    parse_ipv4_lease,
    validate_default_gateway,
    validate_no_subnet_overlap,
)

DHCP_SERVER = ("255.255.255.255", 67)
DHCP_SERVER_PORT = 67
DHCP_CLIENT_PORT = 68
ETH_P_IP = 0x0800
MAX_DISCOVER_ATTEMPTS = 3
MAX_NAK_RESTARTS = 1
MAX_IGNORED_PACKETS = 64
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


class _IgnoredDhcpFrame(Exception):
    """One non-DHCP Ethernet frame was consumed by the packet transport."""


class DatagramSocket(Protocol):
    def bind(self, address: tuple[object, ...]) -> None: ...

    def settimeout(self, value: float | None) -> None: ...

    def sendto(self, data: bytes, address: tuple[object, ...]) -> int: ...

    def recvfrom(self, buffer_size: int) -> tuple[bytes, tuple[str, int]]: ...

    def close(self) -> None: ...


class DhcpTransport(Protocol):
    def bind(self, address: tuple[str, int]) -> None: ...

    def settimeout(self, value: float | None) -> None: ...

    def sendto(self, data: bytes, address: tuple[str, int]) -> int: ...

    def recvfrom(self, buffer_size: int) -> tuple[bytes, tuple[str, int]]: ...

    def close(self) -> None: ...


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


class _LinuxPacketSocket:
    """Small Ethernet/IPv4/UDP adapter over AF_PACKET on one SoftEther link."""

    def __init__(
        self,
        sender: DatagramSocket,
        receiver: DatagramSocket,
        interface: str,
        client_mac: bytes,
    ) -> None:
        self.sender = sender
        self.receiver = receiver
        self.interface = interface
        self.client_mac = client_mac
        self.frames_seen = 0
        self.last_receive_detail = "no Ethernet frames received"

    def bind(self, _address: tuple[str, int]) -> None:
        # Python converts the tuple protocol to network byte order internally.
        self.sender.bind((self.interface, ETH_P_IP))
        self.receiver.bind((self.interface, ETH_P_IP))

    def settimeout(self, value: float | None) -> None:
        self.receiver.settimeout(value)

    def sendto(self, payload: bytes, address: tuple[str, int]) -> int:
        destination, destination_port = address
        client_ip = ipaddress.IPv4Address(payload[12:16]) if len(payload) >= 16 else None
        source = (client_ip or ipaddress.IPv4Address("0.0.0.0")).packed
        target = ipaddress.IPv4Address(destination).packed
        udp_length = 8 + len(payload)
        udp = struct.pack("!HHHH", DHCP_CLIENT_PORT, destination_port, udp_length, 0) + payload
        total_length = 20 + len(udp)
        header = struct.pack(
            "!BBHHHBBH4s4s",
            0x45,
            0,
            total_length,
            0,
            0x4000,
            64,
            socket.IPPROTO_UDP,
            0,
            source,
            target,
        )
        checksum = _checksum(header)
        ip_datagram = header[:10] + struct.pack("!H", checksum) + header[12:] + udp
        ethernet = b"\xff" * 6 + self.client_mac + struct.pack("!H", ETH_P_IP)
        datagram = ethernet + ip_datagram
        link_address = (self.interface, ETH_P_IP, 0, 0, b"\xff" * 6)
        self.sender.sendto(datagram, link_address)
        return len(payload)

    def recvfrom(self, _buffer_size: int) -> tuple[bytes, tuple[str, int]]:
        raw, _source = self.receiver.recvfrom(DHCP_MAX_PACKET_BYTES + 28)
        self.frames_seen += 1
        if len(raw) < 28 or raw[0] >> 4 != 4:
            self.last_receive_detail = f"ignored short or non-IPv4 packet ({len(raw)} bytes)"
            raise _IgnoredDhcpFrame(self.last_receive_detail)
        header_length = (raw[0] & 0x0F) * 4
        total_length = struct.unpack_from("!H", raw, 2)[0]
        if (
            header_length < 20
            or total_length < header_length + 8
            or total_length > len(raw)
            or raw[9] != socket.IPPROTO_UDP
            or struct.unpack_from("!H", raw, 6)[0] & 0x1FFF
        ):
            self.last_receive_detail = "ignored a malformed, fragmented, or non-UDP IPv4 packet"
            raise _IgnoredDhcpFrame(self.last_receive_detail)
        source_port, target_port, udp_length = struct.unpack_from("!HHH", raw, header_length)
        if source_port != DHCP_SERVER_PORT or target_port != DHCP_CLIENT_PORT:
            self.last_receive_detail = f"ignored UDP ports {source_port}->{target_port}"
            raise _IgnoredDhcpFrame(self.last_receive_detail)
        if udp_length < 8 or header_length + udp_length > total_length:
            self.last_receive_detail = "ignored a malformed UDP length"
            raise _IgnoredDhcpFrame(self.last_receive_detail)
        source_ip = str(ipaddress.IPv4Address(raw[12:16]))
        payload = raw[header_length + 8 : header_length + udp_length]
        self.last_receive_detail = f"accepted DHCP UDP from {source_ip}:67 ({len(payload)} bytes)"
        return payload, (source_ip, source_port)

    def receive_diagnostics(self) -> str:
        return f"AF_PACKET saw {self.frames_seen} frame(s); {self.last_receive_detail}."

    def close(self) -> None:
        self.sender.close()
        if self.receiver is not self.sender:
            self.receiver.close()


class DhcpClientError(RuntimeError):
    """A DHCP exchange failed with a stable, user-reportable reason code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DhcpLeaseGrant:
    lease: IPv4Lease
    server_identifier: ipaddress.IPv4Address
    default_gateway: ipaddress.IPv4Address | None = None
    dns_servers: tuple[ipaddress.IPv4Address, ...] = ()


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

    def _open_socket(self) -> DhcpTransport:
        sender: DatagramSocket | None = None
        receiver: DatagramSocket | None = None
        try:
            if not hasattr(socket, "AF_PACKET"):
                raise DhcpClientError("transport_unsupported", "Linux packet sockets are unavailable.")
            sender = self.socket_factory(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_IP))
            receiver = self.socket_factory(
                socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(ETH_P_IP)
            )
            connection = _LinuxPacketSocket(sender, receiver, self.interface, self.client_mac)
            connection.bind((self.interface, ETH_P_IP))
            connection.settimeout(self.timeout_seconds)
            return connection
        except DhcpClientError:
            if sender is not None:
                sender.close()
            if receiver is not None and receiver is not sender:
                receiver.close()
            raise
        except OSError as exc:
            if sender is not None:
                sender.close()
            if receiver is not None and receiver is not sender:
                receiver.close()
            raise DhcpClientError(
                "transport_failed", f"Could not bind DHCP packet transport to {self.interface}: {exc}"
            ) from exc

    def _send(
        self,
        connection: DhcpTransport,
        packet: bytes,
        destination: tuple[str, int],
    ) -> None:
        try:
            connection.sendto(packet, destination)
        except DhcpClientError:
            raise
        except OSError as exc:
            raise DhcpClientError("transport_failed", f"Could not send DHCP on {self.interface}: {exc}") from exc

    def _receive(
        self,
        connection: DhcpTransport,
        xid: int,
        accepted_types: set[DhcpMessageType],
        *,
        timeout_seconds: float | None = None,
    ) -> DhcpPacket:
        deadline = self.monotonic() + (
            self.timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        ignored_packets = 0
        last_ignored_detail = "no DHCP reply received"
        while True:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                raise DhcpClientError("dhcp_timeout", "No matching DHCP server response arrived in time.")
            try:
                connection.settimeout(remaining)
                raw, source = connection.recvfrom(DHCP_MAX_PACKET_BYTES + 1)
            except _IgnoredDhcpFrame as exc:
                last_ignored_detail = str(exc)
                ignored_packets += 1
                if ignored_packets >= MAX_IGNORED_PACKETS:
                    raise DhcpClientError(
                        "invalid_response", "Too many unrelated Ethernet frames were received."
                    ) from exc
                continue
            except TimeoutError as exc:
                diagnostics = getattr(connection, "receive_diagnostics", None)
                receive_detail = diagnostics() if callable(diagnostics) else ""
                raise DhcpClientError(
                    "dhcp_timeout",
                    "No matching DHCP server response arrived in time. "
                    f"{receive_detail} Last DHCP packet check: {last_ignored_detail}.",
                ) from exc
            except OSError as exc:
                raise DhcpClientError("transport_failed", f"Could not receive DHCP on {self.interface}: {exc}") from exc
            try:
                packet = parse_packet(raw)
            except DhcpPacketError as exc:
                last_ignored_detail = f"malformed DHCP reply ({exc})"
                ignored_packets += 1
                if ignored_packets >= MAX_IGNORED_PACKETS:
                    raise DhcpClientError(
                        "invalid_response", "Too many malformed DHCP replies were received."
                    ) from exc
                continue
            try:
                source_ip = ipaddress.IPv4Address(source[0])
                source_port = source[1]
            except (IndexError, TypeError, ipaddress.AddressValueError):
                source_ip = None
                source_port = None
            if (
                packet.server_identifier is None
                or source_ip != packet.server_identifier
                or source_port != DHCP_SERVER_PORT
            ):
                last_ignored_detail = (
                    f"reply source {source!r} did not match DHCP server identifier "
                    f"{packet.server_identifier} on port {DHCP_SERVER_PORT}"
                )
                ignored_packets += 1
                if ignored_packets >= MAX_IGNORED_PACKETS:
                    raise DhcpClientError(
                        "invalid_response", "Too many DHCP replies had an invalid source."
                    )
                continue
            if matches_client(packet, xid, self.client_mac) and packet.message_type in accepted_types:
                return packet
            last_ignored_detail = (
                f"reply xid={packet.xid:#010x}, client MAC={packet.client_mac.hex(':')}, "
                f"type={packet.message_type.name} did not match xid={xid:#010x}, "
                f"client MAC={self.client_mac.hex(':')}, expected type(s)="
                f"{','.join(item.name for item in sorted(accepted_types))}"
            )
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
            if packet.default_gateway is not None:
                validate_default_gateway(lease, packet.default_gateway)
            for dns_server in packet.dns_servers:
                if (
                    dns_server.is_unspecified
                    or dns_server.is_multicast
                    or dns_server.is_loopback
                    or dns_server.is_link_local
                ):
                    raise LeaseValidationError(
                        "invalid_lease", "DHCP supplied a DNS server that is not usable unicast."
                    )
            validate_no_subnet_overlap(lease, self.network_snapshot())
        except LeaseValidationError as exc:
            raise DhcpClientError("lease_rejected", str(exc)) from exc
        except (OSError, ValueError, TypeError) as exc:
            raise DhcpClientError(
                "network_inspect_failed", f"Could not validate local network state: {exc}"
            ) from exc
        return DhcpLeaseGrant(
            lease,
            packet.server_identifier,
            packet.default_gateway,
            packet.dns_servers,
        )

    @staticmethod
    def _retain_omitted_gateway(
        renewed: DhcpLeaseGrant, previous: DhcpLeaseGrant
    ) -> DhcpLeaseGrant:
        """Keep the known router when a renewal ACK omits option 3."""
        gateway = renewed.default_gateway
        if gateway is None and previous.default_gateway is not None:
            try:
                gateway = validate_default_gateway(renewed.lease, previous.default_gateway)
            except LeaseValidationError as exc:
                raise DhcpClientError("lease_rejected", str(exc)) from exc
        dns_servers = renewed.dns_servers or previous.dns_servers
        return DhcpLeaseGrant(renewed.lease, renewed.server_identifier, gateway, dns_servers)

    def _decline(self, connection: DhcpTransport, xid: int, packet: DhcpPacket) -> None:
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
        connection = self._open_socket()
        try:
            for restart in range(MAX_NAK_RESTARTS + 1):
                xid = self.xid_factory()
                try:
                    return self._acquire_once(connection, relay_ip, xid)
                except DhcpClientError as exc:
                    if exc.code != "dhcp_nak" or restart >= MAX_NAK_RESTARTS:
                        raise
            raise DhcpClientError("dhcp_nak", "DHCP server repeatedly rejected lease configuration.")
        finally:
            connection.close()

    def _acquire_once(
        self, connection: DhcpTransport, relay_ip: str, xid: int
    ) -> DhcpLeaseGrant:
        """Run one DISCOVER/REQUEST sequence with one transaction identifier."""
        discover = build_packet(DhcpMessageType.DISCOVER, xid, self.client_mac)
        rejected = 0
        selected_offer: tuple[DhcpPacket, DhcpLeaseGrant] | None = None
        attempt_timeout = self.timeout_seconds / MAX_DISCOVER_ATTEMPTS
        for _ in range(MAX_DISCOVER_ATTEMPTS):
            self._send(connection, discover, DHCP_SERVER)
            try:
                offer = self._receive(
                    connection,
                    xid,
                    {DhcpMessageType.OFFER, DhcpMessageType.NAK},
                    timeout_seconds=attempt_timeout,
                )
            except DhcpClientError as exc:
                if exc.code == "dhcp_timeout":
                    continue
                raise
            if offer.message_type is DhcpMessageType.NAK:
                raise DhcpClientError("dhcp_nak", "DHCP server rejected the discovery request.")
            try:
                offered_grant = self._validate_packet_lease(offer, relay_ip)
            except DhcpClientError as exc:
                if exc.code != "lease_rejected":
                    raise
                rejected += 1
                continue
            selected_offer = (offer, offered_grant)
            break
        if selected_offer is None:
            if rejected:
                raise DhcpClientError("lease_rejected", "DHCP server offered no valid lease.")
            raise DhcpClientError("dhcp_timeout", "No matching DHCP server response arrived in time.")

        _offer, offered_grant = selected_offer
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

    def inspect_offer(self, relay_ip: str) -> DhcpLeaseGrant:
        """Observe and validate one OFFER without requesting or applying a lease."""
        xid = self.xid_factory()
        connection = self._open_socket()
        try:
            self._send(
                connection,
                build_packet(DhcpMessageType.DISCOVER, xid, self.client_mac),
                DHCP_SERVER,
            )
            offer = self._receive(connection, xid, {DhcpMessageType.OFFER})
            return self._validate_packet_lease(offer, relay_ip)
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
            renewed = self._retain_omitted_gateway(
                self._validate_packet_lease(reply, relay_ip), grant
            )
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
            rebound = self._retain_omitted_gateway(
                self._validate_packet_lease(reply, relay_ip), grant
            )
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
