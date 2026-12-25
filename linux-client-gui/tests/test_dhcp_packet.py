import ipaddress
import random
import struct

import pytest

from sentry.dhcp_packet import (
    DHCP_COOKIE,
    DHCP_MIN_PACKET_BYTES,
    DHCP_MIN_REPLY_BYTES,
    DhcpMessageType,
    DhcpPacketError,
    build_packet,
    matches_client,
    parse_packet,
)

MAC = bytes.fromhex("5e1064e05757")
XID = 0x12345678
SERVER = ipaddress.IPv4Address("10.211.254.254")
OFFERED = ipaddress.IPv4Address("10.211.2.4")
ZERO = ipaddress.IPv4Address("0.0.0.0")


def reply_packet(
    message_type=DhcpMessageType.OFFER,
    *,
    xid=XID,
    mac=MAC,
    offered=OFFERED,
    client_address=ZERO,
    options=None,
):
    header = struct.pack(
        "!BBBBIHH4s4s4s4s16s64s128s",
        2,
        1,
        6,
        0,
        xid,
        0,
        0x8000,
        client_address.packed,
        offered.packed,
        SERVER.packed,
        b"\0" * 4,
        mac + b"\0" * 10,
        b"\0" * 64,
        b"\0" * 128,
    )
    values = {
        53: bytes((message_type,)),
        54: SERVER.packed,
        1: ipaddress.IPv4Address("255.255.0.0").packed,
        6: ipaddress.IPv4Address("10.211.254.254").packed
        + ipaddress.IPv4Address("8.8.8.8").packed,
        51: struct.pack("!I", 3600),
    }
    if options is not None:
        values = options
    encoded = bytearray(DHCP_COOKIE)
    for code, value in values.items():
        encoded.extend((code, len(value)))
        encoded.extend(value)
    encoded.append(255)
    packet = header + encoded
    return packet + b"\0" * max(0, DHCP_MIN_PACKET_BYTES - len(packet))


def test_discover_and_request_are_bounded_and_only_ask_for_needed_options():
    discover = build_packet(DhcpMessageType.DISCOVER, XID, MAC)
    request = build_packet(
        DhcpMessageType.REQUEST,
        XID,
        MAC,
        requested_ip=OFFERED,
        server_identifier=SERVER,
    )

    assert len(discover) == DHCP_MIN_PACKET_BYTES
    assert len(request) == DHCP_MIN_PACKET_BYTES
    assert discover[0] == 1
    assert discover[12:20] == b"\0" * 8
    assert b"\x35\x01\x01" in discover
    assert b"\x37\x05\x01\x03\x06\x33\x36" in discover
    assert b"\x32\x04" + OFFERED.packed in request
    assert b"\x36\x04" + SERVER.packed in request


def test_parses_offer_and_matches_transaction_and_client_mac():
    packet = parse_packet(reply_packet())

    assert packet.message_type is DhcpMessageType.OFFER
    assert packet.offered_address == OFFERED
    assert packet.server_identifier == SERVER
    assert packet.subnet_mask == ipaddress.IPv4Address("255.255.0.0")
    assert packet.default_gateway is None
    assert packet.lease_seconds == 3600
    assert packet.dns_servers == (
        ipaddress.IPv4Address("10.211.254.254"),
        ipaddress.IPv4Address("8.8.8.8"),
    )
    assert matches_client(packet, XID, MAC)
    assert not matches_client(packet, XID + 1, MAC)
    assert not matches_client(packet, XID, bytes.fromhex("5e1064e05758"))


def test_parses_unpadded_vpngate_sized_offer():
    options = {
        1: ipaddress.IPv4Address("255.255.0.0").packed,
        3: ipaddress.IPv4Address("10.240.254.254").packed,
        6: ipaddress.IPv4Address("10.240.254.254").packed
        + ipaddress.IPv4Address("8.8.8.8").packed,
        51: struct.pack("!I", 3600),
        53: bytes((DhcpMessageType.OFFER,)),
        54: ipaddress.IPv4Address("10.240.254.254").packed,
        58: struct.pack("!I", 850),
        59: struct.pack("!I", 1700),
    }
    unpadded = reply_packet(
        offered=ipaddress.IPv4Address("10.240.207.108"), options=options
    )[:290]

    packet = parse_packet(unpadded)

    assert len(unpadded) == 290
    assert packet.message_type is DhcpMessageType.OFFER
    assert packet.offered_address == ipaddress.IPv4Address("10.240.207.108")
    assert packet.server_identifier == ipaddress.IPv4Address("10.240.254.254")
    assert packet.subnet_mask == ipaddress.IPv4Address("255.255.0.0")
    assert packet.default_gateway == ipaddress.IPv4Address("10.240.254.254")
    assert packet.lease_seconds == 3600


def test_parses_minimal_unpadded_nak():
    options = {53: bytes((DhcpMessageType.NAK,)), 54: SERVER.packed}
    unpadded = reply_packet(DhcpMessageType.NAK, options=options)[:250]

    packet = parse_packet(unpadded)

    assert packet.message_type is DhcpMessageType.NAK
    assert packet.server_identifier == SERVER
    assert packet.subnet_mask is None
    assert packet.default_gateway is None
    assert packet.lease_seconds is None


def test_does_not_substitute_client_address_for_empty_yiaddr():
    packet = parse_packet(
        reply_packet(
            DhcpMessageType.ACK,
            offered=ZERO,
            client_address=OFFERED,
        )
    )

    assert packet.offered_address.is_unspecified


@pytest.mark.parametrize("raw_gateway", [b"", b"\x0a\x00\x00", b"\x0a\x00\x00\x01\x0a"])
def test_rejects_empty_or_malformed_router_option(raw_gateway):
    options = {
        53: bytes((DhcpMessageType.OFFER,)),
        54: SERVER.packed,
        1: ipaddress.IPv4Address("255.255.0.0").packed,
        51: struct.pack("!I", 3600),
        3: raw_gateway,
    }

    with pytest.raises(DhcpPacketError, match="one or more IPv4 addresses"):
        parse_packet(reply_packet(options=options))


@pytest.mark.parametrize("message_type", [DhcpMessageType.ACK, DhcpMessageType.NAK])
def test_parses_ack_and_nak(message_type):
    packet = parse_packet(reply_packet(message_type))
    assert packet.message_type is message_type


def test_rejects_oversized_short_or_wrong_cookie_packets():
    packet = reply_packet()

    with pytest.raises(DhcpPacketError):
        parse_packet(packet[: DHCP_MIN_REPLY_BYTES - 1])
    with pytest.raises(DhcpPacketError):
        parse_packet(packet + b"x" * (1501 - len(packet)))
    wrong_cookie = packet[:236] + b"bad!" + packet[240:]
    with pytest.raises(DhcpPacketError):
        parse_packet(wrong_cookie)


@pytest.mark.parametrize(
    "options",
    [
        {54: SERVER.packed},
        {53: b"\x02", 54: SERVER.packed, 51: b"\x00"},
        {53: b"\x02", 54: b"\x0a\xd3"},
    ],
)
def test_rejects_missing_or_malformed_required_options(options):
    with pytest.raises(DhcpPacketError):
        parse_packet(reply_packet(options=options))


def test_rejects_duplicate_options_and_missing_end_marker():
    packet = bytearray(reply_packet())
    packet = packet[:300]
    packet[240:300] = b"\x35\x01\x02\x35\x01\x02\xff" + b"\0" * 53
    with pytest.raises(DhcpPacketError):
        parse_packet(bytes(packet))

    header = reply_packet()[:236]
    malformed_options = DHCP_COOKIE + b"\x35\x01\x02"
    malformed = header + malformed_options
    malformed += b"\0" * (DHCP_MIN_PACKET_BYTES - len(malformed))
    with pytest.raises(DhcpPacketError):
        parse_packet(malformed)


def test_rejects_invalid_xid_mac_and_server_message_types():
    with pytest.raises(DhcpPacketError):
        build_packet(DhcpMessageType.DISCOVER, -1, MAC)
    with pytest.raises(DhcpPacketError):
        build_packet(DhcpMessageType.DISCOVER, XID, b"short")
    with pytest.raises(DhcpPacketError):
        build_packet(DhcpMessageType.OFFER, XID, MAC)
    with pytest.raises(DhcpPacketError):
        parse_packet(reply_packet(DhcpMessageType.DISCOVER))


def _assert_reject_or_valid_packet(raw):
    try:
        parsed = parse_packet(raw)
    except DhcpPacketError:
        return

    assert DHCP_MIN_REPLY_BYTES <= len(raw) <= 1500
    assert 0 <= parsed.xid <= 0xFFFFFFFF
    assert len(parsed.client_mac) == 6
    assert parsed.message_type in {
        DhcpMessageType.OFFER,
        DhcpMessageType.ACK,
        DhcpMessageType.NAK,
    }
    assert isinstance(parsed.offered_address, ipaddress.IPv4Address)
    assert parsed.server_identifier is None or isinstance(
        parsed.server_identifier, ipaddress.IPv4Address
    )


def test_decoder_rejects_or_safely_parses_deterministic_arbitrary_bytes():
    rng = random.Random(0x534F465445544845)

    for _ in range(1200):
        length = rng.randrange(0, 1601)
        raw = rng.randbytes(length)
        _assert_reject_or_valid_packet(raw)


def test_decoder_rejects_or_safely_parses_mutated_valid_packets():
    rng = random.Random(0x44484350)
    seed = reply_packet()

    for _ in range(1600):
        raw = bytearray(seed)
        for _ in range(rng.randrange(1, 9)):
            position = rng.randrange(len(raw))
            raw[position] = rng.randrange(256)
        if rng.randrange(4) == 0:
            raw = raw[: rng.randrange(len(raw) + 1)]
        _assert_reject_or_valid_packet(bytes(raw))
