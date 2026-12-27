"""Run the read-only development firewall coexistence preflight."""

from __future__ import annotations

import sys

from .firewall_preflight import FirewallPreflightError, inspect_firewall_state


def main() -> int:
    try:
        result = inspect_firewall_state()
    except FirewallPreflightError as exc:
        print(f"Firewall preflight refused: {exc}", file=sys.stderr)
        return 2
    print("Known firewall checks passed: " + ", ".join(result.checks) + ".")
    print("Read-only check complete; no firewall rules were changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
