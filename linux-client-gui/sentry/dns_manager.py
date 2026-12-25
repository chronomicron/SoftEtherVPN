"""Journaled per-link DNS routing through systemd-resolved."""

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

RESOLVECTL_COMMAND = "/usr/bin/resolvectl"
IP_COMMAND = "/usr/sbin/ip"
JOURNAL_VERSION = 1
_INTERFACE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")
_DOMAIN_RE = re.compile(r"^~?[A-Za-z0-9_.-]+$")


class DnsManagerError(RuntimeError):
    """A resolver configuration operation failed or could not be rolled back."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LinkDnsState:
    interface: str
    servers: tuple[str, ...]
    domains: tuple[str, ...]
    default_route: bool


@dataclass(frozen=True)
class DnsJournal:
    path: Path

    def load(self) -> LinkDnsState | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise DnsManagerError("dns_journal_read_failed", f"Could not read DNS journal: {exc}") from exc
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != JOURNAL_VERSION:
                raise ValueError("unsupported journal format")
            interface = data.get("interface")
            servers = data.get("servers")
            domains = data.get("domains")
            default_route = data.get("default_route")
            if (
                not isinstance(interface, str)
                or not isinstance(servers, list)
                or not isinstance(domains, list)
                or type(default_route) is not bool
                or any(not isinstance(item, str) for item in [*servers, *domains])
            ):
                raise ValueError("DNS journal fields are invalid")
            return LinkDnsState(interface, tuple(servers), tuple(domains), default_route)
        except (TypeError, ValueError, ipaddress.AddressValueError) as exc:
            raise DnsManagerError("dns_journal_invalid", f"DNS journal is invalid: {exc}") from exc

    def save(self, state: LinkDnsState) -> None:
        parent = self.path.parent
        temp_path: Path | None = None
        data = {
            "version": JOURNAL_VERSION,
            "interface": state.interface,
            "servers": list(state.servers),
            "domains": list(state.domains),
            "default_route": state.default_route,
        }
        try:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=parent,
                prefix=f".{self.path.name}.", delete=False,
            ) as journal_file:
                temp_path = Path(journal_file.name)
                os.fchmod(journal_file.fileno(), 0o600)
                json.dump(data, journal_file, sort_keys=True, separators=(",", ":"))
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
            raise DnsManagerError("dns_journal_write_failed", f"Could not persist DNS journal: {exc}") from exc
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
            raise DnsManagerError("dns_journal_clear_failed", f"Could not clear DNS journal: {exc}") from exc


def _parse_link_output(output: str, interface: str, *, allow_ip: bool) -> tuple[str, ...]:
    matches = re.findall(rf"^Link\s+\d+\s+\({re.escape(interface)}\):\s*(.*?)\s*$", output, re.MULTILINE)
    if len(matches) != 1:
        raise DnsManagerError(
            "dns_inspect_failed", f"Could not identify systemd-resolved settings for {interface}."
        )
    values = tuple(matches[0].split())
    if allow_ip:
        try:
            for value in values:
                ipaddress.ip_address(value.split("%", 1)[0])
        except (ipaddress.AddressValueError, ValueError) as exc:
            raise DnsManagerError("dns_inspect_failed", "Resolver returned an invalid DNS server address.") from exc
    elif any(_DOMAIN_RE.fullmatch(value) is None for value in values):
        raise DnsManagerError("dns_inspect_failed", "Resolver returned an unsupported DNS domain setting.")
    return values


def _default_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


def _default_interface_exists(interface: str) -> bool:
    """Distinguish a vanished link from an inspection failure."""
    try:
        result = subprocess.run(
            [IP_COMMAND, "-j", "link", "show", "dev", interface],
            capture_output=True,
            text=True,
            check=False,
            timeout=5.0,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DnsManagerError("dns_link_inspect_failed", f"Could not inspect VPN link: {exc}") from exc
    if result.returncode == 0:
        try:
            records = json.loads(result.stdout)
        except (TypeError, json.JSONDecodeError) as exc:
            raise DnsManagerError("dns_link_inspect_failed", "ip returned invalid link JSON.") from exc
        if (
            isinstance(records, list)
            and len(records) == 1
            and isinstance(records[0], dict)
            and records[0].get("ifname") == interface
        ):
            return True
        raise DnsManagerError("dns_link_inspect_failed", "ip returned unexpected link data.")
    detail = f"{result.stderr} {result.stdout}".casefold()
    if "cannot find device" in detail or "does not exist" in detail:
        return False
    raise DnsManagerError(
        "dns_link_inspect_failed",
        str(result.stderr).strip() or "Could not determine whether the VPN link still exists.",
    )


class SystemdResolvedManager:
    """Temporarily route DNS for one VPN link and restore its prior settings."""

    def __init__(
        self,
        journal: DnsJournal,
        *,
        runner: Callable[[Sequence[str]], Any] = _default_runner,
        resolvectl_command: str = RESOLVECTL_COMMAND,
        interface_exists: Callable[[str], bool] = _default_interface_exists,
    ) -> None:
        self.journal = journal
        self.runner = runner
        self.resolvectl_command = resolvectl_command
        self.interface_exists = interface_exists

    def apply(self, interface: str, servers: Sequence[str]) -> None:
        self._validate_interface(interface)
        parsed_servers = self._validate_servers(servers)
        if not parsed_servers:
            raise DnsManagerError("dns_missing", "The VPN hub did not provide a DNS server.")
        if self.journal.load() is not None:
            raise DnsManagerError("dns_journal_busy", "An earlier Sentry DNS journal must be recovered first.")
        before = self.inspect(interface)
        self.journal.save(before)
        try:
            self._run([self.resolvectl_command, "dns", interface, *parsed_servers], "dns_apply_failed")
            self._run([self.resolvectl_command, "domain", interface, "~."], "dns_apply_failed")
            self._run([self.resolvectl_command, "default-route", interface, "yes"], "dns_apply_failed")
            current = self.inspect(interface)
            if current.servers != parsed_servers or "~." not in current.domains or not current.default_route:
                raise DnsManagerError("dns_verify_failed", "systemd-resolved did not retain the VPN DNS settings.")
        except DnsManagerError as exc:
            try:
                self.recover()
            except DnsManagerError as rollback_error:
                raise DnsManagerError(
                    "dns_rollback_failed", f"{exc}; DNS rollback still needs attention: {rollback_error}"
                ) from exc
            raise

    def inspect(self, interface: str) -> LinkDnsState:
        self._validate_interface(interface)
        dns = self._query("dns", interface)
        domains = self._query("domain", interface)
        default_output = self._run(
            [self.resolvectl_command, "default-route", interface], "dns_inspect_failed"
        ).stdout
        default_values = _parse_link_output(default_output, interface, allow_ip=False)
        if default_values not in {("yes",), ("no",)}:
            raise DnsManagerError("dns_inspect_failed", "Could not read the DNS default-route setting.")
        return LinkDnsState(interface, dns, domains, default_values == ("yes",))

    def recover(self) -> bool:
        before = self.journal.load()
        if before is None:
            return False
        self._validate_interface(before.interface)
        if not self.interface_exists(before.interface):
            # systemd-resolved drops per-link configuration with the link. The
            # DNS journal has nothing left to restore in that case.
            self.journal.clear()
            return True
        self._set_values("dns", before.interface, before.servers)
        self._set_values("domain", before.interface, before.domains)
        self._run(
            [self.resolvectl_command, "default-route", before.interface, "yes" if before.default_route else "no"],
            "dns_restore_failed",
        )
        current = self.inspect(before.interface)
        if current != before:
            raise DnsManagerError("dns_restore_verify_failed", "Previous DNS settings were not restored exactly.")
        self.journal.clear()
        return True

    def _query(self, setting: str, interface: str) -> tuple[str, ...]:
        output = self._run(
            [self.resolvectl_command, setting, interface], "dns_inspect_failed"
        ).stdout
        return _parse_link_output(output, interface, allow_ip=(setting == "dns"))

    def _set_values(self, setting: str, interface: str, values: Sequence[str]) -> None:
        self._run(
            [self.resolvectl_command, setting, interface, *values] if values else
            [self.resolvectl_command, setting, interface, ""],
            "dns_restore_failed",
        )

    def _run(self, argv: Sequence[str], code: str) -> Any:
        try:
            result = self.runner(argv)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DnsManagerError(code, f"Could not run systemd-resolved operation: {exc}") from exc
        if result.returncode != 0:
            detail = str(result.stderr).strip() or "systemd-resolved command failed."
            raise DnsManagerError(code, detail)
        return result

    @staticmethod
    def _validate_interface(interface: str) -> None:
        if not isinstance(interface, str) or _INTERFACE_RE.fullmatch(interface) is None:
            raise DnsManagerError("invalid_interface", "Invalid VPN interface name.")

    @staticmethod
    def _validate_servers(servers: Sequence[str]) -> tuple[str, ...]:
        result: list[str] = []
        try:
            for value in servers:
                address = ipaddress.ip_address(value)
                if address.is_unspecified or address.is_multicast or address.is_loopback or address.is_link_local:
                    raise ValueError("DNS address is not usable unicast")
                rendered = str(address)
                if rendered not in result:
                    result.append(rendered)
        except (ipaddress.AddressValueError, TypeError, ValueError) as exc:
            raise DnsManagerError("dns_invalid", f"VPN DNS server list is invalid: {exc}") from exc
        return tuple(result)


__all__ = ["DnsJournal", "DnsManagerError", "LinkDnsState", "SystemdResolvedManager"]
