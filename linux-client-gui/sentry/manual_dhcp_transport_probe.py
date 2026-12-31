"""Manual probe for the built-in DHCP packet transport.

By default, this helper sends one DISCOVER and observes a valid OFFER on one
explicitly named SoftEther adapter. Its opt-in acquire-release mode completes a
full DHCP exchange and sends DHCPRELEASE; an additional option performs one
immediate renewal. Address application is separately opt-in. The helper never
changes the default route or DNS.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

from .dhcp_address import AddressJournal, AddressManagerError, DhcpAddressManager
from .dhcp_client import DhcpClient, DhcpClientError, DhcpLeaseGrant
from .dhcp_lifecycle import DhcpLeaseLifecycle, LifecycleEvent

IP_COMMAND = "/usr/sbin/ip"
_VPN_INTERFACE_RE = re.compile(r"^vpn_[A-Za-z0-9_.:-]{1,10}$")


class _LifecycleProbeClient(Protocol):
    def inspect_offer(self, relay_ip: str) -> DhcpLeaseGrant: ...

    def acquire(self, relay_ip: str) -> DhcpLeaseGrant: ...

    def renew(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant: ...

    def rebind(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant: ...

    def release(self, grant: DhcpLeaseGrant) -> None: ...


def _run_ip(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, check=False, timeout=5.0)


def _probe_journal_path() -> Path:
    """Return a root-owned runtime journal path scoped to the invoking user."""
    invoking_uid = os.environ.get("SUDO_UID", str(os.getuid()))
    if not invoking_uid.isdecimal():
        raise OSError("Could not determine the invoking user's numeric ID.")
    return Path(f"/run/softether-gui-dhcp-probe-{invoking_uid}.json")


def _acquire_release(
    client: DhcpClient,
    interface: str,
    relay_ip: str,
    *,
    address_manager: DhcpAddressManager | None = None,
    renew_once: bool = False,
) -> None:
    """Acquire and release a lease, optionally applying only its adapter address."""
    grant = client.acquire(relay_ip)
    release_grant = grant
    errors: list[str] = []
    try:
        if address_manager is not None:
            address_manager.apply(interface, grant)
            print(f"Address applied and verified: {grant.lease.address} on {interface}.")
        if renew_once:
            renewed = client.renew(grant, relay_ip)
            release_grant = renewed
            if address_manager is not None:
                address_manager.apply(interface, renewed)
                print(f"Renewed address applied and verified: {renewed.lease.address} on {interface}.")
            print(
                f"DHCP renewal ACK received: address={renewed.lease.address}, "
                f"lease={renewed.lease.lifetime_seconds}s."
            )
        print(
            f"ACK received: address={release_grant.lease.address}, "
            f"server={release_grant.server_identifier}, "
            f"lease={release_grant.lease.lifetime_seconds}s."
        )
    except (AddressManagerError, DhcpClientError) as exc:
        errors.append(f"DHCP renewal or address apply failed: {exc}")

    try:
        print("Sending DHCPRELEASE.")
        client.release(release_grant)
        print("DHCPRELEASE sent successfully.")
    except DhcpClientError as exc:
        errors.append(f"DHCPRELEASE failed: {exc}")

    if address_manager is not None:
        try:
            removed = address_manager.release()
            if removed:
                print(f"Removed the journaled address from {interface}.")
        except AddressManagerError as exc:
            errors.append(f"Local address cleanup failed: {exc}")
    print(
        "No default route or DNS was configured; Linux may create a connected "
        "subnet route while the address is applied."
    )
    if errors:
        raise DhcpClientError("probe_cleanup_failed", "; ".join(errors))


class _ForceRebindClient:
    """Force failed T1 renewals while preserving real DHCP acquisition/rebind."""

    def __init__(self, client: DhcpClient) -> None:
        self.client = client

    def inspect_offer(self, relay_ip: str) -> DhcpLeaseGrant:
        return self.client.inspect_offer(relay_ip)

    def acquire(self, relay_ip: str) -> DhcpLeaseGrant:
        return self.client.acquire(relay_ip)

    def renew(self, _grant: DhcpLeaseGrant, _relay_ip: str) -> DhcpLeaseGrant:
        raise DhcpClientError("dhcp_timeout", "Intentional test timeout to exercise T2 rebind.")

    def rebind(self, grant: DhcpLeaseGrant, relay_ip: str) -> DhcpLeaseGrant:
        return self.client.rebind(grant, relay_ip)

    def release(self, grant: DhcpLeaseGrant) -> None:
        return self.client.release(grant)


class _ForceExpiryClient(_ForceRebindClient):
    """Withhold renewal and rebind replies to exercise local lease expiry."""

    def renew(self, _grant: DhcpLeaseGrant, _relay_ip: str) -> DhcpLeaseGrant:
        raise DhcpClientError("dhcp_timeout", "Intentional test timeout until lease expiry.")

    def rebind(self, _grant: DhcpLeaseGrant, _relay_ip: str) -> DhcpLeaseGrant:
        raise DhcpClientError("dhcp_timeout", "Intentional test timeout until lease expiry.")


def _wait_for_lifecycle_event(
    client: _LifecycleProbeClient,
    interface: str,
    relay_ip: str,
    address_manager: DhcpAddressManager,
    *,
    maximum_lifetime: int,
    expected_event: LifecycleEvent,
) -> None:
    """Wait for one timed lifecycle event, then stop and clean up the lease."""
    offered = client.inspect_offer(relay_ip)
    lifetime = offered.lease.lifetime_seconds
    if lifetime > maximum_lifetime:
        raise DhcpClientError(
            "lease_too_long",
            f"Offered lease is {lifetime}s. Refusing to wait because the limit is {maximum_lifetime}s.",
        )

    lifecycle = DhcpLeaseLifecycle(client, address_manager, interface, relay_ip)
    try:
        acquired = lifecycle.start()
        grant = lifecycle.active_grant
        if grant is None:
            raise DhcpClientError("lifecycle_failed", "The lease lifecycle did not retain its ACK.")
        if expected_event is LifecycleEvent.RENEWED:
            expected_wait = max(1, grant.lease.lifetime_seconds // 2)
            event_name = "T1 renewal"
        elif expected_event is LifecycleEvent.REBOUND:
            expected_wait = max(1, grant.lease.lifetime_seconds * 7 // 8)
            event_name = "T2 rebind"
        else:
            expected_wait = grant.lease.lifetime_seconds
            event_name = "lease expiry"
        print(f"{acquired.detail} Waiting for {event_name}, about {expected_wait} seconds.")
        deadline = time.monotonic() + grant.lease.lifetime_seconds + 15
        while time.monotonic() < deadline:
            delay = lifecycle.seconds_until_action()
            if delay is not None and delay > 0:
                time.sleep(min(delay, 5.0))
                continue
            result = lifecycle.poll()
            if result is None:
                continue
            print(f"Lifecycle event: {result.event.value}. {result.detail}")
            if result.event is expected_event:
                if expected_event is LifecycleEvent.EXPIRED:
                    print("PASS lease expired and journaled address was removed.")
                    return
                renewed = lifecycle.active_grant
                if renewed is None:
                    raise DhcpClientError(
                        "lifecycle_failed", f"{event_name} completed without an active lease."
                    )
                print(
                    f"PASS {event_name} ACK received: address={renewed.lease.address}, "
                    f"lease={renewed.lease.lifetime_seconds}s."
                )
                return
            if result.event in {LifecycleEvent.EXPIRED, LifecycleEvent.REJECTED}:
                raise DhcpClientError("lifecycle_failed", result.detail)
        raise DhcpClientError(
            "lifecycle_timeout", f"No successful {event_name} before lease expiry."
        )
    finally:
        if lifecycle.active_grant is not None:
            print("Stopping the test lease and removing its journaled address.")
            lifecycle.stop()
            print("PASS DHCP lease released and journaled address removed.")


def network_snapshot(
    interface: str,
    *,
    runner: Callable[[Sequence[str]], Any] = _run_ip,
    ip_command: str = IP_COMMAND,
) -> tuple[ipaddress.IPv4Network, ...]:
    """Read other interfaces' IPv4 subnets and non-default routes."""
    address_result = runner([ip_command, "-j", "-4", "address", "show"])
    if address_result.returncode != 0:
        raise OSError(address_result.stderr.strip() or "Could not inspect local IPv4 addresses.")
    route_result = runner([ip_command, "-j", "-4", "route", "show"])
    if route_result.returncode != 0:
        raise OSError(route_result.stderr.strip() or "Could not inspect local IPv4 routes.")

    try:
        devices = json.loads(address_result.stdout)
        routes = json.loads(route_result.stdout)
    except (TypeError, json.JSONDecodeError) as exc:
        raise OSError("The ip utility returned invalid JSON.") from exc
    if not isinstance(devices, list) or not isinstance(routes, list):
        raise OSError("The ip utility returned an unexpected JSON structure.")

    networks: set[ipaddress.IPv4Network] = set()
    target_interface_networks: set[ipaddress.IPv4Network] = set()
    for device in devices:
        if not isinstance(device, dict):
            continue
        is_target_interface = device.get("ifname") == interface
        addresses = device.get("addr_info", [])
        if not isinstance(addresses, list):
            raise OSError("The ip utility returned malformed address data.")
        for address in addresses:
            if not isinstance(address, dict) or address.get("family") != "inet":
                continue
            try:
                address_network = ipaddress.IPv4Interface(
                    f"{address['local']}/{address['prefixlen']}"
                ).network
                if is_target_interface:
                    target_interface_networks.add(address_network)
                else:
                    networks.add(address_network)
            except (KeyError, ValueError, TypeError) as exc:
                raise OSError("Could not parse a local IPv4 address.") from exc

    for route in routes:
        if not isinstance(route, dict):
            raise OSError("The ip utility returned malformed route data.")
        destination = route.get("dst")
        if destination in (None, "default"):
            continue
        if not isinstance(destination, str):
            raise OSError("The ip utility returned an invalid route destination.")
        try:
            network = ipaddress.ip_network(destination, strict=False)
        except ValueError as exc:
            raise OSError("Could not parse a local route destination.") from exc
        if isinstance(network, ipaddress.IPv4Network):
            # The address-only probe may already have applied this lease. Ignore
            # only the matching kernel-connected route for that address; other
            # routes on the VPN adapter still participate in overlap checks.
            if route.get("dev") == interface and network in target_interface_networks:
                continue
            networks.add(network)
    return tuple(sorted(networks, key=lambda item: (int(item.network_address), item.prefixlen)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Probe DHCP on a SoftEther adapter without configuring the OS."
    )
    parser.add_argument("--interface", required=True, help="SoftEther TAP interface, e.g. vpn_vpngate")
    parser.add_argument("--relay", required=True, help="IPv4 address of the connected VPN relay")
    parser.add_argument(
        "--acquire-release",
        action="store_true",
        help=(
            "run DISCOVER/OFFER/REQUEST/ACK, then send DHCPRELEASE; "
            "never apply the address or routes/DNS"
        ),
    )
    parser.add_argument(
        "--apply-address",
        action="store_true",
        help=(
            "with --acquire-release, apply the validated IPv4 address to the "
            "VPN adapter, then remove that exact address after DHCPRELEASE"
        ),
    )
    parser.add_argument(
        "--renew-once",
        action="store_true",
        help=(
            "with --acquire-release, perform one immediate DHCP renewal before release; "
            "use with --apply-address to verify address refresh too"
        ),
    )
    parser.add_argument(
        "--wait-for-t1",
        action="store_true",
        help=(
            "apply the address and wait for the real T1 renewal using the "
            "DHCP lifecycle; refuses offers longer than --max-lifetime-seconds"
        ),
    )
    parser.add_argument(
        "--wait-for-t2",
        action="store_true",
        help=(
            "intentionally time out T1 renewals, then send a real DHCP rebind "
            "at T2; requires --acquire-release and --apply-address"
        ),
    )
    parser.add_argument(
        "--wait-for-expiry",
        action="store_true",
        help=(
            "intentionally withhold renewal and rebind replies until the lease "
            "expires, then verify local address cleanup"
        ),
    )
    parser.add_argument(
        "--max-lifetime-seconds",
        type=int,
        default=600,
        help="maximum lease duration accepted by --wait-for-t1 (default: 600)",
    )
    args = parser.parse_args(argv)
    if _VPN_INTERFACE_RE.fullmatch(args.interface) is None:
        parser.error("interface must be a vpn_* SoftEther adapter name")
    if args.apply_address and not args.acquire_release:
        parser.error("--apply-address requires --acquire-release")
    if args.renew_once and not args.acquire_release:
        parser.error("--renew-once requires --acquire-release")
    if args.wait_for_t1 and not (args.acquire_release and args.apply_address):
        parser.error("--wait-for-t1 requires --acquire-release and --apply-address")
    if args.wait_for_t2 and not (args.acquire_release and args.apply_address):
        parser.error("--wait-for-t2 requires --acquire-release and --apply-address")
    if args.wait_for_expiry and not (args.acquire_release and args.apply_address):
        parser.error("--wait-for-expiry requires --acquire-release and --apply-address")
    timed_modes = sum((args.wait_for_t1, args.wait_for_t2, args.wait_for_expiry))
    if timed_modes > 1:
        parser.error("choose only one timed lifecycle mode")
    if timed_modes and args.renew_once:
        parser.error("timed lifecycle modes cannot be combined with --renew-once")
    if not 300 <= args.max_lifetime_seconds <= 24 * 60 * 60:
        parser.error("--max-lifetime-seconds must be between 300 and 86400")
    try:
        relay_ip = ipaddress.IPv4Address(args.relay)
    except ipaddress.AddressValueError:
        parser.error("relay must be a valid IPv4 address")

    try:
        link_result = _run_ip([IP_COMMAND, "-j", "link", "show", "dev", args.interface])
        if link_result.returncode != 0:
            raise OSError(link_result.stderr.strip() or "Could not inspect the VPN adapter.")
        link_data = json.loads(link_result.stdout)
        if not isinstance(link_data, list):
            raise OSError("The ip utility returned unexpected adapter data.")
        device = next(
            item
            for item in link_data
            if isinstance(item, dict) and item.get("ifname") == args.interface
        )
        flags = device.get("flags", [])
        if not isinstance(flags, list) or "UP" not in flags:
            raise OSError(f"VPN adapter {args.interface} is not up.")
        mac = bytes.fromhex(device["address"].replace(":", ""))
        if len(mac) != 6:
            raise ValueError("adapter MAC address must contain six bytes")
        client = DhcpClient(
            args.interface,
            mac,
            lambda: network_snapshot(args.interface),
        )
        if args.apply_address:
            print(
                f"Address test: DHCP packets will use {args.interface}; the validated "
                "address will be applied temporarily, then removed. The default route "
                "and DNS will not be changed."
            )
        elif args.acquire_release:
            print(
                f"Probe only: DHCP packets will use {args.interface}; "
                "no address, route, or DNS will be configured."
            )
        else:
            print(
                f"Probe only: DHCP packets will use {args.interface}; "
                "no lease, address, route, or DNS will be configured."
            )
        if args.acquire_release:
            manager = None
            if args.apply_address:
                if os.geteuid() != 0:
                    raise OSError("--apply-address requires running the probe with sudo.")
                manager = DhcpAddressManager(AddressJournal(_probe_journal_path()))
                manager.recover()
            if timed_modes:
                assert manager is not None
                lifecycle_client: _LifecycleProbeClient
                if args.wait_for_expiry:
                    lifecycle_client = _ForceExpiryClient(client)
                    expected_event = LifecycleEvent.EXPIRED
                elif args.wait_for_t2:
                    lifecycle_client = _ForceRebindClient(client)
                    expected_event = LifecycleEvent.REBOUND
                else:
                    lifecycle_client = client
                    expected_event = LifecycleEvent.RENEWED
                _wait_for_lifecycle_event(
                    lifecycle_client,
                    args.interface,
                    str(relay_ip),
                    manager,
                    maximum_lifetime=args.max_lifetime_seconds,
                    expected_event=expected_event,
                )
            else:
                _acquire_release(
                    client,
                    args.interface,
                    str(relay_ip),
                    address_manager=manager,
                    renew_once=args.renew_once,
                )
        else:
            offer = client.inspect_offer(str(relay_ip))
            print(
                f"OFFER received (no lease requested): address={offer.lease.address}, "
                f"server={offer.server_identifier}, offered-lifetime={offer.lease.lifetime_seconds}s"
            )
        return 0
    except (
        DhcpClientError,
        AddressManagerError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
    ) as exc:
        print(f"DHCP transport probe failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
