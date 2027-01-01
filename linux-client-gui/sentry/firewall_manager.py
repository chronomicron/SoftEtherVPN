"""Explicit ownership of the connected-state Sentry nftables table.

Managed Sentry exposes fixed enable and release requests. The manager only
removes its table after verifying Sentry's ownership marker and journal.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .firewall_policy import FirewallPolicyError, SENTRY_TABLE, connected_lockdown_rules
from .firewall_preflight import FirewallPreflightError, inspect_firewall_state

NFT_COMMAND = "/usr/sbin/nft"
JOURNAL_VERSION = 3
LEGACY_JOURNAL_VERSION = 1
PREVIOUS_JOURNAL_VERSION = 2
OWNERSHIP_PREFIX = "owner=SoftEtherVPN-GUI; component=Sentry"
TRANSITIONAL_OWNERSHIP_PREFIX = "owner=SoftEtherGUI; component=Sentry"
LEGACY_OWNERSHIP_PREFIX = "SoftEther Sentry connected lockdown"
_DIGEST_RE = re.compile(r"^[a-f0-9]{64}$")
_OWNER_RE = re.compile(
    r"^(?:owner=SoftEtherVPN-GUI; component=Sentry; instance=[a-f0-9]{32}|"
    r"owner=SoftEtherGUI; component=Sentry; instance=[a-f0-9]{32}|"
    r"SoftEther Sentry connected lockdown [a-f0-9]{32})$"
)


class FirewallManagerError(RuntimeError):
    """A firewall table operation or ownership check failed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FirewallRecord:
    state: str
    rules_sha256: str
    ownership_comment: str
    effective_rules_sha256: str | None = None
    underlay_interface: str | None = None
    tunnel_interface: str | None = None
    relay_ip: str | None = None
    relay_port: int | None = None


@dataclass(frozen=True)
class FirewallStatus:
    """Read-only observation of Sentry's table ownership state."""

    state: str
    detail: str
    release_available: bool = False
    repair_available: bool = False
    orphaned_owned_table: bool = False


class FirewallJournal:
    """Atomically store a small root-owned record for the named Sentry table."""

    def __init__(self, path: Path):
        self.path = path

    def load(self) -> FirewallRecord | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise FirewallManagerError(
                "journal_read_failed", f"Could not read firewall journal: {exc}"
            ) from exc
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("unsupported journal format")
            version = value.get("version")
            if (
                not isinstance(version, int)
                or isinstance(version, bool)
                or version not in {
                    LEGACY_JOURNAL_VERSION, PREVIOUS_JOURNAL_VERSION, JOURNAL_VERSION
                }
            ):
                raise ValueError("unsupported journal format")
            state = value.get("state")
            digest = value.get("rules_sha256")
            ownership_comment = value.get("ownership_comment")
            effective_digest = value.get("effective_rules_sha256")
            if state not in {"applying", "active"}:
                raise ValueError("journal state is unsupported")
            if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
                raise ValueError("journal rules digest is invalid")
            if (
                not isinstance(ownership_comment, str)
                or _OWNER_RE.fullmatch(ownership_comment) is None
            ):
                raise ValueError("journal ownership marker is invalid")
            if version == JOURNAL_VERSION and (
                not isinstance(effective_digest, str)
                or _DIGEST_RE.fullmatch(effective_digest) is None
            ):
                raise ValueError("journal effective-rules digest is invalid")
            if version == LEGACY_JOURNAL_VERSION:
                effective_digest = None
            policy = value.get("policy")
            if policy is not None:
                if not isinstance(policy, dict) or set(policy) != {
                    "underlay_interface", "tunnel_interface", "relay_ip", "relay_port"
                }:
                    raise ValueError("journal policy parameters are malformed")
                underlay = policy["underlay_interface"]
                tunnel = policy["tunnel_interface"]
                relay = policy["relay_ip"]
                port = policy["relay_port"]
                if (
                    not all(isinstance(item, str) for item in (underlay, tunnel, relay))
                    or not isinstance(port, int)
                    or isinstance(port, bool)
                ):
                    raise ValueError("journal policy parameters have invalid types")
                connected_lockdown_rules(
                    underlay_interface=underlay,
                    tunnel_interface=tunnel,
                    relay_ip=relay,
                    relay_port=port,
                    ownership_comment=ownership_comment,
                )
            return FirewallRecord(
                state, digest, ownership_comment, effective_digest,
                policy["underlay_interface"] if policy is not None else None,
                policy["tunnel_interface"] if policy is not None else None,
                policy["relay_ip"] if policy is not None else None,
                policy["relay_port"] if policy is not None else None,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise FirewallManagerError(
                "journal_invalid", f"Firewall journal is invalid: {exc}"
            ) from exc

    def save(self, record: FirewallRecord) -> None:
        if (
            record.state not in {"applying", "active"}
            or _DIGEST_RE.fullmatch(record.rules_sha256) is None
            or _OWNER_RE.fullmatch(record.ownership_comment) is None
            or not isinstance(record.effective_rules_sha256, str)
            or _DIGEST_RE.fullmatch(record.effective_rules_sha256) is None
        ):
            raise FirewallManagerError("journal_invalid", "Firewall journal record is invalid.")
        policy_values = (
            record.underlay_interface, record.tunnel_interface,
            record.relay_ip, record.relay_port,
        )
        if any(value is not None for value in policy_values):
            if (
                not isinstance(record.underlay_interface, str)
                or not isinstance(record.tunnel_interface, str)
                or not isinstance(record.relay_ip, str)
                or not isinstance(record.relay_port, int)
                or isinstance(record.relay_port, bool)
            ):
                raise FirewallManagerError("journal_invalid", "Firewall policy parameters are invalid.")
            try:
                connected_lockdown_rules(
                    underlay_interface=record.underlay_interface,
                    tunnel_interface=record.tunnel_interface,
                    relay_ip=record.relay_ip,
                    relay_port=record.relay_port,
                    ownership_comment=record.ownership_comment,
                )
            except FirewallPolicyError as exc:
                raise FirewallManagerError("journal_invalid", str(exc)) from exc
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", delete=False,
            ) as output:
                temporary = Path(output.name)
                os.fchmod(output.fileno(), 0o600)
                json.dump(
                    {
                        "version": JOURNAL_VERSION,
                        "state": record.state,
                        "rules_sha256": record.rules_sha256,
                        "ownership_comment": record.ownership_comment,
                        "effective_rules_sha256": record.effective_rules_sha256,
                        "policy": (
                            {
                                "underlay_interface": record.underlay_interface,
                                "tunnel_interface": record.tunnel_interface,
                                "relay_ip": record.relay_ip,
                                "relay_port": record.relay_port,
                            }
                            if all(value is not None for value in policy_values)
                            else None
                        ),
                    },
                    output,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.path)
            temporary = None
            self._sync_parent()
        except OSError as exc:
            raise FirewallManagerError(
                "journal_write_failed", f"Could not persist firewall journal: {exc}"
            ) from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def clear(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
            self._sync_parent()
        except OSError as exc:
            raise FirewallManagerError(
                "journal_clear_failed", f"Could not clear firewall journal: {exc}"
            ) from exc

    def _sync_parent(self) -> None:
        directory_fd = os.open(
            self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)


def _default_runner(
    argv: Sequence[str], input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
        timeout=5.0,
    )


def _table_info(raw: str) -> tuple[bool, str | None]:
    try:
        document = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise FirewallManagerError("table_inspect_failed", "nft returned invalid JSON.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("nftables"), list):
        raise FirewallManagerError("table_inspect_failed", "nft returned unexpected JSON.")
    for entry in document["nftables"]:
        if not isinstance(entry, dict):
            raise FirewallManagerError("table_inspect_failed", "nft table data is malformed.")
        table = entry.get("table")
        if not isinstance(table, dict):
            continue
        if table.get("family") == "inet" and table.get("name") == SENTRY_TABLE:
            comment = table.get("comment")
            if comment is not None and not isinstance(comment, str):
                raise FirewallManagerError(
                    "table_inspect_failed", "nft table comment is malformed."
                )
            return True, comment
    return False, None


def _is_sentry_owned_comment(comment: str | None) -> bool:
    return isinstance(comment, str) and _OWNER_RE.fullmatch(comment) is not None


def _canonical_rules_text(raw: str) -> str:
    """Normalize harmless formatting changes in `nft list table` output."""
    lines: list[str] = []
    for line in raw.splitlines():
        line = re.sub(r"\s+# handle \d+\s*$", "", line)
        line = re.sub(r"\bpriority filter - (\d+)\b", r"priority -\1", line)
        line = re.sub(r"\bmeta l4proto ipv6-icmp (?=icmpv6 type)", "", line)
        normalized = " ".join(line.split())
        if normalized:
            lines.append(normalized)
    return "\n".join(lines)


def _rules_digest(raw: str) -> str:
    return hashlib.sha256(_canonical_rules_text(raw).encode("utf-8")).hexdigest()


def _json_rule_comment(rule: dict[str, Any]) -> str | None:
    """Return a rule's inline comment across nft JSON schema renderings."""
    direct = rule.get("comment")
    if isinstance(direct, str):
        return direct
    expressions = rule.get("expr")
    if not isinstance(expressions, list):
        return None
    for expression in expressions:
        if isinstance(expression, dict) and isinstance(expression.get("comment"), str):
            return expression["comment"]
    return None


def _has_root_socket_uid_match(value: Any) -> bool:
    """Recognize nft JSON's `meta skuid == 0` match expression."""
    if isinstance(value, dict):
        match = value.get("match")
        if isinstance(match, dict):
            left = match.get("left")
            meta = left.get("meta") if isinstance(left, dict) else None
            if (
                match.get("op") == "=="
                and isinstance(meta, dict)
                and meta.get("key") == "skuid"
                and match.get("right") == 0
            ):
                return True
        return any(_has_root_socket_uid_match(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_root_socket_uid_match(item) for item in value)
    return False


def _validate_live_table_structure(raw: str) -> str:
    """Validate nft JSON table shape and return a stable structural digest.

    Handles and top-level version metadata are omitted from the digest because
    they vary between nftables versions and across table reloads. Rule text is
    still compared with the policy fingerprint separately.
    """
    try:
        document = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise FirewallManagerError("rules_inspect_failed", "nft returned invalid table JSON.") from exc
    entries = document.get("nftables") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise FirewallManagerError("rules_inspect_failed", "nft returned unexpected table JSON.")

    table: dict[str, Any] | None = None
    chains: dict[str, dict[str, Any]] = {}
    rules: dict[str, list[dict[str, Any]]] = {"input": [], "output": [], "forward": []}
    for entry in entries:
        if not isinstance(entry, dict):
            raise FirewallManagerError("rules_inspect_failed", "nft table JSON contains malformed data.")
        item = entry.get("table")
        if isinstance(item, dict) and item.get("family") == "inet" and item.get("name") == SENTRY_TABLE:
            if table is not None:
                raise FirewallManagerError("rules_inspect_failed", "nft returned duplicate Sentry tables.")
            table = item
            continue
        item = entry.get("chain")
        if (
            isinstance(item, dict)
            and item.get("family") == "inet"
            and item.get("table") == SENTRY_TABLE
        ):
            name = item.get("name")
            if not isinstance(name, str) or name in chains:
                raise FirewallManagerError("rules_inspect_failed", "nft returned duplicate or invalid Sentry chains.")
            chains[name] = item
            continue
        item = entry.get("rule")
        if (
            isinstance(item, dict)
            and item.get("family") == "inet"
            and item.get("table") == SENTRY_TABLE
        ):
            name = item.get("chain")
            if name not in rules:
                raise FirewallManagerError("rules_inspect_failed", "nft returned a rule in an unexpected Sentry chain.")
            if not isinstance(item.get("expr"), list):
                raise FirewallManagerError("rules_inspect_failed", "nft returned a malformed Sentry rule.")
            rules[name].append(item)

    if table is None:
        raise FirewallManagerError("rules_inspect_failed", "nft JSON did not contain the Sentry table.")
    if set(chains) != {"input", "output", "forward"}:
        raise FirewallManagerError("rules_inspect_failed", "nft JSON did not contain the expected Sentry chains.")
    for name, hook in (("input", "input"), ("output", "output"), ("forward", "forward")):
        chain = chains[name]
        if (
            chain.get("type") != "filter"
            or chain.get("hook") != hook
            or chain.get("prio") != -10
            or chain.get("policy") != "drop"
        ):
            raise FirewallManagerError(
                "rules_inspect_failed", f"nft JSON shows an unexpected {name} chain policy."
            )
    if {name: len(items) for name, items in rules.items()} != {"input": 6, "output": 6, "forward": 1}:
        raise FirewallManagerError("rules_inspect_failed", "nft JSON shows an unexpected Sentry rule count.")

    for label in ("VPN relay TCP", "VPN relay UDP acceleration"):
        matches = [rule for rule in rules["output"] if _json_rule_comment(rule) == label]
        if len(matches) != 1 or not _has_root_socket_uid_match(matches[0].get("expr")):
            raise FirewallManagerError(
                "rules_inspect_failed", f"nft JSON does not confirm root-only {label} access."
            )

    def without_volatile(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: without_volatile(item)
                for key, item in sorted(value.items())
                if key not in {"handle", "metainfo"}
            }
        if isinstance(value, list):
            return [without_volatile(item) for item in value]
        return value

    structural = [
        entry for entry in entries
        if isinstance(entry, dict) and "metainfo" not in entry
    ]
    encoded = json.dumps(without_volatile(structural), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class FirewallTableManager:
    """Apply and explicitly release the fixed connected-state test policy."""

    def __init__(
        self,
        journal: FirewallJournal,
        *,
        runner: Callable[[Sequence[str], str | None], Any] = _default_runner,
        preflight: Callable[[], object] | None = None,
    ) -> None:
        self.journal = journal
        self.runner = runner
        self.preflight = preflight or (
            lambda: inspect_firewall_state(runner=lambda argv: self.runner(argv, None))
        )

    def apply_connected_policy(
        self,
        *,
        underlay_interface: str,
        tunnel_interface: str,
        relay_ip: str,
        relay_port: int,
    ) -> FirewallRecord:
        ownership_comment = f"{OWNERSHIP_PREFIX}; instance={secrets.token_hex(16)}"
        try:
            rules = connected_lockdown_rules(
                underlay_interface=underlay_interface,
                tunnel_interface=tunnel_interface,
                relay_ip=relay_ip,
                relay_port=relay_port,
                ownership_comment=ownership_comment,
            )
        except FirewallPolicyError as exc:
            raise FirewallManagerError("invalid_policy", str(exc)) from exc
        try:
            self.preflight()
        except FirewallPreflightError as exc:
            raise FirewallManagerError("preflight_refused", str(exc)) from exc
        if self.journal.load() is not None:
            raise FirewallManagerError(
                "journal_exists", "A firewall journal already exists; recover or release it first."
            )
        present, _comment = self._table()
        if present:
            raise FirewallManagerError(
                "table_conflict",
                "The Sentry table name is already in use, but no matching Sentry journal exists. "
                "The existing table was left unchanged.",
            )

        digest = hashlib.sha256(rules.encode("utf-8")).hexdigest()
        effective_digest = _rules_digest(rules)
        applying = FirewallRecord(
            "applying", digest, ownership_comment, effective_digest,
            underlay_interface, tunnel_interface, relay_ip, relay_port,
        )
        try:
            self._run_nft(("--check", "--file", "-"), rules, "syntax_check_failed")
            self.journal.save(applying)
            try:
                self._run_nft(("--file", "-"), rules, "apply_failed")
            except FirewallManagerError:
                try:
                    if not self._table()[0]:
                        self.journal.clear()
                except FirewallManagerError:
                    pass
                raise
            owned = self._table_is_owned(ownership_comment)
            if not owned:
                raise FirewallManagerError(
                    "ownership_verify_failed",
                    "The Sentry firewall table could not be confirmed after apply. "
                    "The applying journal was retained. Inspect firewall status before taking action.",
                )
            if self._effective_rules_digest() != effective_digest:
                raise FirewallManagerError(
                    "rules_verify_failed",
                    "The live firewall rules do not match the policy Sentry applied. "
                    "The owned table and applying journal were retained for fail-closed recovery. "
                    "Firewall status is unknown and Release remains available if ownership matches.",
                )
            record = FirewallRecord(
                "active", digest, ownership_comment, effective_digest,
                underlay_interface, tunnel_interface, relay_ip, relay_port,
            )
            self.journal.save(record)
            return record
        except FirewallManagerError:
            raise

    def repair_missing_table(
        self,
        *,
        underlay_interface: str,
        tunnel_interface: str,
        relay_ip: str,
        relay_port: int,
    ) -> FirewallRecord:
        """Reapply only the previously journaled policy after its table vanished."""
        record = self.journal.load()
        if record is None:
            raise FirewallManagerError("journal_missing", "No Sentry firewall journal exists.")
        if record.underlay_interface is None:
            raise FirewallManagerError(
                "repair_parameters_missing", "This firewall journal has no saved policy parameters."
            )
        requested = (underlay_interface, tunnel_interface, relay_ip, relay_port)
        saved = (
            record.underlay_interface, record.tunnel_interface,
            record.relay_ip, record.relay_port,
        )
        if requested != saved:
            raise FirewallManagerError(
                "repair_path_changed", "The active VPN path differs from the saved firewall policy."
            )
        present, comment = self._table()
        if present:
            if comment == record.ownership_comment:
                return self.recover()
            raise FirewallManagerError(
                "table_conflict", "A table exists with the Sentry name but a different owner."
            )
        try:
            self.preflight()
        except FirewallPreflightError as exc:
            raise FirewallManagerError("preflight_refused", str(exc)) from exc
        try:
            rules = connected_lockdown_rules(
                underlay_interface=underlay_interface,
                tunnel_interface=tunnel_interface,
                relay_ip=relay_ip,
                relay_port=relay_port,
                ownership_comment=record.ownership_comment,
            )
        except FirewallPolicyError as exc:
            raise FirewallManagerError("invalid_policy", str(exc)) from exc
        if record.effective_rules_sha256 != _rules_digest(rules):
            raise FirewallManagerError(
                "repair_policy_changed", "The saved policy fingerprint does not match the current rules."
            )
        try:
            self._run_nft(("--check", "--file", "-"), rules, "syntax_check_failed")
            applying = FirewallRecord(
                "applying", record.rules_sha256, record.ownership_comment,
                record.effective_rules_sha256, *requested,
            )
            self.journal.save(applying)
            self._run_nft(("--file", "-"), rules, "apply_failed")
            if not self._table_is_owned(record.ownership_comment):
                raise FirewallManagerError(
                    "ownership_verify_failed", "The repaired Sentry firewall table was not found."
                )
            if self._effective_rules_digest() != record.effective_rules_sha256:
                raise FirewallManagerError(
                    "rules_verify_failed", "The repaired live rules do not match the saved policy."
                )
        except FirewallManagerError:
            raise
        active = FirewallRecord(
            "active", record.rules_sha256, record.ownership_comment,
            record.effective_rules_sha256, *requested,
        )
        self.journal.save(active)
        return active

    def recover(self) -> FirewallRecord:
        """Verify an existing journal and table without applying or deleting rules."""
        record = self.journal.load()
        if record is None:
            raise FirewallManagerError("journal_missing", "No Sentry firewall journal exists.")
        present, comment = self._table()
        if not present:
            raise FirewallManagerError(
                "table_missing", "The journaled Sentry firewall table is missing."
            )
        if comment != record.ownership_comment:
            raise FirewallManagerError(
                "ownership_mismatch", "The firewall table ownership marker does not match Sentry."
            )
        if record.effective_rules_sha256 is None:
            raise FirewallManagerError(
                "rules_fingerprint_missing",
                "The firewall journal predates live-rule verification. Release the owned table before recovery.",
            )
        if self._effective_rules_digest() != record.effective_rules_sha256:
            raise FirewallManagerError(
                "rules_mismatch",
                "The live firewall rules differ from Sentry's journaled policy.",
            )
        active = FirewallRecord(
            "active", record.rules_sha256, record.ownership_comment,
            record.effective_rules_sha256, record.underlay_interface,
            record.tunnel_interface, record.relay_ip, record.relay_port,
        )
        if record.state != "active":
            self.journal.save(active)
        return active

    def release(self) -> bool:
        """Delete only the table recorded by this journal and ownership marker."""
        record = self.journal.load()
        if record is None:
            raise FirewallManagerError("journal_missing", "No Sentry firewall journal exists.")
        present, comment = self._table()
        if not present:
            self.journal.clear()
            return False
        if comment != record.ownership_comment:
            raise FirewallManagerError(
                "ownership_mismatch", "The firewall table ownership marker does not match Sentry."
            )
        self._run_nft(("delete", "table", "inet", SENTRY_TABLE), None, "remove_failed")
        if self._table()[0]:
            raise FirewallManagerError("remove_verify_failed", "The Sentry firewall table remains after removal.")
        self.journal.clear()
        return True

    def inspect_status(self) -> FirewallStatus:
        """Inspect the owned table without changing the table or its journal."""
        try:
            record = self.journal.load()
            present, comment = self._table()
            orphaned = self._orphaned_owned_tables(record)
        except FirewallManagerError as exc:
            return FirewallStatus(
                "unknown",
                f"Firewall status is unknown because Sentry could not verify its table: {exc}",
            )

        if orphaned:
            return FirewallStatus(
                "unknown",
                f"{len(orphaned)} orphaned table(s) labeled as owned by SoftEtherVPN-GUI were found. "
                "Repair can clear those labeled tables, preserve any journaled table, and restore the verified policy.",
                record is not None,
                True,
                True,
            )
        if record is None and not present:
            return FirewallStatus(
                "inactive",
                "No Sentry firewall table is active. Direct traffic may leave outside the VPN; other firewall rules are not assessed.",
            )
        if record is None:
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. An nftables table exists without a matching Sentry ownership journal.",
            )
        if not present:
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. The Sentry journal exists, but its firewall table is missing. Release is available to clear the stale journal.",
                True,
                record.underlay_interface is not None,
            )
        if comment != record.ownership_comment:
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. The table ownership marker does not match Sentry's journal.",
            )
        if record.state != "active":
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. Sentry found an unfinished firewall operation that needs recovery.",
                True,
            )
        if record.effective_rules_sha256 is None:
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. This journal predates live-rule verification. Release remains available for the matching Sentry-owned table.",
                True,
            )
        try:
            effective_digest = self._effective_rules_digest()
        except FirewallManagerError as exc:
            return FirewallStatus(
                "unknown",
                f"Firewall status is unknown because Sentry could not verify the live rules: {exc}",
                True,
            )
        if effective_digest != record.effective_rules_sha256:
            return FirewallStatus(
                "unknown",
                "Firewall status is unknown. Live rules differ from Sentry's journaled policy. Release remains available for the matching Sentry-owned table.",
                True,
            )
        return FirewallStatus(
            "active",
            "Sentry's connected-state firewall table is active. It blocks direct local IPv6 egress but does not route IPv6 through the VPN or provide boot lockdown.",
            True,
        )

    def _table_is_owned(self, ownership_comment: str) -> bool:
        present, comment = self._table()
        return present and comment == ownership_comment

    def reset_orphaned_owned_tables(self) -> tuple[str, ...]:
        """Remove every orphaned inet table carrying a recognized Sentry owner label."""
        record = self.journal.load()
        tables = self._orphaned_owned_tables(record)
        for name in tables:
            self._run_nft(("delete", "table", "inet", name), None, "remove_failed")
        if self._orphaned_owned_tables(record):
            raise FirewallManagerError(
                "remove_verify_failed", "One or more labeled Sentry tables remain after reset."
            )
        return tables

    def _orphaned_owned_tables(self, journal_record: FirewallRecord | None) -> tuple[str, ...]:
        result = self._run_readonly((NFT_COMMAND, "--json", "list", "tables"))
        if result.returncode != 0:
            detail = result.stderr.strip()
            raise FirewallManagerError(
                "table_inspect_failed", detail or "Could not list nftables tables."
            )
        try:
            document = json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as exc:
            raise FirewallManagerError("table_inspect_failed", "nft returned invalid JSON.") from exc
        if not isinstance(document, dict) or not isinstance(document.get("nftables"), list):
            raise FirewallManagerError("table_inspect_failed", "nft returned unexpected JSON.")
        names: list[str] = []
        for entry in document["nftables"]:
            table = entry.get("table") if isinstance(entry, dict) else None
            if not isinstance(table, dict) or table.get("family") != "inet":
                continue
            name = table.get("name")
            comment = table.get("comment")
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name):
                continue
            if _is_sentry_owned_comment(comment):
                if journal_record is not None and name == SENTRY_TABLE:
                    continue
                names.append(name)
        return tuple(sorted(set(names)))

    def _effective_rules_digest(self) -> str:
        result = self._run_readonly(
            (NFT_COMMAND, "list", "table", "inet", SENTRY_TABLE)
        )
        if result.returncode != 0:
            detail = result.stderr.strip()
            raise FirewallManagerError(
                "rules_inspect_failed", detail or "Could not inspect live Sentry firewall rules."
            )
        structural_result = self._run_readonly(
            (NFT_COMMAND, "--json", "list", "table", "inet", SENTRY_TABLE)
        )
        if structural_result.returncode != 0:
            detail = structural_result.stderr.strip()
            raise FirewallManagerError(
                "rules_inspect_failed", detail or "Could not inspect the Sentry firewall structure."
            )
        _validate_live_table_structure(structural_result.stdout)
        return _rules_digest(result.stdout)

    def _table(self) -> tuple[bool, str | None]:
        result = self._run_readonly((NFT_COMMAND, "--json", "list", "tables"))
        if result.returncode != 0:
            detail = result.stderr.strip()
            raise FirewallManagerError(
                "table_inspect_failed", detail or "Could not list nftables tables."
            )
        present, comment = _table_info(result.stdout)
        if not present:
            return False, None
        result = self._run_readonly(
            (NFT_COMMAND, "--json", "list", "table", "inet", SENTRY_TABLE)
        )
        if result.returncode != 0:
            detail = result.stderr.strip()
            raise FirewallManagerError(
                "table_inspect_failed", detail or "Could not inspect the Sentry firewall table."
            )
        return _table_info(result.stdout)

    def _run_readonly(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        try:
            result = self.runner(argv, None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FirewallManagerError(
                "table_inspect_failed", f"Could not run nft: {exc}"
            ) from exc
        if not all(
            hasattr(result, attribute) for attribute in ("returncode", "stdout", "stderr")
        ) or (
            not isinstance(result.returncode, int)
            or not isinstance(result.stdout, str)
            or not isinstance(result.stderr, str)
        ):
            raise FirewallManagerError(
                "table_inspect_failed", "nft returned an invalid command result."
            )
        return result

    def _run_nft(
        self, arguments: Sequence[str], input_text: str | None, code: str
    ) -> None:
        try:
            result = self.runner((NFT_COMMAND, *arguments), input_text)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FirewallManagerError(code, f"Could not run nft: {exc}") from exc
        if not hasattr(result, "returncode") or not hasattr(result, "stderr"):
            raise FirewallManagerError(code, "nft returned an invalid command result.")
        if not isinstance(result.returncode, int) or result.returncode != 0:
            detail = result.stderr.strip() if isinstance(result.stderr, str) else ""
            raise FirewallManagerError(code, detail or f"nft exited {result.returncode}.")


__all__ = [
    "FirewallJournal",
    "FirewallManagerError",
    "FirewallRecord",
    "FirewallStatus",
    "FirewallTableManager",
    "OWNERSHIP_PREFIX",
]
