"""Render a connected-state nftables policy for syntax checking in the VM."""

from __future__ import annotations

import argparse
import sys

from .firewall_policy import FirewallPolicyError, connected_lockdown_rules


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Render, but do not apply, a connected-state nftables policy. "
            "This does not include catalog-fetch or startup bootstrap access."
        )
    )
    parser.add_argument("--underlay", required=True, help="Physical interface name")
    parser.add_argument("--tunnel", required=True, help="Connected VPN interface name")
    parser.add_argument("--relay", required=True, help="Connected VPN relay IPv4 address")
    parser.add_argument("--port", required=True, type=int, help="SoftEther TCP port")
    parser.add_argument(
        "--ownership-comment",
        default="SoftEther Sentry connected lockdown test",
        help="Optional exact owner marker for a controlled recovery test",
    )
    args = parser.parse_args(argv)
    try:
        sys.stdout.write(
            connected_lockdown_rules(
                underlay_interface=args.underlay,
                tunnel_interface=args.tunnel,
                relay_ip=args.relay,
                relay_port=args.port,
                ownership_comment=args.ownership_comment,
            )
        )
    except FirewallPolicyError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
