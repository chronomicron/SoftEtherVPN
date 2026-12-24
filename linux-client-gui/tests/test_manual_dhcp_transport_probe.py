import ipaddress
import subprocess
from types import SimpleNamespace

import pytest

import sentry.manual_dhcp_transport_probe as probe
from sentry.manual_dhcp_transport_probe import network_snapshot


def completed(stdout="[]", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_network_snapshot_ignores_probe_adapter_and_default_route():
    outputs = iter(
        [
            completed(
                '[{"ifname":"eno1","addr_info":[{"family":"inet","local":"192.168.1.116","prefixlen":24}]},'
                '{"ifname":"vpn_vpngate","addr_info":[{"family":"inet","local":"10.211.2.4","prefixlen":16}]},'
                '{"ifname":"docker0","addr_info":[{"family":"inet","local":"172.17.0.1","prefixlen":16}]}]'
            ),
            completed(
                '[{"dst":"default","dev":"eno1"},'
                '{"dst":"192.168.1.0/24","dev":"eno1"},'
                '{"dst":"10.211.0.0/16","dev":"vpn_vpngate"},'
                '{"dst":"10.240.0.0/16","dev":"vpn_vpngate"}]'
            ),
        ]
    )
    commands = []

    def runner(argv):
        commands.append(list(argv))
        return next(outputs)

    networks = network_snapshot("vpn_vpngate", runner=runner, ip_command="ip")

    assert networks == (
        ipaddress.IPv4Network("10.240.0.0/16"),
        ipaddress.IPv4Network("172.17.0.0/16"),
        ipaddress.IPv4Network("192.168.1.0/24"),
    )
    assert commands == [
        ["ip", "-j", "-4", "address", "show"],
        ["ip", "-j", "-4", "route", "show"],
    ]


def test_network_snapshot_fails_closed_if_route_query_fails():
    outputs = iter([completed("[]"), completed(returncode=1, stderr="permission denied")])

    with pytest.raises(OSError, match="permission denied"):
        network_snapshot("vpn_vpngate", runner=lambda _argv: next(outputs), ip_command="ip")


def test_network_snapshot_rejects_malformed_ip_json():
    with pytest.raises(OSError, match="invalid JSON"):
        network_snapshot("vpn_vpngate", runner=lambda _argv: completed("not-json"), ip_command="ip")


def test_acquire_release_mode_completes_handshake_then_releases_without_configuring(
    monkeypatch, capsys
):
    calls = []
    grant = SimpleNamespace(
        lease=SimpleNamespace(
            address=ipaddress.IPv4Interface("10.240.244.238/16"),
            lifetime_seconds=3600,
        ),
        server_identifier=ipaddress.IPv4Address("10.240.254.254"),
    )

    class StubClient:
        def __init__(self, interface, _mac, _network_snapshot):
            calls.append(("init", interface))

        def acquire(self, relay):
            calls.append(("acquire", relay))
            return grant

        def release(self, received_grant):
            calls.append(("release", received_grant))

    monkeypatch.setattr(probe, "DhcpClient", StubClient)
    monkeypatch.setattr(
        probe,
        "_run_ip",
        lambda _argv: completed(
            '[{"ifname":"vpn_vpngate","flags":["UP"],'
            '"address":"5e:10:64:e0:57:57"}]'
        ),
    )

    result = probe.main(
        [
            "--interface",
            "vpn_vpngate",
            "--relay",
            "115.179.206.241",
            "--acquire-release",
        ]
    )

    output = capsys.readouterr().out
    assert result == 0
    assert calls == [
        ("init", "vpn_vpngate"),
        ("acquire", "115.179.206.241"),
        ("release", grant),
    ]
    assert "ACK received: address=10.240.244.238/16" in output
    assert "DHCPRELEASE sent successfully" in output
    assert "no address, route, or DNS will be configured" in output


def test_renew_once_mode_renews_before_releasing(monkeypatch, capsys):
    events = []
    grant = SimpleNamespace(
        lease=SimpleNamespace(
            address=ipaddress.IPv4Interface("10.240.244.238/16"),
            lifetime_seconds=3600,
        ),
        server_identifier=ipaddress.IPv4Address("10.240.254.254"),
    )
    renewed = SimpleNamespace(
        lease=SimpleNamespace(
            address=ipaddress.IPv4Interface("10.240.244.238/16"),
            lifetime_seconds=3600,
        ),
        server_identifier=ipaddress.IPv4Address("10.240.254.254"),
    )

    class StubClient:
        def __init__(self, _interface, _mac, _network_snapshot):
            pass

        def acquire(self, _relay):
            events.append("acquire")
            return grant

        def renew(self, current, relay):
            events.append(("renew", current, relay))
            return renewed

        def release(self, current):
            events.append(("release", current))

    monkeypatch.setattr(probe, "DhcpClient", StubClient)
    monkeypatch.setattr(
        probe,
        "_run_ip",
        lambda _argv: completed(
            '[{"ifname":"vpn_vpngate","flags":["UP"],'
            '"address":"5e:10:64:e0:57:57"}]'
        ),
    )

    result = probe.main(
        [
            "--interface",
            "vpn_vpngate",
            "--relay",
            "115.179.206.241",
            "--acquire-release",
            "--renew-once",
        ]
    )

    output = capsys.readouterr().out
    assert result == 0
    assert events == [
        "acquire",
        ("renew", grant, "115.179.206.241"),
        ("release", renewed),
    ]
    assert "DHCP renewal ACK received" in output
    assert "DHCPRELEASE sent successfully" in output


def test_apply_address_mode_applies_and_removes_only_after_full_exchange(monkeypatch, capsys, tmp_path):
    events = []
    grant = SimpleNamespace(
        lease=SimpleNamespace(
            address=ipaddress.IPv4Interface("10.240.244.238/16"),
            lifetime_seconds=3600,
        ),
        server_identifier=ipaddress.IPv4Address("10.240.254.254"),
    )

    class StubClient:
        def __init__(self, _interface, _mac, _network_snapshot):
            pass

        def acquire(self, _relay):
            events.append("acquire")
            return grant

        def release(self, _grant):
            events.append("dhcp-release")

    class StubAddressManager:
        def __init__(self, _journal):
            pass

        def recover(self):
            events.append("recover")

        def apply(self, interface, _grant):
            events.append(("apply", interface))

        def release(self):
            events.append("address-release")
            return True

    monkeypatch.setattr(probe, "DhcpClient", StubClient)
    monkeypatch.setattr(probe, "AddressJournal", lambda path: path)
    monkeypatch.setattr(probe, "DhcpAddressManager", StubAddressManager)
    monkeypatch.setattr(probe, "_probe_journal_path", lambda: tmp_path / "dhcp.json")
    monkeypatch.setattr(probe.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        probe,
        "_run_ip",
        lambda _argv: completed(
            '[{"ifname":"vpn_vpngate","flags":["UP"],'
            '"address":"5e:10:64:e0:57:57"}]'
        ),
    )

    result = probe.main(
        [
            "--interface",
            "vpn_vpngate",
            "--relay",
            "115.179.206.241",
            "--acquire-release",
            "--apply-address",
        ]
    )

    output = capsys.readouterr().out
    assert result == 0
    assert events == [
        "recover",
        "acquire",
        ("apply", "vpn_vpngate"),
        "dhcp-release",
        "address-release",
    ]
    assert "Address applied and verified: 10.240.244.238/16" in output
    assert "Removed the journaled address from vpn_vpngate" in output
    assert "No default route or DNS was configured" in output
    assert "address will be applied temporarily, then removed" in output
    assert "no address, route, or DNS will be configured" not in output
