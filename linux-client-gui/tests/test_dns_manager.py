import subprocess
from pathlib import Path

import pytest

from sentry.dns_manager import DnsJournal, DnsManagerError, SystemdResolvedManager


class FakeResolved:
    def __init__(self):
        self.states = {
            "vpn_vpngate": {
                "dns": ("192.168.1.1",),
                "domain": ("home.arpa",),
                "default-route": False,
            }
        }
        self.commands = []
        self.fail_setting = None

    def __call__(self, argv):
        args = list(argv[1:])
        self.commands.append(args)
        setting, interface, *values = args
        state = self.states.setdefault(
            interface, {"dns": (), "domain": (), "default-route": False}
        )
        if setting == self.fail_setting and values:
            self.fail_setting = None
            return subprocess.CompletedProcess(argv, 1, "", "injected resolver failure")
        if setting in {"dns", "domain", "default-route"}:
            if not values:
                rendered = (
                    ("yes" if state[setting] else "no")
                    if setting == "default-route"
                    else " ".join(state[setting])
                )
                return subprocess.CompletedProcess(
                    argv, 0, f"Link 3 ({interface}): {rendered}\n", ""
                )
            if setting == "default-route":
                state[setting] = values[0] == "yes"
            else:
                state[setting] = () if values == [""] else tuple(values)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "unexpected command")


def make_manager(tmp_path: Path):
    resolved = FakeResolved()
    manager = SystemdResolvedManager(
        DnsJournal(tmp_path / "dns.json"),
        runner=resolved,
        resolvectl_command="resolvectl",
    )
    return manager, resolved


def test_apply_routes_all_dns_to_vpn_and_restores_previous_link_settings(tmp_path):
    manager, resolved = make_manager(tmp_path)

    manager.apply("vpn_vpngate", ["10.240.254.254", "8.8.8.8"])

    assert resolved.states["vpn_vpngate"] == {
        "dns": ("10.240.254.254", "8.8.8.8"),
        "domain": ("~.",),
        "default-route": True,
    }
    assert manager.journal.load() is not None

    assert manager.recover()

    assert resolved.states["vpn_vpngate"] == {
        "dns": ("192.168.1.1",),
        "domain": ("home.arpa",),
        "default-route": False,
    }
    assert manager.journal.load() is None


def test_failed_dns_apply_restores_previous_settings(tmp_path):
    manager, resolved = make_manager(tmp_path)
    resolved.fail_setting = "domain"

    with pytest.raises(DnsManagerError) as error:
        manager.apply("vpn_vpngate", ["10.240.254.254"])

    assert error.value.code == "dns_apply_failed"
    assert resolved.states["vpn_vpngate"] == {
        "dns": ("192.168.1.1",),
        "domain": ("home.arpa",),
        "default-route": False,
    }
    assert manager.journal.load() is None


@pytest.mark.parametrize("servers", [[], ["0.0.0.0"], ["224.0.0.1"], ["bad-ip"]])
def test_rejects_missing_or_unsafe_dns_server_list(tmp_path, servers):
    manager, resolved = make_manager(tmp_path)

    with pytest.raises(DnsManagerError):
        manager.apply("vpn_vpngate", servers)

    assert resolved.commands == []


def test_rejects_invalid_interface_before_resolver_commands(tmp_path):
    manager, resolved = make_manager(tmp_path)

    with pytest.raises(DnsManagerError) as error:
        manager.apply("vpn_vpngate;bad", ["10.240.254.254"])

    assert error.value.code == "invalid_interface"
    assert resolved.commands == []
