"""Explicit ownership of the connected-state Sentry nftables table.

The manager is not wired into the GUI or Sentry request protocol. Callers must
explicitly request apply or release. It only removes the fixed table after
verifying Sentry's ownership marker and journal.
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
JOURNAL_VERSION = 1
OWNERSHIP_PREFIX = "SoftEther Sentry connected lockdown"
_DIGEST_RE = re.compile(r"^[a-f0-9]{64}$")
_OWNER_RE = re.compile(r"^SoftEther Sentry connected lockdown [a-f0-9]{32}$")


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


@dataclass(frozen=True)
class FirewallStatus:
    """Read-only observation of Sentry's table ownership state."""

    state: str
    detail: str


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
            if not isinstance(value, dict) or value.get("version") != JOURNAL_VERSION:
                raise ValueError("unsupported journal format")
            state = value.get("state")
            digest = value.get("rules_sha256")
            ownership_comment = value.get("ownership_comment")
            if state not in {"applying", "active"}:
                raise ValueError("journal state is unsupported")
            if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
                raise ValueError("journal rules digest is invalid")
            if (
                not isinstance(ownership_comment, str)
                or _OWNER_RE.fullmatch(ownership_comment) is None
            ):
                raise ValueError("journal ownership marker is invalid")
            return FirewallRecord(state, digest, ownership_comment)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise FirewallManagerError(
                "journal_invalid", f"Firewall journal is invalid: {exc}"
            ) from exc

    def save(self, record: FirewallRecord) -> None:
        if (
            record.state not in {"applying", "active"}
            or _DIGEST_RE.fullmatch(record.rules_sha256) is None
            or _OWNER_RE.fullmatch(record.ownership_comment) is None
        ):
            raise FirewallManagerError("journal_invalid", "Firewall journal record is invalid.")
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
        ownership_comment = f"{OWNERSHIP_PREFIX} {secrets.token_hex(16)}"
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

        digest = hashlib.sha256(rules.encode("utf-8")).hexdigest()
        applying = FirewallRecord("applying", digest, ownership_comment)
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
                    "ownership_verify_failed", "The Sentry firewall table was not found after apply."
                )
            record = FirewallRecord("active", digest, ownership_comment)
            self.journal.save(record)
            return record
        except FirewallManagerError:
            raise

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
        active = FirewallRecord(
            "active", record.rules_sha256, record.ownership_comment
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
        except FirewallManagerError as exc:
            return FirewallStatus(
                "unknown",
                f"Firewall status is unknown because Sentry could not verify its table: {exc}",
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
                "Firewall status is unknown. The Sentry journal exists, but its firewall table is missing.",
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
            )
        return FirewallStatus(
            "active",
            "Sentry's connected-state firewall table is active. It blocks direct local IPv6 egress but does not route IPv6 through the VPN or provide boot lockdown.",
        )

    def _table_is_owned(self, ownership_comment: str) -> bool:
        present, comment = self._table()
        return present and comment == ownership_comment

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
