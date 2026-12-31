"""Read-only checks for additive Sentry firewall coexistence.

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


def inspect_firewall_state(
    *, runner: Callable[[Sequence[str]], Any] = _default_runner
) -> FirewallPreflightResult:
    """Allow Sentry to add its own table without changing unrelated tables.

    Existing nftables and iptables rules are preserved. Their accept rules
    cannot override a drop in Sentry's own base chains, while their drop rules
    may make connectivity more restrictive. Active UFW/firewalld managers are
    refused because they may rewrite rules while Sentry is running. This is
    not a general guarantee that every third-party firewall integration is
    detected.
    """
    nft = _run_checked(runner, ("/usr/sbin/nft", "list", "tables"), "nftables")
    if any(
        line.split() == ["table", "inet", "softether_sentry"]
        for line in nft.stdout.splitlines()
    ):
        raise FirewallPreflightError(
            "The inet softether_sentry table already exists without a verified Sentry journal. "
            "Sentry will not replace or delete a table it cannot claim."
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

    # Inspect both compatibility layers so activation still fails closed when
    # firewall state cannot be read. Existing rules are additive and remain
    # untouched. Separate drops may make connectivity more restrictive.
    for command, family in (("iptables-save", "IPv4 iptables"), ("ip6tables-save", "IPv6 iptables")):
        _run_checked(runner, (f"/usr/sbin/{command}",), family)

    return FirewallPreflightResult(
        checks=(
            "unrelated nftables tables preserved",
            "UFW inactive",
            "firewalld inactive",
            "iptables state inspected and preserved",
        )
    )


__all__ = ["FirewallPreflightError", "FirewallPreflightResult", "inspect_firewall_state"]
