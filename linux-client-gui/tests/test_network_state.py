import ipaddress
import json
from types import SimpleNamespace

import pytest

from sentry.network_state import (
    interface_for_mac,
    interface_mac,
    linux_interface_name_for_nic,
    network_snapshot,
)


def completed(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)


def test_linux_interface_name_matches_softether_tap_naming_rules():
    assert linux_interface_name_for_nic(" VPNGate ") == "vpn_vpngate"
    assert linux_interface_name_for_nic("jp_adapter") == "vpn_jp_adapter"
    assert linux_interface_name_for_nic("VeryLongAdapterName") == "vpn_verylongada"


@pytest.mark.parametrize("nic_name", ["", "bad/name", "has spaces", "é"])
def test_linux_interface_name_rejects_unsafe_adapter_names(nic_name):
    with pytest.raises(OSError, match="cannot be mapped safely"):
        linux_interface_name_for_nic(nic_name)


def test_interface_mac_requires_exact_up_unicast_adapter():
    def runner(_argv):
        return completed(
            json.dumps(
                [{"ifname": "vpn_vpngate", "flags": ["UP"], "address": "5e:10:64:e0:57:57"}]
            )
        )

    assert interface_mac("vpn_vpngate", runner=runner, ip_command="ip") == bytes.fromhex(
        "5e1064e05757"
    )


def test_interface_for_mac_finds_exact_up_link_without_assuming_its_name():
    def runner(_argv):
        return completed(
            json.dumps(
                [
                    {"ifname": "eno1", "flags": ["UP"], "address": "f8:32:e4:70:2d:a7"},
                    {"ifname": "vpn_jp_adapter", "flags": ["UP"], "address": "5e:69:fb:15:75:a8"},
                    {"ifname": "custom_vpn_link", "flags": ["UP"], "address": "5e:10:64:e0:57:57"},
                ]
            )
        )

    assert interface_for_mac(
        bytes.fromhex("5e1064e05757"), runner=runner, ip_command="ip"
    ) == "custom_vpn_link"


@pytest.mark.parametrize(
    "devices",
    [
        [{"ifname": "vpn_vpngate", "flags": [], "address": "5e:10:64:e0:57:57"}],
        [
            {"ifname": "vpn_vpngate", "flags": ["UP"], "address": "5e:10:64:e0:57:57"},
            {"ifname": "other0", "flags": ["UP"], "address": "5e:10:64:e0:57:57"},
        ],
        [{"ifname": "vpn_vpngate", "flags": ["UP"], "address": "bad"}],
    ],
)
def test_interface_for_mac_fails_closed_when_link_is_down_ambiguous_or_malformed(devices):
    with pytest.raises(OSError):
        interface_for_mac(
            bytes.fromhex("5e1064e05757"),
            runner=lambda _argv: completed(json.dumps(devices)),
            ip_command="ip",
        )


@pytest.mark.parametrize(
    "flags,address",
    [([], "5e:10:64:e0:57:57"), (["UP"], "ff:ff:ff:ff:ff:ff"), (["UP"], "bad")],
)
def test_interface_mac_rejects_down_or_invalid_adapter(flags, address):
    def runner(_argv):
        return completed(
            json.dumps([{"ifname": "vpn_vpngate", "flags": flags, "address": address}])
        )

    with pytest.raises(OSError):
        interface_mac("vpn_vpngate", runner=runner, ip_command="ip")


def test_network_snapshot_excludes_only_matching_target_connected_route():
    def runner(argv):
        if argv[2:5] == ["-4", "address", "show"]:
            return completed(
                json.dumps(
                    [
                        {
                            "ifname": "vpn_vpngate",
                            "addr_info": [{"family": "inet", "local": "10.211.2.4", "prefixlen": 16}],
                        },
                        {
                            "ifname": "eno1",
                            "addr_info": [{"family": "inet", "local": "192.168.1.116", "prefixlen": 24}],
                        },
                    ]
                )
            )
        return completed(
            json.dumps(
                [
                    {"dst": "default", "dev": "eno1"},
                    {"dst": "10.211.0.0/16", "dev": "vpn_vpngate"},
                    {"dst": "10.88.0.0/16", "dev": "vpn_vpngate"},
                    {"dst": "192.168.1.0/24", "dev": "eno1"},
                ]
            )
        )

    assert network_snapshot("vpn_vpngate", runner=runner, ip_command="ip") == (
        ipaddress.IPv4Network("10.88.0.0/16"),
        ipaddress.IPv4Network("192.168.1.0/24"),
    )


def test_network_snapshot_ignores_only_sentry_marked_split_routes_on_vpn_link():
    def runner(argv):
        if "address" in argv:
            return completed("[]")
        return completed(json.dumps([
            {"dst": "0.0.0.0/1", "dev": "vpn_vpngate", "protocol": "200"},
            {"dst": "128.0.0.0/1", "dev": "vpn_vpngate", "protocol": "200"},
            {"dst": "0.0.0.0/1", "dev": "other0", "protocol": "static"},
            {"dst": "10.88.0.0/16", "dev": "vpn_vpngate", "protocol": "kernel"},
        ]))

    snapshot = network_snapshot(
        "vpn_vpngate", runner=runner, ip_command="ip", ignore_sentry_tunnel_routes=True
    )

    assert snapshot == (
        ipaddress.IPv4Network("0.0.0.0/1"),
        ipaddress.IPv4Network("10.88.0.0/16"),
    )


def test_network_snapshot_fails_closed_when_route_query_fails():
    def runner(argv):
        if "address" in argv:
            return completed("[]")
        return completed(returncode=2, stderr="route query failed")

    with pytest.raises(OSError, match="route query failed"):
        network_snapshot("vpn_vpngate", runner=runner, ip_command="ip")
