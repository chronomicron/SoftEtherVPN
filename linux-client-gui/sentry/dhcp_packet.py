"""Small, strict DHCPv4 packet codec for the Sentry adapter client."""

from __future__ import annotations

import ipaddress
import struct
from dataclasses import dataclass
from enum import IntEnum
from collections.abc import Mapping

BOOTREQUEST = 1
BOOTREPLY = 2
DHCP_COOKIE = b"\x63\x82\x53\x63"
DHCP_MIN_PACKET_BYTES = 300
DHCP_MAX_PACKET_BYTES = 1500
_BOOTP_HEADER = struct.Struct("!BBBBIHH4s4s4s4s16s64s128s")
# A reply can omit subnet/lifetime options (for example a NAK) and need not be
# padded to the 300-byte size used by our outgoing request packets.
DHCP_MIN_REPLY_BYTES = _BOOTP_HEADER.size + len(DHCP_COOKIE) + 3 + 6 + 1

OPTION_PAD = 0
OPTION_SUBNET_MASK = 1
OPTION_ROUTER = 3
OPTION_DNS_SERVER = 6
OPTION_REQUESTED_IP = 50
OPTION_LEASE_TIME = 51
OPTION_MESSAGE_TYPE = 53
OPTION_SERVER_IDENTIFIER = 54
OPTION_PARAMETER_REQUEST_LIST = 55
OPTION_END = 255
ZERO_IP = ipaddress.IPv4Address("0.0.0.0")


class DhcpPacketError(ValueError):
    """A DHCP packet is malformed or outside the supported subset."""


class DhcpMessageType(IntEnum):
    DISCOVER = 1
    OFFER = 2
    REQUEST = 3
    DECLINE = 4
    ACK = 5
    NAK = 6
    RELEASE = 7


@dataclass(frozen=True)
class DhcpPacket:
    xid: int
    client_mac: bytes
    message_type: DhcpMessageType
    offered_address: ipaddress.IPv4Address
    server_identifier: ipaddress.IPv4Address | None
    subnet_mask: ipaddress.IPv4Address | None
    default_gateway: ipaddress.IPv4Address | None
    lease_seconds: int | None
    dns_servers: tuple[ipaddress.IPv4Address, ...]


def _encode_option(code: int, value: bytes) -> bytes:
    if not 1 <= code <= 254 or len(value) > 255:
        raise DhcpPacketError("DHCP option code or value length is out of range.")
    return bytes((code, len(value))) + value


def build_packet(
    message_type: DhcpMessageType,
    xid: int,
    client_mac: bytes,
    *,
    requested_ip: ipaddress.IPv4Address | None = None,
    server_identifier: ipaddress.IPv4Address | None = None,
    client_ip: ipaddress.IPv4Address = ZERO_IP,
    broadcast: bool = True,
) -> bytes:
    """Build a bounded BOOTP request containing only DHCP fields we use."""
    if type(xid) is not int or not 0 <= xid <= 0xFFFFFFFF:
        raise DhcpPacketError("Transaction ID is outside the 32-bit range.")
    if len(client_mac) != 6:
        raise DhcpPacketError("Ethernet client address must contain six bytes.")
    if message_type not in {
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
        DhcpMessageType.DECLINE,
        DhcpMessageType.RELEASE,
    }:
        raise DhcpPacketError("Only client DHCP message types can be encoded.")
    if message_type is DhcpMessageType.DISCOVER and (requested_ip or server_identifier):
        raise DhcpPacketError("DISCOVER cannot carry a requested address or server ID.")
    selecting_request = message_type is DhcpMessageType.REQUEST and (
        requested_ip is not None or server_identifier is not None
    )
    renewing_request = message_type is DhcpMessageType.REQUEST and (
        requested_ip is None and server_identifier is None and client_ip != ipaddress.IPv4Address("0.0.0.0")
    )
    if message_type is DhcpMessageType.REQUEST and not (selecting_request or renewing_request):
        raise DhcpPacketError("REQUEST must be a selecting or a bound-client renewal request.")
    if selecting_request and (requested_ip is None or server_identifier is None):
        raise DhcpPacketError("Selecting REQUEST requires address and server ID options.")
    if message_type is DhcpMessageType.DECLINE and (
        requested_ip is None or server_identifier is None
    ):
        raise DhcpPacketError("DECLINE requires address and server ID options.")
    if message_type is DhcpMessageType.RELEASE and server_identifier is None:
        raise DhcpPacketError("RELEASE requires a server ID option.")
    if message_type is DhcpMessageType.RELEASE and client_ip.is_unspecified:
        raise DhcpPacketError("RELEASE requires the bound client address.")

    flags = 0x8000 if broadcast else 0
    header = _BOOTP_HEADER.pack(
        BOOTREQUEST,
        1,
        6,
        0,
        xid,
        0,
        flags,
        client_ip.packed,
        b"\0" * 4,
        b"\0" * 4,
        b"\0" * 4,
        client_mac + b"\0" * 10,
        b"\0" * 64,
        b"\0" * 128,
    )
    options = bytearray(DHCP_COOKIE)
    options.extend(_encode_option(OPTION_MESSAGE_TYPE, bytes((message_type,))))
    if requested_ip is not None:
        options.extend(_encode_option(OPTION_REQUESTED_IP, requested_ip.packed))
    if server_identifier is not None:
        options.extend(_encode_option(OPTION_SERVER_IDENTIFIER, server_identifier.packed))
    if message_type is DhcpMessageType.DISCOVER or selecting_request:
        options.extend(
            _encode_option(
                OPTION_PARAMETER_REQUEST_LIST,
                bytes((
                    OPTION_SUBNET_MASK,
                    OPTION_ROUTER,
                    OPTION_DNS_SERVER,
                    OPTION_LEASE_TIME,
                    OPTION_SERVER_IDENTIFIER,
                )),
            )
        )
    options.append(OPTION_END)
    packet = header + options
    if len(packet) < DHCP_MIN_PACKET_BYTES:
        packet += b"\0" * (DHCP_MIN_PACKET_BYTES - len(packet))
    return packet


def _parse_options(raw: bytes) -> dict[int, bytes]:
    options: dict[int, bytes] = {}
    offset = 0
    saw_end = False
    while offset < len(raw):
        code = raw[offset]
        offset += 1
        if code == OPTION_PAD:
            continue
        if code == OPTION_END:
            saw_end = True
            break
        if offset >= len(raw):
            raise DhcpPacketError("DHCP option is missing its length byte.")
        length = raw[offset]
        offset += 1
        end = offset + length
        if end > len(raw):
            raise DhcpPacketError("DHCP option value is truncated.")
        if code in options:
            raise DhcpPacketError(f"Duplicate DHCP option {code} is unsupported.")
        options[code] = raw[offset:end]
        offset = end
    if not saw_end:
        raise DhcpPacketError("DHCP option list has no end marker.")
    return options


def parse_packet(data: bytes) -> DhcpPacket:
    """Parse one bounded BOOTP reply; no unknown options are returned."""
    if not DHCP_MIN_REPLY_BYTES <= len(data) <= DHCP_MAX_PACKET_BYTES:
        raise DhcpPacketError("DHCP packet length is outside supported bounds.")
    try:
        fields = _BOOTP_HEADER.unpack_from(data)
    except struct.error as exc:
        raise DhcpPacketError("DHCP fixed header is truncated.") from exc
    op, hardware_type, hardware_length, _, xid = fields[:5]
    if op != BOOTREPLY or hardware_type != 1 or hardware_length != 6:
        raise DhcpPacketError("DHCP reply has unsupported BOOTP hardware fields.")
    if data[_BOOTP_HEADER.size : _BOOTP_HEADER.size + len(DHCP_COOKIE)] != DHCP_COOKIE:
        raise DhcpPacketError("DHCP magic cookie is missing or invalid.")
    options = _parse_options(data[_BOOTP_HEADER.size + len(DHCP_COOKIE) :])

    raw_type = options.get(OPTION_MESSAGE_TYPE)
    if raw_type is None or len(raw_type) != 1:
        raise DhcpPacketError("DHCP message type is missing or malformed.")
    try:
        message_type = DhcpMessageType(raw_type[0])
    except ValueError as exc:
        raise DhcpPacketError("DHCP message type is unsupported.") from exc
    if message_type not in {DhcpMessageType.OFFER, DhcpMessageType.ACK, DhcpMessageType.NAK}:
        raise DhcpPacketError("DHCP server sent a non-reply message type.")

    server_identifier = _option_ipv4(options, OPTION_SERVER_IDENTIFIER, required=True)
    subnet_mask = _option_ipv4(options, OPTION_SUBNET_MASK, required=False)
    routers = _option_ipv4_list(options, OPTION_ROUTER)
    dns_servers = _option_ipv4_list(options, OPTION_DNS_SERVER)
    raw_lifetime = options.get(OPTION_LEASE_TIME)
    if raw_lifetime is not None and len(raw_lifetime) != 4:
        raise DhcpPacketError("DHCP lease-time option must contain four bytes.")
    lease_seconds = struct.unpack("!I", raw_lifetime)[0] if raw_lifetime else None
    offered_address = ipaddress.IPv4Address(fields[8])
    return DhcpPacket(
        xid=xid,
        client_mac=fields[11][:6],
        message_type=message_type,
        offered_address=offered_address,
        server_identifier=server_identifier,
        subnet_mask=subnet_mask,
        default_gateway=routers[0] if routers else None,
        lease_seconds=lease_seconds,
        dns_servers=dns_servers,
    )


def _option_ipv4(
    options: Mapping[int, bytes], code: int, *, required: bool
) -> ipaddress.IPv4Address | None:
    value = options.get(code)
    if value is None:
        if required:
            raise DhcpPacketError(f"Required DHCP option {code} is missing.")
        return None
    if len(value) != 4:
        raise DhcpPacketError(f"DHCP option {code} must contain four bytes.")
    return ipaddress.IPv4Address(value)


def _option_ipv4_list(
    options: Mapping[int, bytes], code: int
) -> tuple[ipaddress.IPv4Address, ...]:
    value = options.get(code)
    if value is None:
        return ()
    if not value or len(value) % 4:
        raise DhcpPacketError(f"DHCP option {code} must contain one or more IPv4 addresses.")
    return tuple(
        ipaddress.IPv4Address(value[offset : offset + 4])
        for offset in range(0, len(value), 4)
    )


def matches_client(packet: DhcpPacket, xid: int, client_mac: bytes) -> bool:
    """Return whether a parsed reply belongs to this DHCP exchange."""
    return packet.xid == xid and packet.client_mac == client_mac
