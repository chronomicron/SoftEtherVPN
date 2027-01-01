from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from sentry.firewall_manager import (
    FirewallJournal,
    FirewallManagerError,
    FirewallRecord,
    FirewallTableManager,
    OWNERSHIP_PREFIX,
    _validate_live_table_structure,
)
from sentry.firewall_policy import SENTRY_TABLE
from sentry.firewall_preflight import FirewallPreflightError


NFT_FIXTURE_DIR = Path(__file__).parent / "fixtures" / "nftables"


def live_table_fixture(comment: str | None) -> str:
    document = json.loads((NFT_FIXTURE_DIR / "softether_sentry_schema_v1.json").read_text())
    for entry in document["nftables"]:
        if "table" in entry:
            entry["table"]["comment"] = comment
    return json.dumps(document)


class FakeNftRunner:
    def __init__(self):
        self.table_comment: str | None = None
        self.table_rules: str | None = None
        self.fail_check = False
        self.fail_apply = False
        self.unowned_table = False
        self.extra_tables: dict[str, str] = {}
        self.table_json_override: str | None = None
        self.commands: list[tuple[tuple[str, ...], str | None]] = []

    def __call__(self, argv, input_text=None):
        command = tuple(argv)
        self.commands.append((command, input_text))
        if command == ("/usr/sbin/nft", "--check", "--file", "-"):
            return subprocess.CompletedProcess(
                argv, 1 if self.fail_check else 0, "", "synthetic syntax error" if self.fail_check else ""
            )
        if command == ("/usr/sbin/nft", "--file", "-"):
            if self.fail_apply:
                return subprocess.CompletedProcess(argv, 1, "", "synthetic apply error")
            assert input_text is not None
            match = re.search(r'comment "([^"]+)"', input_text)
            assert match is not None
            self.table_comment = match.group(1)
            self.table_rules = input_text
            return subprocess.CompletedProcess(argv, 0, "", "")
        if command == ("/usr/sbin/nft", "--json", "list", "tables"):
            entries = []
            if self.table_comment is not None or self.unowned_table:
                entries.append({"table": {
                    "family": "inet", "name": SENTRY_TABLE, "comment": self.table_comment,
                }})
            entries.extend(
                {"table": {"family": "inet", "name": name, "comment": comment}}
                for name, comment in self.extra_tables.items()
            )
            return subprocess.CompletedProcess(argv, 0, json.dumps({"nftables": entries}), "")
        if command == ("/usr/sbin/nft", "--json", "list", "table", "inet", SENTRY_TABLE):
            if self.table_comment is None and not self.unowned_table:
                return subprocess.CompletedProcess(argv, 1, "", "No such file or directory")
            raw = self.table_json_override or live_table_fixture(self.table_comment)
            return subprocess.CompletedProcess(argv, 0, raw, "")
        if command == ("/usr/sbin/nft", "list", "table", "inet", SENTRY_TABLE):
            if self.table_rules is None:
                return subprocess.CompletedProcess(argv, 1, "", "No such file or directory")
            return subprocess.CompletedProcess(argv, 0, self.table_rules, "")
        if command[:4] == ("/usr/sbin/nft", "delete", "table", "inet"):
            if command[4] == SENTRY_TABLE:
                self.table_comment = None
                self.table_rules = None
            else:
                self.extra_tables.pop(command[4], None)
            return subprocess.CompletedProcess(argv, 0, "", "")
        raise AssertionError(f"Unexpected nft command: {command}")


def make_manager(tmp_path, runner=None, preflight=None):
    journal = FirewallJournal(tmp_path / "firewall.json")
    return (
        FirewallTableManager(
            journal,
            runner=runner or FakeNftRunner(),
            preflight=preflight or (lambda: None),
        ),
        journal,
    )


def apply_args():
    return {
        "underlay_interface": "enp0s8",
        "tunnel_interface": "vpn_vpngate",
        "relay_ip": "219.100.37.118",
        "relay_port": 443,
    }


def journal_record(state="active", digest="a" * 64):
    return FirewallRecord(state, digest, f"{OWNERSHIP_PREFIX}; instance={'b' * 32}", "c" * 64)


@pytest.mark.parametrize(
    "fixture_name",
    ["softether_sentry_schema_v1.json", "softether_sentry_schema_v2.json"],
)
def test_nft_json_schema_fixtures_have_the_expected_structure(fixture_name):
    raw = (NFT_FIXTURE_DIR / fixture_name).read_text(encoding="utf-8")

    assert re.fullmatch(r"[a-f0-9]{64}", _validate_live_table_structure(raw))


def test_nft_json_structural_digest_ignores_version_metadata_and_handles():
    first = (NFT_FIXTURE_DIR / "softether_sentry_schema_v1.json").read_text(encoding="utf-8")
    second = (NFT_FIXTURE_DIR / "softether_sentry_schema_v2.json").read_text(encoding="utf-8")

    assert _validate_live_table_structure(first) == _validate_live_table_structure(second)


def test_nft_json_structural_validation_rejects_changed_chain_policy():
    document = json.loads(
        (NFT_FIXTURE_DIR / "softether_sentry_schema_v1.json").read_text(encoding="utf-8")
    )
    next(entry["chain"] for entry in document["nftables"] if entry.get("chain", {}).get("name") == "output")["policy"] = "accept"

    with pytest.raises(FirewallManagerError, match="unexpected output chain policy"):
        _validate_live_table_structure(json.dumps(document))


def test_nft_json_structural_validation_rejects_relay_rule_without_root_uid():
    document = json.loads(
        (NFT_FIXTURE_DIR / "softether_sentry_schema_v1.json").read_text(encoding="utf-8")
    )
    relay_rule = next(
        entry["rule"]
        for entry in document["nftables"]
        if entry.get("rule") and "VPN relay TCP" in json.dumps(entry["rule"])
    )
    relay_rule["expr"] = [
        item for item in relay_rule["expr"]
        if not (isinstance(item, dict) and "match" in item)
    ]

    with pytest.raises(FirewallManagerError, match="root-only VPN relay TCP"):
        _validate_live_table_structure(json.dumps(document))


def test_apply_checks_and_loads_fixed_policy_then_records_owner(tmp_path):
    runner = FakeNftRunner()
    preflights = []
    manager, journal = make_manager(tmp_path, runner, lambda: preflights.append("checked"))

    record = manager.apply_connected_policy(**apply_args())

    assert record.state == "active"
    assert len(record.rules_sha256) == 64
    assert preflights == ["checked"]
    assert runner.table_comment == record.ownership_comment
    assert [command for command, _input in runner.commands[:3]] == [
        ("/usr/sbin/nft", "--json", "list", "tables"),
        ("/usr/sbin/nft", "--check", "--file", "-"),
        ("/usr/sbin/nft", "--file", "-"),
    ]
    assert journal.load() == record
    assert record.underlay_interface == "enp0s8"
    assert record.tunnel_interface == "vpn_vpngate"
    assert record.relay_ip == "219.100.37.118"
    assert record.relay_port == 443


def test_inspect_status_reports_inactive_and_possible_direct_egress_without_writes(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)

    status = manager.inspect_status()

    assert status.state == "inactive"
    assert "may leave outside the VPN" in status.detail
    assert "not assessed" in status.detail
    assert journal.load() is None
    assert all(command[0][1:3] == ("--json", "list") for command in runner.commands)


def test_inspect_status_reports_active_only_for_matching_journal_and_table(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())
    journal_before = journal.load()

    status = manager.inspect_status()

    assert status.state == "active"
    assert "boot lockdown" in status.detail
    assert status.release_available is True
    assert journal.load() == journal_before


def test_inspect_status_accepts_nft_display_handles_and_named_filter_priority(tmp_path):
    runner = FakeNftRunner()
    manager, _journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())
    assert runner.table_rules is not None
    runner.table_rules = runner.table_rules.replace(
        "priority -10", "priority filter - 10"
    )
    runner.table_rules = runner.table_rules.replace(
        "meta l4proto ipv6-icmp icmpv6 type", "icmpv6 type"
    )
    runner.table_rules = runner.table_rules.replace("\n    chain input {", "\n    chain input { # handle 12")

    status = manager.inspect_status()

    assert status.state == "active"


def test_inspect_status_reports_unknown_for_missing_or_foreign_table(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    journal.save(journal_record())

    assert manager.inspect_status().state == "unknown"
    assert "table is missing" in manager.inspect_status().detail

    runner.table_comment = "Administrator-owned table"
    assert manager.inspect_status().state == "unknown"
    assert "ownership marker" in manager.inspect_status().detail


def test_inspect_status_reports_unknown_when_live_rules_change_and_keeps_release_available(tmp_path):
    runner = FakeNftRunner()
    manager, _journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())
    assert runner.table_rules is not None
    runner.table_rules = runner.table_rules.replace("policy drop", "policy accept", 1)

    status = manager.inspect_status()

    assert status.state == "unknown"
    assert "Live rules differ" in status.detail
    assert status.release_available is True
    assert manager.release() is True


def test_inspect_status_reports_unknown_if_table_inspection_fails(tmp_path):
    class FailedNftRunner:
        def __call__(self, argv, input_text=None):
            return subprocess.CompletedProcess(argv, 1, "", "permission denied")

    manager, _journal = make_manager(tmp_path, FailedNftRunner())
    status = manager.inspect_status()

    assert status.state == "unknown"
    assert "permission denied" in status.detail


def test_legacy_journal_is_unknown_but_owned_table_can_still_be_released(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    record = manager.apply_connected_policy(**apply_args())
    journal.path.write_text(
        json.dumps({
            "version": 1,
            "state": "active",
            "rules_sha256": record.rules_sha256,
            "ownership_comment": record.ownership_comment,
        }),
        encoding="utf-8",
    )

    status = manager.inspect_status()

    assert status.state == "unknown"
    assert "predates live-rule verification" in status.detail
    assert status.release_available is True
    assert manager.release() is True


def test_preflight_refusal_does_not_create_journal_or_run_nft(tmp_path):
    runner = FakeNftRunner()

    def refuse():
        raise FirewallPreflightError("active UFW")

    manager, journal = make_manager(tmp_path, runner, refuse)

    with pytest.raises(FirewallManagerError, match="active UFW") as error:
        manager.apply_connected_policy(**apply_args())

    assert error.value.code == "preflight_refused"
    assert runner.commands == []
    assert journal.load() is None


def test_invalid_policy_does_not_run_preflight_or_nft(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(FirewallManagerError) as error:
        manager.apply_connected_policy(**{**apply_args(), "tunnel_interface": "bad name"})

    assert error.value.code == "invalid_policy"
    assert runner.commands == []
    assert journal.load() is None


def test_syntax_failure_does_not_create_journal_or_apply(tmp_path):
    runner = FakeNftRunner()
    runner.fail_check = True
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(FirewallManagerError, match="synthetic syntax error"):
        manager.apply_connected_policy(**apply_args())

    assert [command for command, _input in runner.commands] == [
        ("/usr/sbin/nft", "--json", "list", "tables"),
        ("/usr/sbin/nft", "--check", "--file", "-"),
    ]
    assert journal.load() is None


def test_apply_refuses_unowned_sentry_table_name_without_replacing_it(tmp_path):
    runner = FakeNftRunner()
    runner.unowned_table = True
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(FirewallManagerError, match="table name is already in use") as error:
        manager.apply_connected_policy(**apply_args())

    assert error.value.code == "table_conflict"
    assert runner.table_comment is None
    assert runner.unowned_table is True
    assert journal.load() is None


@pytest.mark.parametrize(
    "owner_comment",
    [
        f"{OWNERSHIP_PREFIX}; instance={'d' * 32}",
        f"SoftEther Sentry connected lockdown {'d' * 32}",
    ],
)
def test_orphaned_owned_table_can_be_reset_by_exact_owner_label(tmp_path, owner_comment):
    runner = FakeNftRunner()
    runner.table_comment = owner_comment
    runner.table_rules = f'table inet {SENTRY_TABLE} {{ comment "{owner_comment}" }}\n'
    manager, journal = make_manager(tmp_path, runner)

    status = manager.inspect_status()

    assert status.state == "unknown"
    assert status.repair_available is True
    assert status.orphaned_owned_table is True
    assert manager.reset_orphaned_owned_tables() == (SENTRY_TABLE,)
    assert runner.table_comment is None
    assert journal.load() is None


def test_orphaned_unowned_table_cannot_be_reset(tmp_path):
    runner = FakeNftRunner()
    runner.unowned_table = True
    manager, _journal = make_manager(tmp_path, runner)

    assert manager.reset_orphaned_owned_tables() == ()

    assert runner.unowned_table is True


def test_repair_reset_removes_all_project_owned_orphaned_tables(tmp_path):
    runner = FakeNftRunner()
    runner.extra_tables = {
        "softether_sentry_old": f"{OWNERSHIP_PREFIX}; instance={'1' * 32}",
        "softether_sentry_older": f"{OWNERSHIP_PREFIX}; instance={'2' * 32}",
        "unrelated_table": "owner=AnotherProject; component=Firewall; instance=abc",
    }
    manager, _journal = make_manager(tmp_path, runner)

    status = manager.inspect_status()

    assert status.orphaned_owned_table is True
    assert "2 orphaned table(s)" in status.detail
    assert manager.reset_orphaned_owned_tables() == (
        "softether_sentry_old",
        "softether_sentry_older",
    )
    assert runner.extra_tables == {
        "unrelated_table": "owner=AnotherProject; component=Firewall; instance=abc"
    }


def test_repair_reset_preserves_journaled_current_table_and_cleans_extra_instances(tmp_path):
    runner = FakeNftRunner()
    record = journal_record()
    runner.table_comment = record.ownership_comment
    runner.table_rules = f'table inet {SENTRY_TABLE} {{ comment "{record.ownership_comment}" }}\n'
    runner.extra_tables = {
        "softether_sentry_old": f"{OWNERSHIP_PREFIX}; instance={'3' * 32}"
    }
    manager, journal = make_manager(tmp_path, runner)
    journal.save(record)

    assert manager.reset_orphaned_owned_tables() == ("softether_sentry_old",)
    assert runner.table_comment == record.ownership_comment
    assert journal.load() == record
    assert runner.extra_tables == {}


def test_failed_apply_with_no_table_clears_prepared_journal(tmp_path):
    runner = FakeNftRunner()
    runner.fail_apply = True
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(FirewallManagerError, match="synthetic apply error"):
        manager.apply_connected_policy(**apply_args())

    assert journal.load() is None


def test_post_apply_rule_verification_failure_keeps_owned_table_releasable(tmp_path):
    class ChangedAfterApplyRunner(FakeNftRunner):
        def __call__(self, argv, input_text=None):
            result = super().__call__(argv, input_text)
            if tuple(argv) == ("/usr/sbin/nft", "--file", "-"):
                assert self.table_rules is not None
                self.table_rules += "\\n    # simulated nft rendering difference\\n"
            return result

    runner = ChangedAfterApplyRunner()
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(FirewallManagerError) as error:
        manager.apply_connected_policy(**apply_args())

    pending = journal.load()
    assert error.value.code == "rules_verify_failed"
    assert "fail-closed recovery" in str(error.value)
    assert pending is not None and pending.state == "applying"
    assert runner.table_comment == pending.ownership_comment
    status = manager.inspect_status()
    assert status.state == "unknown"
    assert status.release_available is True
    assert manager.release() is True
    assert journal.load() is None


def test_recover_verifies_owned_table_and_promotes_applying_record(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    active = manager.apply_connected_policy(**apply_args())
    journal.save(
        FirewallRecord(
            "applying", active.rules_sha256,
            active.ownership_comment, active.effective_rules_sha256,
        )
    )

    recovered = manager.recover()

    assert recovered == FirewallRecord(
        "active", active.rules_sha256, active.ownership_comment, active.effective_rules_sha256
    )
    assert journal.load() == recovered


def test_missing_owned_table_can_be_repaired_from_matching_saved_policy(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    original = manager.apply_connected_policy(**apply_args())
    runner.table_comment = None
    runner.table_rules = None

    status = manager.inspect_status()
    assert status.state == "unknown"
    assert status.release_available is True
    assert status.repair_available is True

    repaired = manager.repair_missing_table(**apply_args())

    assert repaired.state == "active"
    assert repaired.ownership_comment == original.ownership_comment
    assert manager.inspect_status().state == "active"
    assert journal.load() == repaired


def test_missing_table_repair_refuses_changed_vpn_path(tmp_path):
    runner = FakeNftRunner()
    manager, _journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())
    runner.table_comment = None
    runner.table_rules = None

    with pytest.raises(FirewallManagerError) as error:
        manager.repair_missing_table(**{**apply_args(), "underlay_interface": "enp0s9"})

    assert error.value.code == "repair_path_changed"
    assert runner.table_comment is None


def test_crash_before_nft_apply_leaves_releasable_stale_journal(tmp_path):
    class CrashBeforeApplyRunner(FakeNftRunner):
        def __call__(self, argv, input_text=None):
            if tuple(argv) == ("/usr/sbin/nft", "--file", "-"):
                raise SystemExit("simulated process crash after journal write")
            return super().__call__(argv, input_text)

    runner = CrashBeforeApplyRunner()
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(SystemExit, match="simulated process crash"):
        manager.apply_connected_policy(**apply_args())

    pending = journal.load()
    assert pending is not None and pending.state == "applying"
    assert runner.table_comment is None
    with pytest.raises(FirewallManagerError) as error:
        manager.recover()
    assert error.value.code == "table_missing"
    assert manager.inspect_status().state == "unknown"
    assert manager.release() is False
    assert journal.load() is None


def test_crash_after_nft_apply_is_promoted_by_recovery(tmp_path):
    class CrashAfterApplyRunner(FakeNftRunner):
        def __call__(self, argv, input_text=None):
            result = super().__call__(argv, input_text)
            if tuple(argv) == ("/usr/sbin/nft", "--file", "-"):
                raise SystemExit("simulated process crash after nft apply")
            return result

    runner = CrashAfterApplyRunner()
    manager, journal = make_manager(tmp_path, runner)

    with pytest.raises(SystemExit, match="simulated process crash"):
        manager.apply_connected_policy(**apply_args())

    pending = journal.load()
    assert pending is not None and pending.state == "applying"
    assert runner.table_comment == pending.ownership_comment
    recovered = manager.recover()
    assert recovered.state == "active"
    assert journal.load() == recovered


def test_recover_refuses_missing_or_unowned_table_without_clearing_journal(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    record = journal_record(digest="b" * 64)
    journal.save(record)

    with pytest.raises(FirewallManagerError) as error:
        manager.recover()

    assert error.value.code == "table_missing"
    assert journal.load() == record

    runner.table_comment = f"{OWNERSHIP_PREFIX}; instance={'c' * 32}"
    with pytest.raises(FirewallManagerError) as error:
        manager.recover()
    assert error.value.code == "ownership_mismatch"
    assert journal.load() == record


def test_recover_refuses_changed_rules_without_removing_table(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())
    record = journal.load()
    assert record is not None
    journal.save(FirewallRecord("applying", record.rules_sha256, record.ownership_comment, record.effective_rules_sha256))
    assert runner.table_rules is not None
    runner.table_rules = runner.table_rules.replace("policy drop", "policy accept", 1)

    with pytest.raises(FirewallManagerError) as error:
        manager.recover()

    assert error.value.code == "rules_mismatch"
    assert runner.table_comment == record.ownership_comment
    assert journal.load().state == "applying"  # type: ignore[union-attr]


def test_release_removes_only_the_table_with_sentry_marker(tmp_path):
    runner = FakeNftRunner()
    manager, journal = make_manager(tmp_path, runner)
    manager.apply_connected_policy(**apply_args())

    assert manager.release() is True
    assert runner.table_comment is None
    assert journal.load() is None


def test_release_refuses_a_table_with_another_ownership_marker(tmp_path):
    runner = FakeNftRunner()
    runner.table_comment = "Administrator-owned table"
    manager, journal = make_manager(tmp_path, runner)
    record = journal_record(digest="c" * 64)
    journal.save(record)

    with pytest.raises(FirewallManagerError) as error:
        manager.release()

    assert error.value.code == "ownership_mismatch"
    assert runner.table_comment == "Administrator-owned table"
    assert journal.load() == record


def test_explicit_release_clears_journal_if_its_table_is_already_absent(tmp_path):
    manager, journal = make_manager(tmp_path)
    journal.save(journal_record(digest="d" * 64))

    assert manager.release() is False
    assert journal.load() is None


def test_corrupt_journal_blocks_apply_and_release(tmp_path):
    manager, journal = make_manager(tmp_path)
    journal.path.write_text('{"version":1,"state":"active"}', encoding="utf-8")

    with pytest.raises(FirewallManagerError) as error:
        manager.apply_connected_policy(**apply_args())
    assert error.value.code == "journal_invalid"

    with pytest.raises(FirewallManagerError) as error:
        manager.release()
    assert error.value.code == "journal_invalid"
