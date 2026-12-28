import json
import ipaddress
import subprocess
from pathlib import Path

import pytest

from sentry.route_manager import (
    IPv4RouteManager,
    RouteJournal,
    RouteManagerError,
    SENTRY_ROUTE_PROTOCOL,
)


class FakeIp:
    def __init__(self, gateway="192.168.1.1"):
        self.gateway = gateway
        self.routes = {}
        self.commands = []
        self.fail_add_destination = None
        self.lookup_overrides = {}

    def __call__(self, argv):
        command = list(argv[1:])
        self.commands.append(command)
        if command[:4] == ["-j", "-4", "route", "get"]:
            target = command[4]
            route = self.lookup_overrides.get(target)
            if route is None:
                target_address = ipaddress.IPv4Address(target)
                selected = None
                for destination, entries in self.routes.items():
                    network = ipaddress.IPv4Network(destination, strict=False)
                    if (
                        target_address in network
                        and entries
                        and (selected is None or network.prefixlen > selected[0])
                    ):
                        selected = (network.prefixlen, entries[0])
                route = selected[1] if selected else {"dev": "eno1", "gateway": self.gateway}
            route_gateway = route.get("gateway")
            route = {"dev": route["dev"], "dst": target}
            if route_gateway is not None:
                route["gateway"] = route_gateway
            return subprocess.CompletedProcess(argv, 0, json.dumps([route]), "")
        if command[:5] == ["-j", "-4", "route", "show", "exact"]:
            destination = command[5]
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps(self.routes.get(destination, [])),
                "",
            )
        if command[:3] == ["-4", "route", "add"]:
            destination = command[3]
            if destination == self.fail_add_destination:
                return subprocess.CompletedProcess(argv, 2, "", "injected add failure")
            via = command.index("via") if "via" in command else None
            gateway = command[via + 1] if via is not None else None
            device = command[command.index("dev") + 1]
            protocol = command[command.index("proto") + 1]
            self.routes[destination] = [
                {
                    "dst": destination,
                    "gateway": gateway,
                    "dev": device,
                    "protocol": protocol,
                }
            ]
            return subprocess.CompletedProcess(argv, 0, "", "")
        if command[:3] == ["-4", "route", "del"]:
            destination = command[3]
            self.routes.pop(destination, None)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 2, "", f"unexpected command {command}")


def make_manager(tmp_path: Path, runner=None):
    fake_ip = runner or FakeIp()
    manager = IPv4RouteManager(
        RouteJournal(tmp_path / "routes.json"), runner=fake_ip, ip_command="ip"
    )
    return manager, fake_ip


def plan_args():
    return {
        "relay_ip": "219.100.37.104",
        "tunnel_gateway": "10.239.254.254",
        "tunnel_interface": "vpn_vpngate",
        "tunnel_subnet": "10.239.0.0/16",
    }


def test_apply_and_recover_only_the_three_owned_routes(tmp_path):
    manager, fake_ip = make_manager(tmp_path)

    plan = manager.apply_for_tunnel(**plan_args())

    assert len(fake_ip.routes) == 3
    assert [command[3] for command in fake_ip.commands if command[:3] == ["-4", "route", "add"]] == [
        "219.100.37.104/32",
        "0.0.0.0/1",
        "128.0.0.0/1",
    ]
    assert all(
        route[0]["protocol"] == str(SENTRY_ROUTE_PROTOCOL)
        for route in fake_ip.routes.values()
    )
    assert manager.journal.load() == plan.apply_order

    assert manager.recover()

    assert fake_ip.routes == {}
    assert manager.journal.load() is None
    delete_destinations = [
        command[3] for command in fake_ip.commands if command[:3] == ["-4", "route", "del"]
    ]
    assert delete_destinations == ["128.0.0.0/1", "0.0.0.0/1", "219.100.37.104/32"]


def test_journaled_routes_present_checks_live_owned_routes(tmp_path):
    manager, fake_ip = make_manager(tmp_path)
    manager.apply_for_tunnel(**plan_args())

    assert manager.journaled_routes_present() is True

    fake_ip.routes.pop("0.0.0.0/1")

    assert manager.journaled_routes_present() is False
    assert manager.journal.load() is not None


def test_on_link_relay_route_is_added_without_gateway(tmp_path):
    manager, fake_ip = make_manager(tmp_path, FakeIp(gateway=None))

    manager.apply_for_tunnel(**plan_args())

    first_add = next(
        command
        for command in fake_ip.commands
        if command[:3] == ["-4", "route", "add"]
    )
    assert first_add == [
        "-4",
        "route",
        "add",
        "219.100.37.104/32",
        "dev",
        "eno1",
        "proto",
        str(SENTRY_ROUTE_PROTOCOL),
    ]


def test_preexisting_route_is_never_replaced_or_journaled(tmp_path):
    manager, fake_ip = make_manager(tmp_path)
    fake_ip.routes["0.0.0.0/1"] = [{"dst": "0.0.0.0/1", "dev": "other0", "protocol": "static"}]

    with pytest.raises(RouteManagerError) as error:
        manager.apply_for_tunnel(**plan_args())

    assert error.value.code == "route_conflict"
    assert "ip -4 route show exact 0.0.0.0/1" in str(error.value)
    assert fake_ip.routes["0.0.0.0/1"][0]["dev"] == "other0"
    assert manager.journal.load() is None


def test_path_verification_failure_rolls_back_all_routes(tmp_path):
    manager, fake_ip = make_manager(tmp_path)
    fake_ip.lookup_overrides["1.1.1.1"] = {"dev": "eno1", "gateway": "192.168.1.1"}

    with pytest.raises(RouteManagerError) as error:
        manager.apply_for_tunnel(**plan_args())

    assert error.value.code == "route_path_verify_failed"
    assert "Public IPv4 route lookup" in str(error.value)
    assert fake_ip.routes == {}
    assert manager.journal.load() is None


def test_path_verification_checks_relay_underlay_and_public_tunnel_paths(tmp_path):
    manager, fake_ip = make_manager(tmp_path)

    manager.apply_for_tunnel(**plan_args())

    route_lookups = [
        command[4]
        for command in fake_ip.commands
        if command[:4] == ["-j", "-4", "route", "get"]
    ]
    assert route_lookups == ["219.100.37.104", "219.100.37.104", "1.1.1.1"]
    assert len(fake_ip.routes) == 3


def test_partial_apply_failure_rolls_back_routes_and_clears_journal(tmp_path):
    manager, fake_ip = make_manager(tmp_path)
    fake_ip.fail_add_destination = "0.0.0.0/1"

    with pytest.raises(RouteManagerError) as error:
        manager.apply_for_tunnel(**plan_args())

    assert error.value.code == "route_apply_failed"
    assert fake_ip.routes == {}
    assert manager.journal.load() is None


def test_recovery_refuses_to_delete_route_whose_identity_changed(tmp_path):
    manager, fake_ip = make_manager(tmp_path)
    manager.apply_for_tunnel(**plan_args())
    fake_ip.routes["0.0.0.0/1"] = [
        {"dst": "0.0.0.0/1", "dev": "different0", "protocol": str(SENTRY_ROUTE_PROTOCOL)}
    ]

    with pytest.raises(RouteManagerError) as error:
        manager.recover()

    assert error.value.code == "route_ownership_lost"
    assert manager.journal.load() is not None
    assert fake_ip.routes["0.0.0.0/1"][0]["dev"] == "different0"


def test_route_journal_rejects_unsupported_destination(tmp_path):
    journal = RouteJournal(tmp_path / "routes.json")
    journal.path.write_text(
        json.dumps(
            {
                "version": 1,
                "routes": [
                    {"destination": "1.2.3.4/32", "gateway": "192.168.1.1", "interface": "eno1"},
                    {"destination": "10.0.0.0/8", "gateway": "10.1.0.1", "interface": "vpn_vpngate"},
                    {"destination": "128.0.0.0/1", "gateway": "10.1.0.1", "interface": "vpn_vpngate"},
                ],
            }
        )
    )

    with pytest.raises(RouteManagerError) as error:
        journal.load()

    assert error.value.code == "route_journal_invalid"
