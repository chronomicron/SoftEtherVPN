import ipaddress
import json
from types import SimpleNamespace

import pytest

from sentry.network_state import interface_mac, network_snapshot


def completed(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(stdout=stdout, returncode=returncode, stderr=stderr)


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


def test_network_snapshot_fails_closed_when_route_query_fails():
    def runner(argv):
        if "address" in argv:
            return completed("[]")
        return completed(returncode=2, stderr="route query failed")

    with pytest.raises(OSError, match="route query failed"):
        network_snapshot("vpn_vpngate", runner=runner, ip_command="ip")
