import json

from sentry.dhclient_address_hook import handle_dhclient_event


ADDRESS_OUTPUT = json.dumps(
    [
        {
            "ifname": "eno1",
            "addr_info": [{"family": "inet", "local": "192.168.1.116", "prefixlen": 24}],
        },
        {"ifname": "vpn_vpngate", "addr_info": []},
    ]
)
ROUTE_OUTPUT = json.dumps(
    [
        {"dst": "default", "dev": "eno1"},
        {"dst": "192.168.1.0/24", "dev": "eno1"},
    ]
)


class FakeIpRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(argv)
        if argv[1:] == ["-j", "-4", "address", "show"]:
            return Result(0, ADDRESS_OUTPUT)
        if argv[1:] == ["-j", "-4", "route", "show", "table", "main"]:
            return Result(0, ROUTE_OUTPUT)
        return Result(0, "")


class Result:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def lease_environment(**overrides):
    values = {
        "reason": "BOUND",
        "interface": "vpn_vpngate",
        "new_ip_address": "10.211.1.152",
        "new_subnet_mask": "255.255.0.0",
        "new_dhcp_lease_time": "3600",
        "SOFTETHER_VPN_RELAY_IP": "115.179.206.241",
        "new_routers": "10.211.254.254",
        "new_domain_name_servers": "10.211.254.254 8.8.8.8",
    }
    values.update(overrides)
    return values


def test_bound_applies_only_the_vpn_address_and_subnet():
    runner = FakeIpRunner()

    result = handle_dhclient_event(lease_environment(), runner=runner)

    assert result["ok"] is True
    assert result["address"] == "10.211.1.152/16"
    assert runner.calls[-1] == [
        "/usr/sbin/ip",
        "-4",
        "address",
        "replace",
        "10.211.1.152/16",
        "dev",
        "vpn_vpngate",
    ]
    assert not any(
        "route" in call and any(action in call for action in ("add", "del", "replace"))
        for call in runner.calls
    )
    assert not any("resolv" in call for call in runner.calls)


def test_address_overlapping_local_network_is_refused():
    runner = FakeIpRunner()
    environment = lease_environment(
        new_ip_address="192.168.1.80",
        new_subnet_mask="255.255.255.0",
    )

    result = handle_dhclient_event(environment, runner=runner)

    assert result["ok"] is False
    assert result["code"] == "subnet_overlap"
    assert not any("replace" in call for call in runner.calls)


def test_address_subnet_overlapping_relay_is_refused():
    runner = FakeIpRunner()
    environment = lease_environment(
        new_ip_address="115.179.206.242",
        new_subnet_mask="255.255.255.240",
    )

    result = handle_dhclient_event(environment, runner=runner)

    assert result["ok"] is False
    assert result["code"] == "relay_subnet_overlap"
    assert not any("replace" in call for call in runner.calls)


def test_noncontiguous_or_unreasonable_mask_is_refused():
    runner = FakeIpRunner()

    result = handle_dhclient_event(
        lease_environment(new_subnet_mask="255.0.255.0"), runner=runner
    )

    assert result["ok"] is False
    assert result["code"] == "invalid_lease"
    assert not any("replace" in call for call in runner.calls)


def test_release_removes_only_the_previous_lease_address():
    runner = FakeIpRunner()
    environment = {
        "reason": "RELEASE",
        "interface": "vpn_vpngate",
        "old_ip_address": "10.211.1.152",
        "old_subnet_mask": "255.255.0.0",
    }

    result = handle_dhclient_event(environment, runner=runner)

    assert result["ok"] is True
    assert runner.calls == [
        [
            "/usr/sbin/ip",
            "-4",
            "address",
            "del",
            "10.211.1.152/16",
            "dev",
            "vpn_vpngate",
        ]
    ]


def test_other_interface_or_dhclient_reason_cannot_modify_an_address():
    runner = FakeIpRunner()

    wrong_interface = handle_dhclient_event(
        lease_environment(interface="eno1"), runner=runner
    )
    ignored_reason = handle_dhclient_event(
        lease_environment(reason="BOUND6"), runner=runner
    )

    assert wrong_interface["code"] == "wrong_interface"
    assert ignored_reason["ok"] is True
    assert runner.calls == []
