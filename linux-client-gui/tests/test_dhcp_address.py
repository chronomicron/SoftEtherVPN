import ipaddress
import json

import pytest

from sentry.dhcp_address import (
    AddressRecord,
    AddressJournal,
    AddressManagerError,
    DhcpAddressManager,
)
from sentry.dhcp_client import DhcpLeaseGrant
from sentry.lease import IPv4Lease

INTERFACE = "vpn_vpngate"
ADDRESS = ipaddress.IPv4Interface("10.211.2.4/16")
SERVER = ipaddress.IPv4Address("10.211.254.254")


class Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeIpRunner:
    def __init__(self, journal=None):
        self.addresses = set()
        self.calls = []
        self.journal = journal
        self.fail_apply = False
        self.missing_device = False
        self.states_seen = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if "address" in argv and "show" in argv:
            if self.missing_device:
                return Result(1, stderr=f'Device "{INTERFACE}" does not exist.')
            entries = [
                {"family": "inet", "local": str(address.ip), "prefixlen": address.network.prefixlen}
                for address in sorted(self.addresses, key=str)
            ]
            return Result(stdout=json.dumps([{"ifname": INTERFACE, "addr_info": entries}]))
        if "replace" in argv:
            if self.journal is not None:
                record = self.journal.load()
                self.states_seen.append(record.state if record else None)
            if self.fail_apply:
                return Result(1, stderr="injected apply failure")
            address = ipaddress.IPv4Interface(argv[argv.index("replace") + 1])
            self.addresses.add(address)
            return Result()
        if "del" in argv:
            if self.journal is not None:
                record = self.journal.load()
                self.states_seen.append(record.state if record else None)
            address = ipaddress.IPv4Interface(argv[argv.index("del") + 1])
            self.addresses.discard(address)
            return Result()
        raise AssertionError(f"unexpected ip command: {argv}")


def grant(address=ADDRESS, server=SERVER, lifetime=3600):
    return DhcpLeaseGrant(IPv4Lease(address, lifetime), server)


def test_apply_journals_intent_before_ip_change_and_sets_expiry(tmp_path):
    journal = AddressJournal(tmp_path / "state" / "dhcp.json")
    runner = FakeIpRunner(journal)
    manager = DhcpAddressManager(journal, runner=runner)

    record = manager.apply(INTERFACE, grant())

    assert record.state == "active"
    assert runner.states_seen == ["applying"]
    assert runner.addresses == {ADDRESS}
    assert runner.calls[0][-4:] == ["valid_lft", "3600", "preferred_lft", "3600"]
    assert journal.path.stat().st_mode & 0o777 == 0o600


def test_release_is_idempotent_and_removes_only_the_journaled_address(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    runner = FakeIpRunner(journal)
    manager = DhcpAddressManager(journal, runner=runner)
    manager.apply(INTERFACE, grant())

    assert manager.release() is True
    assert manager.release() is False
    assert runner.addresses == set()
    assert journal.load() is None
    assert "releasing" in runner.states_seen


def test_recovery_undoes_interrupted_apply_record(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    runner = FakeIpRunner(journal)
    lease_grant = grant()
    journal.save(
        AddressRecord(
            "applying",
            INTERFACE,
            lease_grant.lease.address,
            lease_grant.server_identifier,
            lease_grant.lease.lifetime_seconds,
        )
    )
    runner.addresses.add(ADDRESS)
    manager = DhcpAddressManager(journal, runner=runner)

    assert manager.recover() is True
    assert runner.addresses == set()
    assert journal.load() is None


def test_recovery_clears_journal_when_softether_adapter_is_gone(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    runner = FakeIpRunner(journal)
    journal.save(
        AddressRecord("active", INTERFACE, ADDRESS, SERVER, 3600)
    )
    runner.missing_device = True
    manager = DhcpAddressManager(journal, runner=runner)

    assert manager.recover() is True
    assert journal.load() is None
    assert all("del" not in call for call in runner.calls)


def test_failed_apply_keeps_write_ahead_record_for_recovery(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    runner = FakeIpRunner(journal)
    runner.fail_apply = True
    manager = DhcpAddressManager(journal, runner=runner)

    with pytest.raises(AddressManagerError) as error:
        manager.apply(INTERFACE, grant())

    assert error.value.code == "address_apply_failed"
    assert journal.load().state == "applying"
    assert manager.recover() is True
    assert journal.load() is None


def test_refuses_different_address_when_journal_has_owned_state(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    runner = FakeIpRunner(journal)
    manager = DhcpAddressManager(journal, runner=runner)
    manager.apply(INTERFACE, grant())

    with pytest.raises(AddressManagerError) as error:
        manager.apply(INTERFACE, grant(ipaddress.IPv4Interface("10.211.2.5/16")))

    assert error.value.code == "journal_conflict"
    assert len(runner.calls) == 2


def test_rejects_corrupt_journal_without_running_ip(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    journal.path.write_text('{"version": 1, "state": "active"}', encoding="utf-8")
    runner = FakeIpRunner(journal)
    manager = DhcpAddressManager(journal, runner=runner)

    with pytest.raises(AddressManagerError) as error:
        manager.release()

    assert error.value.code == "journal_invalid"
    assert runner.calls == []


def test_journal_rejects_path_traversal_interface(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")
    journal.path.write_text(
        json.dumps(
            {
                "version": 1,
                "state": "active",
                "interface": "../../eno1",
                "address": "10.211.2.4/16",
                "server_identifier": "10.211.254.254",
                "lifetime_seconds": 3600,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(AddressManagerError) as error:
        journal.load()

    assert error.value.code == "journal_invalid"


def test_failed_address_verification_keeps_recovery_record(tmp_path):
    journal = AddressJournal(tmp_path / "dhcp.json")

    class MissingAddressRunner(FakeIpRunner):
        def __call__(self, argv):
            if "show" in argv:
                self.calls.append(list(argv))
                return Result(stdout=json.dumps([{"ifname": INTERFACE, "addr_info": []}]))
            return super().__call__(argv)

    runner = MissingAddressRunner(journal)
    manager = DhcpAddressManager(journal, runner=runner)

    with pytest.raises(AddressManagerError) as error:
        manager.apply(INTERFACE, grant())

    assert error.value.code == "address_verify_failed"
    assert journal.load().state == "applying"
