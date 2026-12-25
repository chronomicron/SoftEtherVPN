from __future__ import annotations

import pytest

from sentry.dns_manager import DnsManagerError
from sentry.network_configurator import NetworkConfiguratorError, SystemNetworkConfigurator
from sentry.route_manager import RouteManagerError


class FakeRoutes:
    def __init__(self, events):
        self.events = events
        self.journal = FakeJournal()
        self.fail_recover = False

    def apply_for_tunnel(self, **kwargs):
        self.events.append(("routes-apply", kwargs))
        self.journal.present = True

    def recover(self):
        self.events.append(("routes-recover",))
        if self.fail_recover:
            raise RouteManagerError("remove_failed", "route remove failed")
        self.journal.present = False
        return True


class FakeDns:
    def __init__(self, events):
        self.events = events
        self.journal = FakeJournal()
        self.fail_apply = False
        self.fail_recover = False

    def apply(self, interface, servers):
        self.events.append(("dns-apply", interface, servers))
        self.journal.present = True
        if self.fail_apply:
            if not self.fail_recover:
                self.journal.present = False
            raise DnsManagerError("apply_failed", "resolver refused")

    def recover(self):
        self.events.append(("dns-recover",))
        if self.fail_recover:
            raise DnsManagerError("restore_failed", "resolver unavailable")
        self.journal.present = False
        return True


class FakeJournal:
    present = False

    def load(self):
        return {"owned": True} if self.present else None


def make_configurator():
    events = []
    routes = FakeRoutes(events)
    dns = FakeDns(events)
    return SystemNetworkConfigurator(routes, dns), routes, dns, events


def config_args():
    return {
        "relay_ip": "219.100.37.104",
        "interface": "vpn_vpngate",
        "subnet": "10.239.0.0/16",
        "gateway": "10.239.254.254",
        "dns_servers": ("10.239.254.254", "8.8.8.8"),
    }


def test_apply_configures_routes_before_dns_and_release_restores_dns_first():
    configurator, _routes, _dns, events = make_configurator()

    configurator.apply(**config_args())
    assert configurator.guarded
    configurator.release()

    assert [event[0] for event in events] == [
        "routes-apply", "dns-apply", "dns-recover", "routes-recover"
    ]
    assert not configurator.guarded


def test_dns_failure_rolls_back_routes():
    configurator, routes, dns, events = make_configurator()
    dns.fail_apply = True

    with pytest.raises(NetworkConfiguratorError, match="VPN DNS setup failed"):
        configurator.apply(**config_args())

    assert [event[0] for event in events] == ["routes-apply", "dns-apply", "routes-recover"]
    assert not configurator.guarded
    assert routes.journal.load() is None


def test_route_rollback_failure_is_reported_and_guard_remains():
    configurator, routes, dns, _events = make_configurator()
    dns.fail_apply = True
    routes.fail_recover = True

    with pytest.raises(NetworkConfiguratorError, match="route rollback is still required"):
        configurator.apply(**config_args())

    assert configurator.guarded


def test_dns_rollback_failure_keeps_routes_as_an_ipv4_guard():
    configurator, routes, dns, _events = make_configurator()
    dns.fail_apply = True
    dns.fail_recover = True

    with pytest.raises(NetworkConfiguratorError, match="IPv4 route guard was retained"):
        configurator.apply(**config_args())

    assert routes.journal.load() is not None
    assert dns.journal.load() is not None
    assert configurator.guarded


def test_dns_restore_failure_prevents_route_removal():
    configurator, routes, dns, _events = make_configurator()
    configurator.apply(**config_args())
    dns.fail_recover = True

    with pytest.raises(NetworkConfiguratorError, match="route guard was retained"):
        configurator.release()

    assert routes.journal.load() is not None


@pytest.mark.parametrize("gateway,dns", [(None, ("8.8.8.8",)), ("10.239.254.254", ())])
def test_missing_dhcp_gateway_or_dns_is_rejected_before_route_changes(gateway, dns):
    configurator, _routes, _dns, events = make_configurator()
    values = config_args() | {"gateway": gateway, "dns_servers": dns}

    with pytest.raises(NetworkConfiguratorError):
        configurator.apply(**values)

    assert events == []
