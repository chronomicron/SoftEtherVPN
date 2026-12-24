import ipaddress
import socket
import struct

import pytest

from sentry.dhcp_client import DhcpClient, DhcpClientError, DhcpLeaseGrant
from sentry.dhcp_packet import DHCP_COOKIE, DHCP_MIN_PACKET_BYTES, DhcpMessageType
from sentry.lease import IPv4Lease

MAC = bytes.fromhex("5e1064e05757")
XID = 0x12345678
SERVER = ipaddress.IPv4Address("10.211.254.254")
OFFERED = ipaddress.IPv4Address("10.211.2.4")
ZERO = ipaddress.IPv4Address("0.0.0.0")


class FakeSocket:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.bound = None
        self.timeout = None
        self.sent = []
        self.closed = False

    def bind(self, address):
        self.bound = address

    def settimeout(self, value):
        self.timeout = value

    def sendto(self, packet, address):
        self.sent.append((packet, address))
        return len(packet)

    def recvfrom(self, _buffer_size):
        if not self.replies:
            raise TimeoutError()
        payload = self.replies.pop(0)
        udp = struct.pack("!HHHH", 67, 68, 8 + len(payload), 0) + payload
        header = struct.pack(
            "!BBHHHBBH4s4s",
            0x45,
            0,
            20 + len(udp),
            0,
            0,
            64,
            socket.IPPROTO_UDP,
            0,
            SERVER.packed,
            ipaddress.IPv4Address("255.255.255.255").packed,
        )
        return header + udp, ("vpn_vpngate", 0, 0, 0, b"\xff" * 6)

    def close(self):
        self.closed = True


def server_reply(
    message_type=DhcpMessageType.OFFER,
    *,
    xid=XID,
    mac=MAC,
    yiaddr=OFFERED,
    ciaddr=ZERO,
    server=SERVER,
    lifetime=3600,
    gateway=None,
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
        ciaddr.packed,
        yiaddr.packed,
        server.packed,
        b"\0" * 4,
        mac + b"\0" * 10,
        b"\0" * 64,
        b"\0" * 128,
    )
    options = bytearray(DHCP_COOKIE)
    options.extend((53, 1, int(message_type)))
    options.extend((54, 4))
    options.extend(server.packed)
    options.extend((1, 4))
    options.extend(ipaddress.IPv4Address("255.255.0.0").packed)
    options.extend((51, 4))
    options.extend(struct.pack("!I", lifetime))
    if gateway is not None:
        options.extend((3, 4))
        options.extend(gateway.packed)
    options.append(255)
    packet = header + options
    return packet + b"\0" * max(0, DHCP_MIN_PACKET_BYTES - len(packet))


def client_packet_type(packet):
    assert packet[12:14] == b"\x08\x00"
    packet = packet[14:]
    assert packet[0] >> 4 == 4
    header_length = (packet[0] & 0x0F) * 4
    packet = packet[header_length + 8 :]
    assert packet[:4] == b"\x01\x01\x06\0"
    offset = 240
    while offset < len(packet):
        code = packet[offset]
        offset += 1
        if code == 0:
            continue
        if code == 255:
            break
        length = packet[offset]
        offset += 1
        value = packet[offset : offset + length]
        offset += length
        if code == 53:
            return DhcpMessageType(value[0])
    raise AssertionError("DHCP message-type option is missing")


def make_client(replies=(), networks=()):
    connection = FakeSocket(replies)
    client = DhcpClient(
        "vpn_vpngate",
        MAC,
        lambda: networks,
        socket_factory=lambda *_args: connection,
        xid_factory=lambda: XID,
        timeout_seconds=1,
    )
    return client, connection


def test_acquire_binds_socket_to_vpn_interface_and_completes_offer_request_ack():
    replies = [
        server_reply(xid=XID + 1),
        server_reply(DhcpMessageType.OFFER),
        server_reply(DhcpMessageType.ACK),
    ]
    client, connection = make_client(replies)

    grant = client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))

    assert grant.lease.address == ipaddress.IPv4Interface("10.211.2.4/16")
    assert grant.lease.lifetime_seconds == 3600
    assert grant.server_identifier == SERVER
    assert connection.bound == ("vpn_vpngate", 0x0800)
    assert all(
        address == ("vpn_vpngate", 0x0800, 0, 0, b"\xff" * 6)
        for _, address in connection.sent
    )
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
    ]
    assert all(packet[30:34] == ipaddress.IPv4Address("255.255.255.255").packed for packet, _ in connection.sent)
    for packet, _ in connection.sent:
        assert packet[:6] == b"\xff" * 6
        assert packet[6:12] == MAC
        assert packet[26:30] == ipaddress.IPv4Address("0.0.0.0").packed
    assert connection.closed


def test_acquire_retains_validated_gateway_as_metadata_only():
    gateway = ipaddress.IPv4Address("10.211.254.254")
    client, connection = make_client(
        [
            server_reply(gateway=gateway),
            server_reply(DhcpMessageType.ACK, gateway=gateway),
        ]
    )

    grant = client.acquire("115.179.206.241")

    assert grant.default_gateway == gateway
    assert connection.closed


def test_acquire_declines_offer_with_gateway_outside_lease_subnet():
    gateway = ipaddress.IPv4Address("10.212.0.1")
    client, connection = make_client([server_reply(gateway=gateway)])

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "lease_rejected"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DECLINE,
    ]
    assert connection.closed


def test_inspect_offer_sends_only_discover_and_does_not_request_a_lease():
    client, connection = make_client([server_reply(DhcpMessageType.OFFER)])

    offer = client.inspect_offer("115.179.206.241")

    assert offer.lease.address == ipaddress.IPv4Interface("10.211.2.4/16")
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER
    ]
    assert connection.closed


def test_acquire_declines_invalid_offer_and_does_not_accept_it():
    invalid = server_reply(DhcpMessageType.OFFER, yiaddr=ipaddress.IPv4Address("10.211.0.0"))
    client, connection = make_client([invalid, invalid, invalid])

    with pytest.raises(DhcpClientError) as error:
        client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))

    assert error.value.code == "lease_rejected"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DECLINE,
        DhcpMessageType.DECLINE,
        DhcpMessageType.DECLINE,
    ]
    assert connection.closed


def test_acquire_reports_nak_and_timeout():
    nak_client, nak_socket = make_client([server_reply(DhcpMessageType.NAK)])
    with pytest.raises(DhcpClientError) as nak:
        nak_client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))
    assert nak.value.code == "dhcp_nak"
    assert nak_socket.closed

    timeout_client, timeout_socket = make_client([])
    with pytest.raises(DhcpClientError) as timeout:
        timeout_client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))
    assert timeout.value.code == "dhcp_timeout"
    assert timeout_socket.closed


def test_inspect_offer_timeout_reports_ignored_reply_identity():
    client, connection = make_client([server_reply(xid=XID + 1)])

    with pytest.raises(DhcpClientError) as error:
        client.inspect_offer("115.179.206.241")

    assert error.value.code == "dhcp_timeout"
    assert "AF_PACKET saw 1 frame(s)" in str(error.value)
    assert f"xid={XID + 1:#010x}" in str(error.value)
    assert connection.closed


def test_acquire_rejects_ack_from_a_different_server():
    other_server = ipaddress.IPv4Address("10.211.254.253")
    client, connection = make_client(
        [
            server_reply(DhcpMessageType.OFFER),
            server_reply(DhcpMessageType.ACK, server=other_server),
        ]
    )

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "server_changed"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
        DhcpMessageType.DECLINE,
    ]
    assert connection.closed


def test_acquire_stops_after_too_many_unrelated_replies():
    client, connection = make_client([server_reply(xid=XID + 1)] * 64)

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "invalid_response"
    assert connection.closed


def test_acquire_fails_closed_when_local_network_state_cannot_be_read():
    connection = FakeSocket([server_reply()])

    def unavailable_network_snapshot():
        raise OSError("ip query failed")

    client = DhcpClient(
        "vpn_vpngate",
        MAC,
        unavailable_network_snapshot,
        socket_factory=lambda *_args: connection,
        xid_factory=lambda: XID,
    )

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "network_inspect_failed"
    assert connection.closed


def test_renew_is_unicast_with_bound_client_address_and_reuses_validated_lease():
    grant = DhcpLeaseGrant(
        IPv4Lease(ipaddress.IPv4Interface("10.211.2.4/16"), 3600),
        SERVER,
        SERVER,
    )
    ack = server_reply(
        DhcpMessageType.ACK,
        yiaddr=ipaddress.IPv4Address("0.0.0.0"),
        ciaddr=OFFERED,
    )
    client, connection = make_client([ack])

    renewed = client.renew(grant, "115.179.206.241")

    packet, _destination = connection.sent[0]
    assert client_packet_type(packet) is DhcpMessageType.REQUEST
    assert packet[42 + 12 : 42 + 16] == OFFERED.packed
    assert packet[26:30] == OFFERED.packed
    assert packet[30:34] == SERVER.packed
    assert renewed.lease == grant.lease
    assert renewed.default_gateway == SERVER
    assert connection.closed


def test_renew_rejects_a_different_server_identifier():
    grant = DhcpLeaseGrant(
        IPv4Lease(ipaddress.IPv4Interface("10.211.2.4/16"), 3600), SERVER
    )
    ack = server_reply(
        DhcpMessageType.ACK,
        yiaddr=ipaddress.IPv4Address("0.0.0.0"),
        ciaddr=OFFERED,
        server=ipaddress.IPv4Address("10.211.254.253"),
    )
    client, connection = make_client([ack])

    with pytest.raises(DhcpClientError) as error:
        client.renew(grant, "115.179.206.241")

    assert error.value.code == "server_changed"
    assert connection.closed


def test_rebind_broadcasts_and_release_is_unicast():
    grant = DhcpLeaseGrant(
        IPv4Lease(ipaddress.IPv4Interface("10.211.2.4/16"), 3600), SERVER
    )
    ack = server_reply(
        DhcpMessageType.ACK,
        yiaddr=ipaddress.IPv4Address("0.0.0.0"),
        ciaddr=OFFERED,
    )
    rebind_client, rebind_socket = make_client([ack])

    rebind_client.rebind(grant, "115.179.206.241")

    assert rebind_socket.sent[0][0][30:34] == ipaddress.IPv4Address("255.255.255.255").packed
    release_client, release_socket = make_client([])

    release_client.release(grant)

    assert client_packet_type(release_socket.sent[0][0]) is DhcpMessageType.RELEASE
    assert release_socket.sent[0][0][30:34] == SERVER.packed
    assert release_socket.closed


def test_rejects_local_network_overlap_before_requesting_an_offer():
    client, connection = make_client(
        [
            server_reply(DhcpMessageType.OFFER),
            server_reply(DhcpMessageType.OFFER),
            server_reply(DhcpMessageType.OFFER),
        ],
        [ipaddress.IPv4Network("10.211.128.0/17")],
    )

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "lease_rejected"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DECLINE,
        DhcpMessageType.DECLINE,
        DhcpMessageType.DECLINE,
    ]
