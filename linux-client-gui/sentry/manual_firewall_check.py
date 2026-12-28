"""Read-only firewall preflight and generated-policy syntax check."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

from .firewall_manager import NFT_COMMAND
from .firewall_policy import FirewallPolicyError, connected_lockdown_rules
from .firewall_preflight import (
    FirewallPreflightError,
    FirewallPreflightResult,
    inspect_firewall_state,
)


def _default_runner(
    argv: Sequence[str], input_text: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
        timeout=5.0,
    )


def check_firewall_policy(
    *,
    underlay: str,
    tunnel: str,
    relay: str,
    port: int,
    runner: Callable[[Sequence[str], str], Any] = _default_runner,
    preflight: Callable[[], FirewallPreflightResult] = inspect_firewall_state,
) -> FirewallPreflightResult:
    """Run known-state preflight and `nft --check` without loading rules."""
    try:
        rules = connected_lockdown_rules(
            underlay_interface=underlay,
            tunnel_interface=tunnel,
            relay_ip=relay,
            relay_port=port,
        )
    except FirewallPolicyError as exc:
        raise ValueError(str(exc)) from exc

    checks = preflight()
    try:
        result = runner((NFT_COMMAND, "--check", "--file", "-"), rules)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not run nft syntax check: {exc}") from exc
    if (
        not all(hasattr(result, attribute) for attribute in ("returncode", "stderr"))
        or not isinstance(result.returncode, int)
        or not isinstance(result.stderr, str)
    ):
        raise RuntimeError("nft returned an invalid command result.")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"nft exited {result.returncode}.")
    return checks


def main(
    argv: list[str] | None = None,
    *,
    runner: Callable[[Sequence[str], str], Any] = _default_runner,
    preflight: Callable[[], FirewallPreflightResult] = inspect_firewall_state,
) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run read-only firewall checks and validate a connected-state policy. "
            "No firewall rules are applied."
        )
    )
    parser.add_argument("--underlay", required=True, help="Physical interface name")
    parser.add_argument("--tunnel", required=True, help="Connected VPN interface name")
    parser.add_argument("--relay", required=True, help="Connected VPN relay IPv4 address")
    parser.add_argument("--port", required=True, type=int, help="SoftEther TCP port")
    args = parser.parse_args(argv)
    try:
        checks = check_firewall_policy(
            underlay=args.underlay,
            tunnel=args.tunnel,
            relay=args.relay,
            port=args.port,
            runner=runner,
            preflight=preflight,
        )
    except (FirewallPreflightError, RuntimeError, ValueError) as exc:
        print(f"Firewall check failed: {exc}", file=sys.stderr)
        return 2
    print("Known firewall checks passed: " + ", ".join(checks.checks) + ".")
    print("Generated policy passed nft --check.")
    print("Read-only check complete; no firewall rules were changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
