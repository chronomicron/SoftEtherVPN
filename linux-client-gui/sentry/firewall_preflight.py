"""Read-only checks that refuse known firewall-manager coexistence cases.

This module does not create, modify, or remove firewall rules. It is a
conservative development preflight for a future Sentry-owned nftables table.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any


class FirewallPreflightError(RuntimeError):
    """Firewall state is active, already configured, or cannot be inspected."""


@dataclass(frozen=True)
class FirewallPreflightResult:
    """Known firewall state that was inspected without changing it."""

    checks: tuple[str, ...]


def _default_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


def _run_checked(
    runner: Callable[[Sequence[str]], Any], argv: Sequence[str], label: str
) -> subprocess.CompletedProcess[str]:
    try:
        result = runner(argv)
    except FileNotFoundError as exc:
        command = argv[0] if argv else "required inspection command"
        raise FirewallPreflightError(
            f"Could not inspect {label}: required tool {command!r} is not installed; "
            "firewall activation was refused."
        ) from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FirewallPreflightError(f"Could not inspect {label}: {exc}") from exc
    if not isinstance(result.returncode, int) or not isinstance(result.stdout, str):
        raise FirewallPreflightError(f"Could not inspect {label}: command result was invalid.")
    if result.returncode != 0:
        detail = result.stderr.strip() if isinstance(result.stderr, str) else ""
        raise FirewallPreflightError(
            f"Could not inspect {label}: {detail or f'command exited {result.returncode}.'}"
        )
    return result


def _check_iptables_save(text: str, family: str) -> None:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line in {"COMMIT"}:
            continue
        if line.startswith("*"):
            continue
        if line.startswith(("-A ", "-N ")):
            raise FirewallPreflightError(
                f"Existing {family} firewall rules were found; coexistence is not validated."
            )
        if line.startswith(":"):
            fields = line[1:].split()
            if len(fields) < 2:
                raise FirewallPreflightError(f"Could not parse {family} firewall state.")
            policy = fields[1]
            if policy not in {"ACCEPT", "-"}:
                raise FirewallPreflightError(
                    f"Existing {family} firewall policy {policy!r} was found; coexistence is not validated."
                )
            continue
        if line.startswith("-P "):
            fields = line.split()
            if len(fields) != 3 or fields[2] != "ACCEPT":
                raise FirewallPreflightError(
                    f"Existing {family} firewall policy was found; coexistence is not validated."
                )
            continue
        raise FirewallPreflightError(f"Could not parse {family} firewall state.")


def inspect_firewall_state(
    *, runner: Callable[[Sequence[str]], Any] = _default_runner
) -> FirewallPreflightResult:
    """Allow a future test apply only when known firewall state is empty.

    Any existing nftables table, active UFW/firewalld service, iptables rule,
    or inspection failure raises an error. This is not a general guarantee
    that all third-party firewall integrations are detected.
    """
    nft = _run_checked(runner, ("/usr/sbin/nft", "list", "tables"), "nftables")
    if nft.stdout.strip():
        raise FirewallPreflightError(
            "Existing nftables tables were found; coexistence is not validated."
        )

    ufw = _run_checked(runner, ("/usr/sbin/ufw", "status"), "UFW")
    status_lines = [line.strip().lower() for line in ufw.stdout.splitlines() if line.strip()]
    if status_lines != ["status: inactive"]:
        raise FirewallPreflightError(
            "UFW is active or its state is unrecognized; coexistence is not validated."
        )

    firewalld = _run_checked(
        runner,
        (
            "/usr/bin/systemctl",
            "show",
            "--property=LoadState",
            "--property=ActiveState",
            "--value",
            "firewalld.service",
        ),
        "firewalld",
    )
    firewalld_state = [line.strip().lower() for line in firewalld.stdout.splitlines()]
    if firewalld_state not in (["not-found", "inactive"], ["masked", "inactive"], ["loaded", "inactive"]):
        raise FirewallPreflightError(
            "firewalld is active or its state is unrecognized; coexistence is not validated."
        )

    for command, family in (("iptables-save", "IPv4 iptables"), ("ip6tables-save", "IPv6 iptables")):
        saved = _run_checked(runner, (f"/usr/sbin/{command}",), family)
        _check_iptables_save(saved.stdout, family)

    return FirewallPreflightResult(
        checks=("nftables empty", "UFW inactive", "firewalld inactive", "iptables rules empty")
    )


__all__ = ["FirewallPreflightError", "FirewallPreflightResult", "inspect_firewall_state"]
