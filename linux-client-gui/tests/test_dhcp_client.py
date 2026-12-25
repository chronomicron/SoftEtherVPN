import ipaddress
import socket
import struct

import pytest

from sentry.dhcp_client import (
    DhcpClient,
    DhcpClientError,
    DhcpLeaseGrant,
    _IgnoredDhcpFrame,
)
from sentry.dhcp_packet import (
    DHCP_COOKIE,
    DHCP_MIN_PACKET_BYTES,
    DhcpMessageType,
    parse_packet,
)
from sentry.lease import IPv4Lease

MAC = bytes.fromhex("5e1064e05757")
XID = 0x12345678
SERVER = ipaddress.IPv4Address("10.211.254.254")
OFFERED = ipaddress.IPv4Address("10.211.2.4")
ZERO = ipaddress.IPv4Address("0.0.0.0")


class FakeSocket:
    def __init__(self, replies=(), sources=()):
        self.replies = list(replies)
        self.sources = list(sources)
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
        if isinstance(payload, BaseException):
            raise payload
        reply = parse_packet(payload)
        source = self.sources.pop(0) if self.sources else str(reply.server_identifier)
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
            ipaddress.IPv4Address(source).packed,
            ipaddress.IPv4Address("255.255.255.255").packed,
        )
        return header + udp, (source, 67)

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
    dns_servers=(),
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
    if dns_servers:
        options.extend((6, 4 * len(dns_servers)))
        for dns_server in dns_servers:
            options.extend(dns_server.packed)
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


def make_client(replies=(), networks=(), sources=(), xids=None):
    connection = FakeSocket(replies, sources)
    xid_values = iter(xids) if xids is not None else None
    client = DhcpClient(
        "vpn_vpngate",
        MAC,
        lambda: networks,
        socket_factory=lambda *_args: connection,
        xid_factory=(lambda: next(xid_values)) if xid_values is not None else (lambda: XID),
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
    dns_servers = (gateway, ipaddress.IPv4Address("8.8.8.8"))
    client, connection = make_client(
        [
            server_reply(gateway=gateway, dns_servers=dns_servers),
            server_reply(DhcpMessageType.ACK, gateway=gateway, dns_servers=dns_servers),
        ]
    )

    grant = client.acquire("115.179.206.241")

    assert grant.default_gateway == gateway
    assert grant.dns_servers == dns_servers
    assert connection.closed


def test_acquire_ignores_offer_with_gateway_outside_lease_subnet_without_decline():
    gateway = ipaddress.IPv4Address("10.212.0.1")
    client, connection = make_client([server_reply(gateway=gateway)])

    with pytest.raises(DhcpClientError) as error:
        client.acquire("115.179.206.241")

    assert error.value.code == "lease_rejected"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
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


def test_acquire_ignores_invalid_offers_without_declining_unacknowledged_addresses():
    invalid = server_reply(DhcpMessageType.OFFER, yiaddr=ipaddress.IPv4Address("10.211.0.0"))
    client, connection = make_client([invalid, invalid, invalid])

    with pytest.raises(DhcpClientError) as error:
        client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))

    assert error.value.code == "lease_rejected"
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
    ]
    assert connection.closed


def test_acquire_reports_nak_and_timeout():
    nak_client, nak_socket = make_client(
        [
            server_reply(DhcpMessageType.NAK, xid=XID),
            server_reply(DhcpMessageType.NAK, xid=XID + 1),
        ],
        xids=(XID, XID + 1),
    )
    with pytest.raises(DhcpClientError) as nak:
        nak_client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))
    assert nak.value.code == "dhcp_nak"
    assert [client_packet_type(packet) for packet, _ in nak_socket.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
    ]
    assert nak_socket.closed

    timeout_client, timeout_socket = make_client([])
    with pytest.raises(DhcpClientError) as timeout:
        timeout_client.acquire(str(ipaddress.IPv4Address("115.179.206.241")))
    assert timeout.value.code == "dhcp_timeout"
    assert timeout_socket.closed
    assert [client_packet_type(packet) for packet, _ in timeout_socket.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
    ]


def test_acquire_restarts_discovery_once_after_requested_lease_nak():
    client, connection = make_client(
        [
            server_reply(DhcpMessageType.OFFER, xid=XID),
            server_reply(DhcpMessageType.NAK, xid=XID),
            server_reply(DhcpMessageType.OFFER, xid=XID + 1),
            server_reply(DhcpMessageType.ACK, xid=XID + 1),
        ],
        xids=(XID, XID + 1),
    )

    grant = client.acquire("115.179.206.241")

    assert grant.lease.address == ipaddress.IPv4Interface("10.211.2.4/16")
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
    ]
    # AF_PACKET send buffers include Ethernet, IPv4, and UDP headers before BOOTP.
    assert [struct.unpack_from("!I", packet, 46)[0] for packet, _ in connection.sent] == [
        XID,
        XID,
        XID + 1,
        XID + 1,
    ]
    assert connection.closed


def test_acquire_retransmits_discover_after_first_attempt_times_out():
    client, connection = make_client(
        [TimeoutError(), server_reply(), server_reply(DhcpMessageType.ACK)]
    )

    grant = client.acquire("115.179.206.241")

    assert grant.lease.address == ipaddress.IPv4Interface("10.211.2.4/16")
    assert [client_packet_type(packet) for packet, _ in connection.sent] == [
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
        DhcpMessageType.REQUEST,
    ]


def test_receive_caps_unrelated_ethernet_frames_instead_of_spinning():
    class BusyTransport:
        def __init__(self):
            self.received = 0

        def settimeout(self, _value):
            pass

        def recvfrom(self, _buffer_size):
            self.received += 1
            raise _IgnoredDhcpFrame("ignored non-DHCP IPv4 traffic")

    client, _connection = make_client()
    transport = BusyTransport()

    with pytest.raises(DhcpClientError) as error:
        client._receive(transport, XID, {DhcpMessageType.OFFER})

    assert error.value.code == "invalid_response"
    assert transport.received == 64


def test_inspect_offer_timeout_reports_ignored_reply_identity():
    client, connection = make_client([server_reply(xid=XID + 1)])

    with pytest.raises(DhcpClientError) as error:
        client.inspect_offer("115.179.206.241")

    assert error.value.code == "dhcp_timeout"
    assert "AF_PACKET saw 1 frame(s)" in str(error.value)
    assert f"xid={XID + 1:#010x}" in str(error.value)
    assert connection.closed


def test_inspect_offer_rejects_reply_from_source_other_than_server_identifier():
    client, connection = make_client(
        [server_reply()],
        sources=["10.211.254.253"],
    )

    with pytest.raises(DhcpClientError) as error:
        client.inspect_offer("115.179.206.241")

    assert error.value.code == "dhcp_timeout"
    assert "did not match DHCP server identifier" in str(error.value)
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
        (SERVER, ipaddress.IPv4Address("8.8.8.8")),
    )
    ack = server_reply(
        DhcpMessageType.ACK,
        yiaddr=OFFERED,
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
    assert renewed.dns_servers == grant.dns_servers
    assert connection.closed


def test_renew_rejects_a_different_server_identifier():
    grant = DhcpLeaseGrant(
        IPv4Lease(ipaddress.IPv4Interface("10.211.2.4/16"), 3600), SERVER
    )
    ack = server_reply(
        DhcpMessageType.ACK,
        yiaddr=OFFERED,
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
        yiaddr=OFFERED,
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
        DhcpMessageType.DISCOVER,
        DhcpMessageType.DISCOVER,
    ]
