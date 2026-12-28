"""Journaled IPv4 address application for the installed Sentry service."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dhcp_client import DhcpLeaseGrant
from .lease import MAX_LEASE_SECONDS, MIN_LEASE_SECONDS

IP_COMMAND = "/usr/sbin/ip"
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_JOURNAL_VERSION = 1


class AddressManagerError(RuntimeError):
    """An address operation or its recovery journal failed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AddressRecord:
    state: str
    interface: str
    address: ipaddress.IPv4Interface
    server_identifier: ipaddress.IPv4Address
    lifetime_seconds: int

    def to_json(self) -> dict[str, object]:
        return {
            "version": _JOURNAL_VERSION,
            "state": self.state,
            "interface": self.interface,
            "address": str(self.address),
            "server_identifier": str(self.server_identifier),
            "lifetime_seconds": self.lifetime_seconds,
        }


def _validate_address_record(
    state: str,
    interface: str,
    address: ipaddress.IPv4Interface,
    server_identifier: ipaddress.IPv4Address,
    lifetime: int,
) -> None:
    if state not in {"applying", "active", "releasing"}:
        raise ValueError("journal state is unsupported")
    if not isinstance(interface, str) or _INTERFACE_RE.fullmatch(interface) is None:
        raise ValueError("journal interface failed validation")
    if (
        not 8 <= address.network.prefixlen <= 30
        or address.ip.is_unspecified
        or address.ip.is_multicast
        or address.ip.is_loopback
        or address.ip.is_link_local
        or address.ip in (address.network.network_address, address.network.broadcast_address)
    ):
        raise ValueError("journal address is not usable unicast")
    if (
        server_identifier.is_unspecified
        or server_identifier.is_multicast
        or server_identifier.is_loopback
        or server_identifier.is_link_local
    ):
        raise ValueError("journal DHCP server identifier is not usable unicast")
    if type(lifetime) is not int or not MIN_LEASE_SECONDS <= lifetime <= MAX_LEASE_SECONDS:
        raise ValueError("journal lease lifetime failed validation")


class AddressJournal:
    """Atomically persist one root-owned lease record before address changes."""

    def __init__(self, path: Path):
        self.path = path

    def load(self) -> AddressRecord | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AddressManagerError("journal_read_failed", f"Could not read address journal: {exc}") from exc
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != _JOURNAL_VERSION:
                raise ValueError("unsupported journal format")
            state = data.get("state")
            interface = data.get("interface")
            address_text = data.get("address")
            server_text = data.get("server_identifier")
            lifetime = data.get("lifetime_seconds")
            if (
                not isinstance(state, str)
                or not isinstance(interface, str)
                or not isinstance(address_text, str)
                or not isinstance(server_text, str)
                or type(lifetime) is not int
            ):
                raise ValueError("journal fields failed validation")
            address = ipaddress.IPv4Interface(address_text)
            server = ipaddress.IPv4Address(server_text)
            _validate_address_record(state, interface, address, server, lifetime)
            return AddressRecord(state, interface, address, server, lifetime)
        except (TypeError, ValueError, ipaddress.AddressValueError) as exc:
            raise AddressManagerError("journal_invalid", f"Address journal is invalid: {exc}") from exc

    def save(self, record: AddressRecord) -> None:
        parent = self.path.parent
        temp_path: Path | None = None
        try:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=parent, prefix=f".{self.path.name}.", delete=False
            ) as journal_file:
                temp_path = Path(journal_file.name)
                os.fchmod(journal_file.fileno(), 0o600)
                json.dump(record.to_json(), journal_file, sort_keys=True, separators=(",", ":"))
                journal_file.write("\n")
                journal_file.flush()
                os.fsync(journal_file.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
            directory_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as exc:
            raise AddressManagerError("journal_write_failed", f"Could not persist address journal: {exc}") from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def clear(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
            directory_fd = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError as exc:
            raise AddressManagerError("journal_clear_failed", f"Could not clear address journal: {exc}") from exc


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


class DhcpAddressManager:
    """Apply, renew, release, and recover only the exact journaled address."""

    def __init__(
        self,
        journal: AddressJournal,
        *,
        runner: Callable[[Sequence[str]], Any] = _run_ip,
        ip_command: str = IP_COMMAND,
    ) -> None:
        self.journal = journal
        self.runner = runner
        self.ip_command = ip_command

    def apply(self, interface: str, grant: DhcpLeaseGrant) -> AddressRecord:
        if _INTERFACE_RE.fullmatch(interface) is None:
            raise AddressManagerError("invalid_interface", "Invalid VPN adapter name.")
        lifetime = grant.lease.lifetime_seconds
        try:
            _validate_address_record(
                "applying",
                interface,
                grant.lease.address,
                grant.server_identifier,
                lifetime,
            )
        except ValueError as exc:
            raise AddressManagerError("invalid_lease", str(exc)) from exc
        current = self.journal.load()
        if current is not None and (
            current.interface != interface or current.address.ip != grant.lease.address.ip
        ):
            raise AddressManagerError(
                "journal_conflict", "A different journaled VPN address must be released first."
            )

        record = AddressRecord(
            "applying", interface, grant.lease.address, grant.server_identifier, lifetime
        )
        self.journal.save(record)
        command = [
            self.ip_command,
            "-4",
            "address",
            "replace",
            str(record.address),
            "dev",
            interface,
            "valid_lft",
            str(lifetime),
            "preferred_lft",
            str(lifetime),
        ]
        result = self._run(command, "address_apply_failed")
        if result.returncode != 0:
            raise AddressManagerError(
                "address_apply_failed", result.stderr.strip() or "Could not apply VPN adapter address."
            )
        if not self._address_present(record):
            raise AddressManagerError(
                "address_verify_failed", "The VPN adapter did not report the applied DHCP address."
            )
        active = AddressRecord(
            "active", interface, record.address, record.server_identifier, lifetime
        )
        self.journal.save(active)
        return active

    def release(self) -> bool:
        record = self.journal.load()
        if record is None:
            return False
        releasing = AddressRecord(
            "releasing",
            record.interface,
            record.address,
            record.server_identifier,
            record.lifetime_seconds,
        )
        self.journal.save(releasing)
        self._remove_recorded_address(record)
        self.journal.clear()
        return True

    def recover(self) -> bool:
        """Undo an applying/active/releasing record after an interrupted run."""
        return self.release()

    def _run(self, command: Sequence[str], code: str) -> Any:
        try:
            return self.runner(command)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AddressManagerError(code, f"Could not run ip address operation: {exc}") from exc

    def _address_present(self, record: AddressRecord) -> bool:
        result = self._run(
            [self.ip_command, "-j", "-4", "address", "show", "dev", record.interface],
            "address_inspect_failed",
        )
        if result.returncode != 0:
            missing_device = f'Device "{record.interface}" does not exist.'
            if result.stderr.strip() == missing_device:
                # The SoftEther adapter can disappear when vpnclient is stopped
                # or crashes. In that case Linux can no longer hold the
                # journaled address, so recovery may safely clear this record.
                return False
            raise AddressManagerError(
                "address_inspect_failed", result.stderr.strip() or "Could not inspect VPN adapter address."
            )
        try:
            data = json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as exc:
            raise AddressManagerError("address_inspect_failed", "ip returned invalid JSON.") from exc
        if not isinstance(data, list):
            raise AddressManagerError("address_inspect_failed", "ip returned unexpected address data.")
        for device in data:
            if not isinstance(device, dict) or device.get("ifname") != record.interface:
                continue
            info = device.get("addr_info", [])
            if not isinstance(info, list):
                raise AddressManagerError("address_inspect_failed", "ip address data is malformed.")
            for address in info:
                if not isinstance(address, dict) or address.get("family") != "inet":
                    continue
                try:
                    current = ipaddress.IPv4Interface(
                        f"{address['local']}/{address['prefixlen']}"
                    )
                except (KeyError, ValueError) as exc:
                    raise AddressManagerError(
                        "address_inspect_failed", "Could not parse VPN adapter address data."
                    ) from exc
                if current == record.address:
                    return True
        return False

    def _remove_recorded_address(self, record: AddressRecord) -> None:
        if not self._address_present(record):
            return
        result = self._run(
            [
                self.ip_command,
                "-4",
                "address",
                "del",
                str(record.address),
                "dev",
                record.interface,
            ],
            "address_remove_failed",
        )
        if result.returncode != 0:
            raise AddressManagerError(
                "address_remove_failed", result.stderr.strip() or "Could not remove journaled VPN address."
            )
        if self._address_present(record):
            raise AddressManagerError(
                "address_remove_failed", "VPN adapter still reports the journaled address after removal."
            )
