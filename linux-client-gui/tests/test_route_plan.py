import ipaddress

import pytest

from sentry.route_plan import RoutePlanError, plan_ipv4_tunnel_routes


def test_plan_pins_vpn_relay_to_physical_uplink_and_splits_ipv4_default():
    plan = plan_ipv4_tunnel_routes(
        relay_ip="219.100.37.104",
        underlay_gateway="192.168.1.1",
        underlay_interface="eno1",
        tunnel_gateway="10.239.254.254",
        tunnel_interface="vpn_vpngate",
        tunnel_subnet="10.239.0.0/16",
    )

    assert plan.relay_route == type(plan.relay_route)(
        ipaddress.IPv4Network("219.100.37.104/32"),
        ipaddress.IPv4Address("192.168.1.1"),
        "eno1",
    )
    assert [route.destination for route in plan.tunnel_routes] == [
        ipaddress.IPv4Network("0.0.0.0/1"),
        ipaddress.IPv4Network("128.0.0.0/1"),
    ]
    assert all(route.gateway == ipaddress.IPv4Address("10.239.254.254") for route in plan.tunnel_routes)
    assert all(route.interface == "vpn_vpngate" for route in plan.tunnel_routes)
    assert plan.preserves_existing_default_route


@pytest.mark.parametrize(
    "overrides",
    [
        {"relay_ip": "not-ip"},
        {"underlay_gateway": "0.0.0.0"},
        {"underlay_interface": "eno1;ip route flush"},
        {"tunnel_interface": "eno1"},
        {"tunnel_gateway": "10.240.254.254"},
        {"tunnel_subnet": "not-a-network"},
        {"tunnel_subnet": "10.239.0.0/31"},
    ],
)
def test_rejects_invalid_or_ambiguous_route_inputs(overrides):
    values = {
        "relay_ip": "219.100.37.104",
        "underlay_gateway": "192.168.1.1",
        "underlay_interface": "eno1",
        "tunnel_gateway": "10.239.254.254",
        "tunnel_interface": "vpn_vpngate",
        "tunnel_subnet": "10.239.0.0/16",
    }
    values.update(overrides)

    with pytest.raises(RoutePlanError):
        plan_ipv4_tunnel_routes(**values)
