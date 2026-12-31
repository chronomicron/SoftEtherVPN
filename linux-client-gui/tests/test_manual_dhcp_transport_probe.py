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


@pytest.mark.parametrize(
    ("expected_event", "wait_seconds", "event_label"),
    [
        (probe.LifecycleEvent.RENEWED, 150, "T1 renewal"),
        (probe.LifecycleEvent.REBOUND, 262, "T2 rebind"),
        (probe.LifecycleEvent.EXPIRED, 300, "lease expiry"),
    ],
)
def test_timed_lifecycle_mode_waits_for_target_and_stops(
    monkeypatch, capsys, expected_event, wait_seconds, event_label
):
    events = []
    grant = SimpleNamespace(
        lease=SimpleNamespace(
            address=ipaddress.IPv4Interface("192.168.30.10/24"),
            lifetime_seconds=300,
        )
    )

    class StubClient:
        def inspect_offer(self, relay):
            events.append(("offer", relay))
            return grant

    class StubLifecycle:
        def __init__(self, _client, _manager, interface, relay):
            events.append(("init", interface, relay))
            self.active_grant = grant

        def start(self):
            events.append("start")
            return SimpleNamespace(detail="Lease acquired for 300 seconds.")

        def seconds_until_action(self):
            return 0

        def poll(self):
            events.append("poll")
            if expected_event is probe.LifecycleEvent.EXPIRED:
                self.active_grant = None
            return SimpleNamespace(event=expected_event, detail=f"Lease {event_label}.")

        def stop(self):
            events.append("stop")
            self.active_grant = None
            return True

    monkeypatch.setattr(probe, "DhcpLeaseLifecycle", StubLifecycle)
    probe._wait_for_lifecycle_event(
        StubClient(),
        "vpn_lab6",
        "192.168.77.1",
        object(),
        maximum_lifetime=600,
        expected_event=expected_event,
    )

    output = capsys.readouterr().out
    expected_events = [
        ("offer", "192.168.77.1"),
        ("init", "vpn_lab6", "192.168.77.1"),
        "start",
        "poll",
    ]
    if expected_event is not probe.LifecycleEvent.EXPIRED:
        expected_events.append("stop")
    assert events == expected_events
    assert f"Waiting for {event_label}, about {wait_seconds} seconds" in output
    if expected_event is probe.LifecycleEvent.EXPIRED:
        assert "PASS lease expired and journaled address was removed" in output
    else:
        assert f"PASS {event_label} ACK received" in output
        assert "PASS DHCP lease released and journaled address removed" in output


def test_timed_t1_mode_refuses_long_offer_before_acquiring():
    grant = SimpleNamespace(lease=SimpleNamespace(lifetime_seconds=7200))

    class StubClient:
        def inspect_offer(self, _relay):
            return grant

    with pytest.raises(probe.DhcpClientError, match="Refusing to wait"):
        probe._wait_for_lifecycle_event(
            StubClient(),
            "vpn_lab6",
            "192.168.77.1",
            object(),
            maximum_lifetime=600,
            expected_event=probe.LifecycleEvent.RENEWED,
        )


def test_force_rebind_client_times_out_t1_and_delegates_real_rebind():
    events = []

    class StubClient:
        def rebind(self, grant, relay):
            events.append(("rebind", grant, relay))
            return grant

    wrapped = probe._ForceRebindClient(StubClient())
    grant = object()
    with pytest.raises(probe.DhcpClientError, match="Intentional test timeout"):
        wrapped.renew(grant, "192.168.77.1")
    assert wrapped.rebind(grant, "192.168.77.1") is grant
    assert events == [("rebind", grant, "192.168.77.1")]


def test_force_expiry_client_times_out_renewal_and_rebind():
    class StubClient:
        pass

    wrapped = probe._ForceExpiryClient(StubClient())
    grant = object()
    with pytest.raises(probe.DhcpClientError, match="until lease expiry"):
        wrapped.renew(grant, "192.168.77.1")
    with pytest.raises(probe.DhcpClientError, match="until lease expiry"):
        wrapped.rebind(grant, "192.168.77.1")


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
