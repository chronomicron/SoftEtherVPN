#!/usr/bin/env python3
"""Sentry companion process for the Linux GUI development preview."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime, UTC
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from .firewall_manager import FirewallTableManager
    from .network_session import DhcpNetworkSession, DhcpSessionStatus

if __package__:
    from . import process_logging as _process_logging
    from . import protocol as _protocol
    from . import vpncmd_parsers as _vpncmd_parsers
    from .network_state import interface_mac, linux_interface_name_for_nic
    from .route_plan import IPv4TunnelRoutePlan
else:
    import process_logging as _process_logging  # type: ignore[import-not-found, no-redef]
    import protocol as _protocol  # type: ignore[import-not-found, no-redef]
    import vpncmd_parsers as _vpncmd_parsers  # type: ignore[import-not-found, no-redef]
    from network_state import interface_mac, linux_interface_name_for_nic  # type: ignore[import-not-found, no-redef]
    from route_plan import IPv4TunnelRoutePlan  # type: ignore[import-not-found, no-redef]

PROTOCOL_VERSION = _protocol.PROTOCOL_VERSION
default_socket_path = _protocol.socket_path
create_rotating_logger = _process_logging.create_rotating_logger
redirect_process_output = _process_logging.redirect_process_output
certificate_was_rejected = _vpncmd_parsers.certificate_was_rejected
connection_is_established = _vpncmd_parsers.connection_is_established
connection_text_state = _vpncmd_parsers.connection_text_state
vpncmd_has_table_value = _vpncmd_parsers.vpncmd_has_table_value
vpncmd_table_value = _vpncmd_parsers.vpncmd_table_value

MAX_MESSAGE_BYTES = 4096
MAX_RESPONSE_BYTES = 32768
ALLOWED_MESSAGES = {"hello", "heartbeat", "get_status", "start_client", "stop_client"}
CONNECTION_MESSAGES = {"connect_vpngate", "disconnect_vpngate"}
LAB_MESSAGES = {"connect_lab", "disconnect_lab"}
FIREWALL_MESSAGES = {
    "enable_firewall", "release_firewall", "repair_firewall", "reset_managed_state"
}
VPNGATE_PROFILE = "SoftEtherGUI"
VPNGATE_NIC = "VPNGate"
VPNGATE_PORTS = (443, 5555, 992)
LAB_PROFILE = "lab-ipv6"
LAB_SERVER = "192.168.77.1"
LAB_PORT = 443
LAB_HUB = "IPV6LAB"
LAB_NIC = "lab6"


class MonitorState:
    def __init__(
        self,
        network_session: DhcpNetworkSession | None = None,
        firewall_manager: FirewallTableManager | None = None,
    ) -> None:
        self.started_at = time.monotonic()
        self.last_gui_heartbeat: float | None = None
        self.heartbeat_count = 0
        self.gui_instance_id: str | None = None
        self.gui_pid: int | None = None
        self.gui_uid: int | None = None
        self.gui_process_start_ticks: int | None = None
        self.instance_id = uuid.uuid4().hex
        self.network_session = network_session
        self.firewall_manager = firewall_manager
        self._last_network_status: DhcpSessionStatus | None = None
        self._event_number = 0
        self._events: deque[dict[str, object]] = deque(maxlen=100)
        self._events_lock = threading.Lock()
        self._action_lock = threading.Lock()
        self._softether_status_lock = threading.Lock()
        self._softether_status_checked_at = 0.0
        self._softether_status_cache: dict[str, str] = {
            "softether_client": "unknown",
            "vpn_connection": "unknown",
            "vpn_detail": "Checking SoftEther status…",
            "lab_vpn_connection": "unknown",
            "lab_vpn_detail": "Checking the optional VM lab profile…",
        }
        if self.network_session is not None:
            recovered = self.network_session.recover()
            self._observe_network_status(recovered)

    def log(self, message: str, level: str = "INFO") -> None:
        with self._events_lock:
            self._event_number += 1
            self._events.append(
                {
                    "id": f"{self.instance_id}:{self._event_number}",
                    "level": level,
                    "message": message[:800],
                    "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
                }
            )

    @staticmethod
    def _command_environment() -> dict[str, str]:
        environment = os.environ.copy()
        environment["LANG"] = "C"
        environment["LC_ALL"] = "C"
        return environment

    @staticmethod
    def _read_server_certificate(server_ip: str, port: int) -> str:
        """Read the leaf certificate for pinning; SoftEther verifies the pin on connect."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        context.minimum_version = ssl.TLSVersion.TLSv1
        context.set_ciphers("ALL:@SECLEVEL=0")
        with (
            socket.create_connection((server_ip, port), timeout=5.0) as connection,
            context.wrap_socket(connection, server_hostname=server_ip) as tls_connection,
        ):
            certificate_der = tls_connection.getpeercert(binary_form=True)
        if not certificate_der:
            raise ssl.SSLError("The server did not return a leaf certificate.")
        return ssl.DER_cert_to_PEM_cert(certificate_der)

    @staticmethod
    def _process_start_ticks(pid: int, expected_uid: int | None = None) -> int | None:
        try:
            process = Path("/proc") / str(pid)
            uid = os.getuid() if expected_uid is None else expected_uid
            if process.stat().st_uid != uid:
                return None
            stat_line = (process / "stat").read_text(encoding="ascii")
            fields = stat_line[stat_line.rfind(")") + 2 :].split()
            return int(fields[19])
        except (OSError, ValueError, IndexError):
            return None

    def _gui_process_alive(self) -> bool | None:
        if self.gui_pid is None or self.gui_process_start_ticks is None:
            return None
        return (
            self._process_start_ticks(self.gui_pid, self.gui_uid)
            == self.gui_process_start_ticks
        )

    def receive(
        self,
        message_type: str,
        *,
        gui_instance_id: str | None = None,
        peer_pid: int | None = None,
        peer_uid: int | None = None,
    ) -> dict[str, object]:
        now = time.monotonic()
        if message_type in {"hello", "heartbeat"}:
            self.last_gui_heartbeat = now
            self.heartbeat_count += 1
            if gui_instance_id is not None and peer_pid is not None:
                self.gui_instance_id = gui_instance_id
                self.gui_pid = peer_pid
                self.gui_uid = os.getuid() if peer_uid is None else peer_uid
                self.gui_process_start_ticks = self._process_start_ticks(
                    peer_pid, self.gui_uid
                )

        if self.last_gui_heartbeat is None:
            gui_status = "waiting"
        elif now - self.last_gui_heartbeat <= 6:
            gui_status = "connected"
        else:
            gui_status = "heartbeat_lost"

        with self._events_lock:
            events = list(self._events)[-24:]

        softether_status = self._get_softether_status()

        return {
            "version": PROTOCOL_VERSION,
            "type": "status",
            "sentry": "online",
            "gui": gui_status,
            "gui_instance_id": self.gui_instance_id,
            "gui_pid": self.gui_pid,
            "gui_process_alive": self._gui_process_alive(),
            "action_in_progress": self._action_lock.locked(),
            **softether_status,
            **self._network_status_fields(),
            **self._firewall_status_fields(),
            "protection": "not_implemented",
            "uptime_seconds": int(now - self.started_at),
            "heartbeat_count": self.heartbeat_count,
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "sentry_events": events,
        }

    def _firewall_status_fields(self) -> dict[str, object]:
        manager = self.firewall_manager
        if manager is None:
            return {
                "firewall_status": "not_managed",
                "firewall_detail": (
                    "Sentry firewall is not managed. Direct traffic may leave outside the VPN; "
                    "existing system firewall rules are not assessed."
                ),
                "firewall_enable_available": False,
                "firewall_release_available": False,
                "firewall_repair_available": False,
            }
        try:
            status = manager.inspect_status()
        except Exception as exc:
            return {
                "firewall_status": "unknown",
                "firewall_detail": f"Firewall status is unknown because Sentry could not verify it: {exc}",
                "firewall_enable_available": False,
                "firewall_release_available": False,
                "firewall_repair_available": False,
            }
        network = self.network_session.status if self.network_session is not None else None
        softether = self._softether_status_cache
        path_ready = bool(
            network is not None
            and network.phase == "active"
            and network.route_status == "active"
            and network.dns_status == "active"
            and softether.get("vpn_connection") == "connected"
        )
        can_enable = bool(
            status.state == "inactive"
            and path_ready
        )
        can_repair = bool(
            getattr(status, "orphaned_owned_table", False) is True
            or path_ready
            and (
                getattr(status, "repair_available", False) is True
                or status.state == "inactive"
            )
        )
        detail = status.detail
        if status.state == "active" and (
            network is None
            or network.phase != "active"
            or softether.get("vpn_connection") != "connected"
        ):
            detail += " The VPN path is not active; ordinary traffic remains blocked until this table is released."
        return {
            "firewall_status": status.state,
            "firewall_detail": detail,
            "firewall_enable_available": can_enable,
            "firewall_release_available": status.release_available,
            "firewall_repair_available": can_repair,
        }

    def control_firewall(self, action: str) -> dict[str, object]:
        """Explicitly apply or release only the Sentry-owned connected policy."""
        manager = self.firewall_manager
        if manager is None:
            return {
                "ok": False,
                "action": action,
                "code": "firewall_not_managed",
                "message": "Firewall controls are unavailable because this Sentry process does not manage firewall state.",
            }
        if action == "release_firewall":
            try:
                removed = manager.release()
            except Exception as exc:
                self.log(f"Could not release Sentry firewall table: {exc}", "ERROR")
                return {
                    "ok": False,
                    "action": action,
                    "code": "firewall_release_failed",
                    "message": "Sentry could not verify and release its firewall table.",
                    "details": str(exc),
                }
            self.log("Released the Sentry-owned connected-state firewall table.")
            return {
                "ok": True,
                "action": action,
                "message": (
                    "Sentry-owned firewall rules were removed. Ordinary traffic is now governed by the existing system firewall and routes."
                    if removed
                    else "The Sentry firewall table was already absent; its journal was cleared."
                ),
            }
        if action == "repair_firewall":
            try:
                current = manager.inspect_status()
                if current.orphaned_owned_table:
                    removed_tables = manager.reset_orphaned_owned_tables()
                    network = self.network_session.status if self.network_session is not None else None
                    path_ready = bool(
                        network is not None
                        and network.phase == "active"
                        and network.route_status == "active"
                        and network.dns_status == "active"
                        and self._softether_status_cache.get("vpn_connection") == "connected"
                    )
                    after_reset = manager.inspect_status()
                    if after_reset.state == "active":
                        self.log(
                            f"Reset {len(removed_tables)} orphaned SoftEtherVPN-GUI firewall table(s); "
                            "the journaled active Sentry policy was preserved."
                        )
                        return {
                            "ok": True,
                            "action": action,
                            "message": (
                                f"Reset {len(removed_tables)} orphaned SoftEtherVPN-GUI firewall table(s). "
                                "The current journaled Sentry firewall remains active."
                            ),
                        }
                    if path_ready and after_reset.repair_available:
                        underlay, tunnel, relay, port = self._connected_firewall_parameters()
                        manager.repair_missing_table(
                            underlay_interface=underlay,
                            tunnel_interface=tunnel,
                            relay_ip=relay,
                            relay_port=port,
                        )
                    elif path_ready and after_reset.state == "inactive":
                        underlay, tunnel, relay, port = self._connected_firewall_parameters()
                        manager.apply_connected_policy(
                            underlay_interface=underlay,
                            tunnel_interface=tunnel,
                            relay_ip=relay,
                            relay_port=port,
                        )
                    elif not path_ready:
                        self.log(
                            f"Reset {len(removed_tables)} orphaned SoftEtherVPN-GUI firewall table(s); "
                            "the VPN path was not verified, so no new firewall policy was applied."
                        )
                        return {
                            "ok": True,
                            "action": action,
                            "message": (
                                f"Reset {len(removed_tables)} orphaned SoftEtherVPN-GUI firewall table(s). "
                                "No new policy was applied. Connect and verify the VPN before enabling protection."
                            ),
                        }
                    else:
                        raise RuntimeError(
                            "Orphaned tables were reset, but the remaining Sentry state is not safe to repair."
                        )
                elif current.repair_available:
                    underlay, tunnel, relay, port = self._connected_firewall_parameters()
                    manager.repair_missing_table(
                        underlay_interface=underlay,
                        tunnel_interface=tunnel,
                        relay_ip=relay,
                        relay_port=port,
                    )
                elif current.state == "inactive":
                    underlay, tunnel, relay, port = self._connected_firewall_parameters()
                    manager.apply_connected_policy(
                        underlay_interface=underlay,
                        tunnel_interface=tunnel,
                        relay_ip=relay,
                        relay_port=port,
                    )
                else:
                    raise RuntimeError(
                        "Repair is available only for an inactive or journaled missing Sentry table."
                    )
            except Exception as exc:
                self.log(f"Could not repair Sentry firewall table: {exc}", "ERROR")
                return {
                    "ok": False,
                    "action": action,
                    "code": "firewall_repair_failed",
                    "message": "Sentry could not safely repair or apply its firewall policy.",
                    "details": str(exc),
                }
            self.log("Repaired or applied the Sentry-owned connected-state firewall policy.")
            return {
                "ok": True,
                "action": action,
                "message": "Sentry repaired and verified its connected-state firewall policy.",
            }
        if action != "enable_firewall":
            return {
                "ok": False,
                "action": action,
                "code": "unsupported_firewall_action",
                "message": "Unsupported firewall action.",
            }

        try:
            current = manager.inspect_status()
        except Exception as exc:
            self.log(f"Could not inspect firewall before enable: {exc}", "ERROR")
            return {
                "ok": False,
                "action": action,
                "code": "firewall_state_unknown",
                "message": "Sentry cannot enable the firewall while its current state is unknown.",
                "details": str(exc),
            }
        if current.state == "active":
            return {
                "ok": True,
                "action": action,
                "code": "already_active",
                "message": "The Sentry connected-state firewall is already active.",
            }
        if current.state != "inactive":
            return {
                "ok": False,
                "action": action,
                "code": "firewall_state_unknown",
                "message": "Sentry cannot enable the firewall while existing table ownership or firewall state is unknown.",
                "details": current.detail,
            }

        try:
            underlay, tunnel, relay, port = self._connected_firewall_parameters()
            manager.apply_connected_policy(
                underlay_interface=underlay,
                tunnel_interface=tunnel,
                relay_ip=relay,
                relay_port=port,
            )
        except Exception as exc:
            self.log(f"Could not enable connected-state firewall: {exc}", "ERROR")
            return {
                "ok": False,
                "action": action,
                "code": "firewall_enable_failed",
                "message": "Sentry could not safely enable the connected-state firewall.",
                "details": str(exc),
            }
        self.log("Enabled the Sentry connected-state firewall.")
        return {
            "ok": True,
            "action": action,
            "message": (
                "Sentry enabled the connected-state firewall. Traffic outside the VPN is "
                "restricted to the selected relay and essential DHCP packets. Forwarded "
                "traffic is blocked while the firewall is active."
            ),
        }

    def reset_managed_state(self) -> dict[str, object]:
        """Return app-owned VPN/network/firewall state to its safe idle baseline.

        This deliberately does not flush nftables or stop unrelated services.
        Network journals must be restored before the Sentry-owned firewall is
        released, so a failed route/DNS cleanup keeps the firewall in place.
        """
        action = "reset_managed_state"
        completed: list[str] = []
        errors: list[str] = []

        softether = self._get_softether_status()
        if softether.get("vpn_connection") in {"connected", "connecting"}:
            disconnected = self._run_vpncmd(
                ["AccountDisconnect", VPNGATE_PROFILE], privileged=False
            )
            response_text = str(disconnected.get("message", ""))
            already_disconnected = (
                "error code: 37" in response_text.casefold()
                and "not connected" in response_text.casefold()
            )
            if disconnected.get("ok") is True or already_disconnected:
                completed.append("disconnected the app-managed VPN")
            else:
                errors.append(str(disconnected.get("details") or disconnected.get("message")))
        else:
            completed.append("app-managed VPN was already disconnected")

        network = self.stop_network_session()
        if network is None or network.phase == "idle":
            completed.append("restored Sentry-managed address, routes, and DNS")
        else:
            errors.append(network.detail or f"Network cleanup ended in state {network.phase}.")

        network = self.network_session.status if self.network_session is not None else None
        network_ready = network is None or (
            network.phase == "idle"
            and network.route_status in {"restored", "idle", "not_managed"}
            and network.dns_status in {"restored", "idle", "not_managed"}
        )
        if not network_ready:
            errors.append(
                network.detail if network is not None and network.detail
                else "Sentry could not verify that its journaled network settings were restored."
            )

        if network_ready:
            latest = self._get_softether_status()
            client_stopped = False
            if latest.get("softether_client") == "running":
                stopped = self.control_softether_client("stop_client")
                if stopped.get("ok") is True:
                    with self._softether_status_lock:
                        self._softether_status_checked_at = 0.0
                    verified = self._get_softether_status()
                    if verified.get("softether_client") == "stopped":
                        client_stopped = True
                        completed.append("stopped the SoftEther VPN Client service")
                    else:
                        errors.append("SoftEther stop returned success, but Sentry could not verify the service stopped.")
                else:
                    errors.append(str(stopped.get("details") or stopped.get("message")))
            elif latest.get("softether_client") == "stopped":
                client_stopped = True
                completed.append("SoftEther VPN Client service was already stopped")
            else:
                errors.append("Sentry could not verify the SoftEther VPN Client service state.")

            manager = self.firewall_manager
            if manager is None:
                completed.append("no system firewall is managed in preview mode")
            elif not client_stopped:
                errors.append("Sentry left its firewall active because the VPN Client did not stop.")
            else:
                try:
                    status = manager.inspect_status()
                    if status.orphaned_owned_table:
                        removed = manager.reset_orphaned_owned_tables()
                        completed.append(f"removed {len(removed)} orphaned Sentry-owned firewall table(s)")
                    status = manager.inspect_status()
                    if status.release_available:
                        manager.release()
                        completed.append("released the journaled Sentry firewall table")
                    elif status.state == "inactive":
                        completed.append("Sentry firewall was already inactive")
                    else:
                        raise RuntimeError(status.detail)
                    if manager.inspect_status().state != "inactive":
                        raise RuntimeError("Sentry firewall did not verify as inactive after reset.")
                except Exception as exc:
                    errors.append(f"Sentry-owned firewall cleanup failed: {exc}")

        if errors:
            message = "Reset did not finish completely. Review the details before reconnecting."
            self.log(f"Managed reset incomplete. Completed: {completed}. Issues: {errors}.", "ERROR")
            return {
                "ok": False,
                "action": action,
                "code": "reset_incomplete",
                "message": message,
                "details": "\n".join(f"• {item}" for item in [*completed, *errors]),
            }

        message = "Sentry cleanup completed. VPN is disconnected, the SoftEther service is stopped, and Sentry-managed network/firewall state is clear."
        self.log(f"Managed reset completed. {', '.join(completed)}.")
        return {
            "ok": True,
            "action": action,
            "message": message,
            "details": "\n".join(f"• {item}" for item in completed),
        }

    def _connected_firewall_parameters(self) -> tuple[str, str, str, int]:
        """Derive and verify all firewall parameters from Sentry-owned live state."""
        network_session = self.network_session
        if network_session is None:
            raise RuntimeError("Managed DHCP and route state is unavailable.")
        network = network_session.status
        if (
            network.phase != "active"
            or network.route_status != "active"
            or network.dns_status != "active"
            or not network.interface
            or not network.relay_ip
        ):
            raise RuntimeError("A connected VPN, active DHCP lease, IPv4 routes, and VPN DNS are required.")

        with self._softether_status_lock:
            self._softether_status_checked_at = 0.0
        softether = self._get_softether_status()
        if softether.get("softether_client") != "running" or softether.get("vpn_connection") != "connected":
            raise RuntimeError("SoftEther no longer reports the app-managed VPN profile connected.")
        if softether.get("vpn_server_ip") != network.relay_ip:
            raise RuntimeError("The connected SoftEther relay does not match the active DHCP session.")

        account = self._run_vpncmd(["AccountGet", VPNGATE_PROFILE], privileged=False, timeout=3.0)
        account_text = str(account.get("message", ""))
        if account.get("ok") is not True:
            raise RuntimeError("Could not verify the app-managed VPN account settings.")
        host_text = vpncmd_table_value(account_text, "Destination VPN Server Host Name")
        port_text = vpncmd_table_value(account_text, "Destination VPN Server Port Number")
        hub = vpncmd_table_value(account_text, "Destination VPN Server Virtual Hub Name")
        adapter = vpncmd_table_value(account_text, "Device Name Used for Connection")
        if host_text is None or port_text is None or hub is None or adapter is None:
            raise RuntimeError("The app-managed VPN account settings are incomplete.")
        try:
            account_host = str(ipaddress.IPv4Address(host_text))
            port = int(port_text)
        except (ipaddress.AddressValueError, ValueError) as exc:
            raise RuntimeError("The app-managed VPN relay address or port is invalid.") from exc
        if account_host != network.relay_ip or not 1 <= port <= 65535:
            raise RuntimeError("The app-managed account endpoint does not match the active VPN session.")
        if hub.casefold() != "vpngate" or adapter.casefold() != VPNGATE_NIC.casefold():
            raise RuntimeError("The app-managed VPN account uses an unexpected hub or adapter.")

        configurator = getattr(network_session, "network_configurator", None)
        routes_manager = getattr(configurator, "routes", None)
        journal = getattr(routes_manager, "journal", None)
        route_specs = journal.load() if journal is not None else None
        if route_specs is None or len(route_specs) != 3:
            raise RuntimeError("Sentry's active IPv4 route journal is missing or incomplete.")
        plan = IPv4TunnelRoutePlan(route_specs[0], (route_specs[1], route_specs[2]))
        expected_relay = ipaddress.IPv4Network(f"{network.relay_ip}/32")
        if plan.relay_route.destination != expected_relay:
            raise RuntimeError("Sentry's relay route journal does not match the connected server.")
        if plan.relay_route.interface == network.interface:
            raise RuntimeError("Sentry could not identify a distinct physical underlay interface.")
        if any(route.interface != network.interface for route in plan.tunnel_routes):
            raise RuntimeError("Sentry's tunnel route journal does not match the VPN adapter.")
        if routes_manager is None:
            raise RuntimeError("Sentry's IPv4 route manager is unavailable.")
        routes_manager.verify_active_paths(plan)
        return plan.relay_route.interface, network.interface, network.relay_ip, port

    def _network_status_fields(self) -> dict[str, object]:
        session = self.network_session
        if session is None:
            return {
                "dhcp_status": "not_managed",
                "dhcp_interface": None,
                "dhcp_relay_ip": None,
                "dhcp_address": None,
                "dhcp_lifetime_seconds": None,
                "dhcp_detail": "DHCP is not managed by this Sentry process.",
                "route_status": "not_managed",
                "dns_status": "not_managed",
            }
        status = session.status
        return {
            "dhcp_status": status.phase,
            "dhcp_interface": status.interface,
            "dhcp_relay_ip": status.relay_ip,
            "dhcp_address": status.address,
            "dhcp_lifetime_seconds": status.lifetime_seconds,
            "dhcp_detail": status.detail,
            "route_status": status.route_status,
            "dns_status": status.dns_status,
        }

    def _observe_network_status(self, status: DhcpSessionStatus) -> DhcpSessionStatus:
        if status != self._last_network_status:
            level = (
                "ERROR"
                if status.phase in {"failed", "recovery_failed", "cleanup_pending"}
                else "WARN" if status.phase == "guarded" else "INFO"
            )
            details = f" {status.detail}" if status.detail else ""
            address = f" Address {status.address}." if status.address else ""
            self.log(f"DHCP state changed: {status.phase}.{address}{details}", level)
            self._last_network_status = status
        return status

    def poll_network_session(self) -> DhcpSessionStatus | None:
        session = self.network_session
        if session is None:
            return None
        return self._observe_network_status(session.poll())

    def reconcile_network_with_softether(self) -> DhcpSessionStatus | None:
        """Drop the managed adapter address when SoftEther reports tunnel loss."""
        session = self.network_session
        if session is None or session.status.phase not in {"active", "cleanup_pending"}:
            return None
        softether = self._get_softether_status()
        if softether.get("softether_client") == "stopped" or softether.get(
            "vpn_connection"
        ) == "disconnected":
            return self._observe_network_status(session.vpn_lost())
        return None

    def start_network_session(self, relay_ip: str) -> DhcpSessionStatus | None:
        session = self.network_session
        if session is None:
            return None
        try:
            interface = self._vpngate_linux_interface()
        except OSError as error:
            return self._observe_network_status(session.report_start_failure(str(error)))
        status = session.start(interface, relay_ip)
        return self._observe_network_status(status)

    def _vpngate_linux_interface(self) -> str:
        nic_list = self._run_vpncmd(["NicList"], privileged=False, timeout=3.0)
        if not nic_list["ok"]:
            raise OSError(
                str(nic_list.get("message", "SoftEther adapter list is unavailable."))
            )
        if not vpncmd_has_table_value(
            str(nic_list.get("message", "")), "Virtual Network Adapter Name", VPNGATE_NIC
        ):
            raise OSError(f"SoftEther virtual adapter {VPNGATE_NIC} is not present.")
        interface = linux_interface_name_for_nic(VPNGATE_NIC)
        # NicGetSetting is Windows-only in SoftEther. On Linux Cedar creates
        # the TAP device from the adapter name, so verify that exact link.
        interface_mac(interface)
        return interface

    def stop_network_session(self) -> DhcpSessionStatus | None:
        session = self.network_session
        if session is None:
            return None
        return self._observe_network_status(session.stop())

    def _get_softether_status(self) -> dict[str, str]:
        """Read and briefly cache client service and app-profile state without prompting."""
        with self._softether_status_lock:
            if time.monotonic() - self._softether_status_checked_at < 4.0:
                return dict(self._softether_status_cache)

            nic_list = self._run_vpncmd(["NicList"], privileged=False, timeout=3.0)
            lab_account_text: str | None = None
            if not nic_list["ok"]:
                detail = str(nic_list.get("message", ""))
                if "connection to the server failed" in detail.casefold():
                    status = {
                        "softether_client": "stopped",
                        "vpn_connection": "unavailable",
                        "vpn_detail": "SoftEther VPN Client service is not running.",
                    }
                else:
                    status = {
                        "softether_client": "unknown",
                        "vpn_connection": "unknown",
                        "vpn_detail": "Could not query the SoftEther VPN Client.",
                    }
            else:
                account_list = self._run_vpncmd(
                    ["AccountList"], privileged=False, timeout=3.0
                )
                if account_list.get("ok") is True:
                    lab_account_text = str(account_list.get("message", ""))
                if not account_list["ok"]:
                    status = {
                        "softether_client": "running",
                        "vpn_connection": "unknown",
                        "vpn_detail": "SoftEther Client is running; VPN profile status is unavailable.",
                    }
                elif VPNGATE_PROFILE.casefold() not in str(account_list.get("message", "")).casefold():
                    status = {
                        "softether_client": "running",
                        "vpn_connection": "disconnected",
                        "vpn_detail": "SoftEther Client is running; this app has no VPN Gate profile yet.",
                    }
                else:
                    account_status = self._run_vpncmd(
                        ["AccountStatusGet", VPNGATE_PROFILE], privileged=False, timeout=3.0
                    )
                    detail = str(account_status.get("message", ""))
                    vpn_state = connection_text_state(detail)
                    if vpn_state == "connected":
                        vpn_detail = "SoftEther Client is running; the app-managed VPN Gate profile is connected."
                    elif vpn_state == "connecting":
                        vpn_detail = "SoftEther Client is running; the app-managed VPN Gate profile is connecting."
                    elif vpn_state == "disconnected":
                        vpn_detail = "SoftEther Client is running; the app-managed VPN Gate profile is disconnected."
                    else:
                        vpn_state = "unknown"
                        vpn_detail = "SoftEther Client is running; VPN Gate connection status is unclear."
                    status = {
                        "softether_client": "running",
                        "vpn_connection": vpn_state,
                        "vpn_detail": vpn_detail,
                    }
                    if vpn_state == "connected":
                        status["vpn_detail"] = f"{vpn_detail} {self._vpn_network_summary()}"
                        server_ip = _vpncmd_parsers.vpncmd_server_ipv4(detail)
                        if server_ip is not None:
                            status["vpn_server_ip"] = server_ip

            status.update(
                self._lab_profile_status(
                    status.get("softether_client", "unknown"), lab_account_text
                )
            )
            self._softether_status_cache = status
            self._softether_status_checked_at = time.monotonic()
            return dict(status)

    def _lab_profile_status(
        self, client_state: str, account_text: str | None
    ) -> dict[str, str]:
        """Report the fixed optional VM lab profile without changing its network state."""
        if client_state != "running":
            return {
                "lab_vpn_connection": "unavailable",
                "lab_vpn_detail": "The SoftEther Client service is not running.",
            }
        if account_text is None:
            return {
                "lab_vpn_connection": "unknown",
                "lab_vpn_detail": "Could not inspect the VM lab profile.",
            }
        if not vpncmd_has_table_value(
            account_text, "VPN Connection Setting Name", LAB_PROFILE
        ):
            return {
                "lab_vpn_connection": "not_configured",
                "lab_vpn_detail": f"The fixed {LAB_PROFILE} profile is not configured.",
            }
        result = self._run_vpncmd(
            ["AccountStatusGet", LAB_PROFILE], privileged=False, timeout=3.0
        )
        detail = str(result.get("message", ""))
        state = connection_text_state(detail)
        if state == "unknown" and result.get("ok") is not True:
            state = "unknown"
        if state not in {"connected", "connecting", "disconnected"}:
            state = "unknown"
        descriptions = {
            "connected": "The VM lab profile is connected. Routes and DNS are unchanged by Sentry.",
            "connecting": "The VM lab profile is connecting. Routes and DNS are unchanged by Sentry.",
            "disconnected": "The VM lab profile is disconnected. Routes and DNS are unchanged by Sentry.",
            "unknown": "The VM lab profile status could not be determined.",
        }
        return {"lab_vpn_connection": state, "lab_vpn_detail": descriptions[state]}

    def connect_lab(self) -> dict[str, object]:
        """Connect only the pre-created, fixed VM lab account without network setup."""
        if self.network_session is not None and self.network_session.status.phase not in {
            "idle", "failed"
        }:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "managed_vpn_active",
                "message": "Disconnect the app-managed VPN Gate session before connecting the VM lab profile.",
            }

        client = self._run_vpncmd(["NicList"], privileged=False, timeout=3.0)
        if client.get("ok") is not True:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "service_not_running",
                "message": "Start the SoftEther VPN Client service before connecting the VM lab profile.",
                "details": str(client.get("message", "")),
            }

        account = self._run_vpncmd(["AccountGet", LAB_PROFILE], privileged=False, timeout=3.0)
        account_text = str(account.get("message", ""))
        if account.get("ok") is not True:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "lab_profile_missing",
                "message": f"The pre-created {LAB_PROFILE} account is unavailable. Create it with vpncmd first.",
                "details": account_text,
            }
        host = vpncmd_table_value(account_text, "Destination VPN Server Host Name")
        port_text = vpncmd_table_value(account_text, "Destination VPN Server Port Number")
        hub = vpncmd_table_value(account_text, "Destination VPN Server Virtual Hub Name")
        nic = vpncmd_table_value(account_text, "Device Name Used for Connection")
        try:
            valid_port = int(port_text or "") == LAB_PORT
        except ValueError:
            valid_port = False
        if (
            host != LAB_SERVER
            or not valid_port
            or (hub or "").casefold() != LAB_HUB.casefold()
            or (nic or "").casefold() != LAB_NIC.casefold()
        ):
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "lab_profile_mismatch",
                "message": "The lab profile settings do not match the fixed VM test endpoint and adapter.",
                "details": f"Expected {LAB_SERVER}:{LAB_PORT}, hub {LAB_HUB}, adapter {LAB_NIC}.",
            }

        account_list = self._run_vpncmd(["AccountList"], privileged=False, timeout=3.0)
        if account_list.get("ok") is not True:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "profile_status_unknown",
                "message": "Sentry could not verify that other SoftEther profiles are disconnected.",
                "details": str(account_list.get("message", "")),
            }
        active_profiles = _vpncmd_parsers.vpncmd_active_account_names(
            str(account_list.get("message", ""))
        )
        conflicting_profiles = [
            profile
            for profile in active_profiles
            if profile.casefold() != LAB_PROFILE.casefold()
        ]
        if conflicting_profiles:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "connection_conflict",
                "message": "Disconnect other SoftEther profiles before connecting the VM lab profile.",
                "details": "Active profiles: " + ", ".join(conflicting_profiles),
            }

        current = self._run_vpncmd(
            ["AccountStatusGet", LAB_PROFILE], privileged=False, timeout=3.0
        )
        if current.get("ok") is True and connection_text_state(str(current.get("message", ""))) == "connected":
            return {
                "ok": True,
                "action": "connect_lab",
                "message": "The VM lab profile is already connected.",
            }
        command = self._run_vpncmd(["AccountConnect", LAB_PROFILE], privileged=False, timeout=10.0)
        if command.get("ok") is not True:
            return {
                "ok": False,
                "action": "connect_lab",
                "code": "connect_failed",
                "message": "SoftEther could not start the VM lab connection.",
                "details": str(command.get("message", "")),
            }

        deadline = time.monotonic() + 30.0
        last_detail = str(command.get("message", ""))
        while time.monotonic() < deadline:
            status = self._run_vpncmd(
                ["AccountStatusGet", LAB_PROFILE], privileged=False, timeout=3.0
            )
            last_detail = str(status.get("message", ""))
            state = connection_text_state(last_detail) if status.get("ok") is True else "unknown"
            if state == "connected":
                self.log(f"Connected the fixed VM lab profile to {LAB_SERVER}:{LAB_PORT}.")
                return {
                    "ok": True,
                    "action": "connect_lab",
                    "message": f"Connected to the VM lab server at {LAB_SERVER}:{LAB_PORT}. Routes and DNS were left unchanged.",
                    "server_ip": LAB_SERVER,
                    "port": LAB_PORT,
                }
            if state == "disconnected":
                break
            time.sleep(0.5)
        return {
            "ok": False,
            "action": "connect_lab",
            "code": "server_unreachable",
            "message": "The VM lab profile did not establish a session.",
            "details": last_detail,
        }

    def disconnect_lab(self) -> dict[str, object]:
        """Disconnect only the fixed VM lab account, leaving manual test routes alone."""
        result = self._run_vpncmd(["AccountDisconnect", LAB_PROFILE], privileged=False, timeout=10.0)
        if result.get("ok") is True:
            self.log("Disconnected the fixed VM lab profile. Sentry did not change routes or DNS.")
            return {
                "ok": True,
                "action": "disconnect_lab",
                "message": "VM lab profile disconnected. Routes and DNS were left unchanged.",
            }
        return {
            "ok": False,
            "action": "disconnect_lab",
            "code": "disconnect_failed",
            "message": "Could not disconnect the VM lab profile.",
            "details": str(result.get("message", "")),
        }

    def _vpn_network_summary(self) -> str:
        """Report adapter address and IPv4/IPv6 default routes without changing networking."""
        ip_binary = shutil.which("ip")
        if not ip_binary:
            return "Network check unavailable because the ip command was not found."
        try:
            interface = self._vpngate_linux_interface()
        except OSError as error:
            return f"Could not correlate the VPN adapter with Linux: {error}"
        try:
            address_result = subprocess.run(
                [ip_binary, "-j", "-4", "address", "show", "dev", interface],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            route_result = subprocess.run(
                [ip_binary, "-j", "route", "show", "default"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            ipv6_address_result = subprocess.run(
                [ip_binary, "-j", "-6", "address", "show", "dev", interface],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            ipv6_route_result = subprocess.run(
                [ip_binary, "-j", "-6", "route", "show", "default"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if address_result.returncode != 0 or route_result.returncode != 0:
                return "Could not inspect the VPN adapter address and system default route."
            address_data = json.loads(address_result.stdout or "[]")
            route_data = json.loads(route_result.stdout or "[]")
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return "Could not inspect the VPN adapter address and system default route."

        addresses: list[str] = []
        if isinstance(address_data, list):
            for link in address_data:
                if not isinstance(link, dict) or link.get("ifname") != interface:
                    continue
                info = link.get("addr_info", [])
                if isinstance(info, list):
                    addresses.extend(
                        str(address["local"])
                        for address in info
                        if isinstance(address, dict)
                        and address.get("family") == "inet"
                        and isinstance(address.get("local"), str)
                    )

        default_devices = sorted(
            {
                str(route["dev"])
                for route in route_data
                if isinstance(route, dict) and isinstance(route.get("dev"), str)
            }
        ) if isinstance(route_data, list) else []
        address_text = (
            f"VPN adapter {interface} has IPv4 address {', '.join(addresses)}."
            if addresses
            else f"VPN adapter {interface} has no IPv4 address."
        )
        if not default_devices:
            route_text = "No system default route was found."
        elif default_devices == [interface]:
            route_text = f"The system default route uses {interface}; DNS and actual egress remain unverified."
        else:
            route_text = f"The system default route uses {', '.join(default_devices)}, not {interface}."

        if ipv6_address_result.returncode == 0 and ipv6_route_result.returncode == 0:
            try:
                ipv6_address_data = json.loads(ipv6_address_result.stdout or "[]")
                ipv6_route_data = json.loads(ipv6_route_result.stdout or "[]")
            except json.JSONDecodeError:
                ipv6_text = "IPv6 route and adapter diagnostics are unavailable."
            else:
                ipv6_addresses: list[str] = []
                if isinstance(ipv6_address_data, list):
                    for link in ipv6_address_data:
                        if not isinstance(link, dict) or link.get("ifname") != interface:
                            continue
                        info = link.get("addr_info", [])
                        if isinstance(info, list):
                            ipv6_addresses.extend(
                                str(address["local"])
                                for address in info
                                if isinstance(address, dict)
                                and address.get("family") == "inet6"
                                and isinstance(address.get("local"), str)
                            )
                ipv6_devices = sorted(
                    {
                        str(route["dev"])
                        for route in ipv6_route_data
                        if isinstance(route, dict) and isinstance(route.get("dev"), str)
                    }
                ) if isinstance(ipv6_route_data, list) else []
                ipv6_address_text = (
                    f"VPN adapter {interface} has IPv6 address(es) {', '.join(ipv6_addresses)}."
                    if ipv6_addresses
                    else f"VPN adapter {interface} has no IPv6 address."
                )
                if not ipv6_devices:
                    ipv6_route_text = "No IPv6 default route was found."
                elif ipv6_devices == [interface]:
                    ipv6_route_text = f"The IPv6 default route uses {interface}."
                else:
                    ipv6_route_text = (
                        f"The IPv6 default route uses {', '.join(ipv6_devices)}, not {interface}."
                    )
                ipv6_text = f"{ipv6_address_text} {ipv6_route_text}"
        else:
            ipv6_text = "IPv6 route and adapter diagnostics are unavailable."
        return f"{address_text} {route_text} {ipv6_text}"

    def control_softether_client(self, action: str) -> dict[str, object]:
        """Request authorization, then run one fixed SoftEther client command."""
        commands = {"start_client": "start", "stop_client": "stop"}
        command = commands.get(action)
        if command is None:
            return {"ok": False, "action": action, "message": "Unsupported client service action."}
        self.log(f"Received request to {command} the SoftEther VPN Client.")

        if command == "stop" and self.network_session is not None:
            network_status = self.stop_network_session()
            if network_status is not None and network_status.phase not in {"idle", "failed", "vpn_lost"}:
                return {
                    "ok": False,
                    "action": action,
                    "code": "network_cleanup_failed",
                    "message": "Sentry kept the VPN service running because route or DNS cleanup needs attention.",
                    "details": network_status.detail,
                }

        binary_name = shutil.which("vpnclient")
        if not binary_name:
            self.log("vpnclient was not found in PATH.", "ERROR")
            return {"ok": False, "action": action, "message": "vpnclient was not found in PATH."}

        binary = Path(binary_name).resolve()
        working_directory = binary.parent
        if not binary.is_file() or not (working_directory / "hamcore.se2").is_file():
            self.log(f"SoftEther installation is incomplete under {working_directory}.", "ERROR")
            return {
                "ok": False,
                "action": action,
                "message": f"SoftEther files are incomplete under {working_directory} (hamcore.se2 missing).",
            }

        if os.geteuid() == 0:
            argv = [str(binary), command]
        else:
            pkexec = shutil.which("pkexec")
            if not pkexec:
                self.log("Cannot request authorization because pkexec is unavailable.", "ERROR")
                return {
                    "ok": False,
                    "action": action,
                    "message": "pkexec is unavailable; install Polkit support to authorize this service action.",
                }
            argv = [pkexec, str(binary), command]

        self.log(f"Running the fixed vpnclient {command} command.")
        try:
            result = subprocess.run(
                argv,
                cwd=working_directory,
                env=self._command_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=75,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.log(f"vpnclient {command} timed out while waiting for authorization or service control.", "ERROR")
            return {
                "ok": False,
                "action": action,
                "message": "Timed out waiting for authorization or service control.",
            }
        except OSError as error:
            self.log(f"Could not run vpnclient {command}: {error}", "ERROR")
            return {"ok": False, "action": action, "message": f"Could not run SoftEther client: {error}"}

        output = result.stdout.strip()[-1500:]
        self.log(
            f"vpnclient {command} result (exit {result.returncode}): "
            f"{output[:650] or '(no output)' }",
            "DEBUG",
        )
        if result.returncode == 0:
            self.log(f"vpnclient {command} completed successfully.")
            return {
                "ok": True,
                "action": action,
                "message": output or f"SoftEther VPN Client {command} command completed.",
            }
        self.log(f"vpnclient {command} failed with exit code {result.returncode}.", "ERROR")
        return {
            "ok": False,
            "action": action,
            "message": output or f"SoftEther client {command} failed with exit code {result.returncode}.",
            "return_code": result.returncode,
        }

    def _run_vpncmd(
        self, arguments: list[str], *, privileged: bool = True, timeout: float = 20.0
    ) -> dict[str, object]:
        command_text = self._format_debug_command(arguments)
        self.log(f"vpncmd request: {command_text}", "DEBUG")
        binary_name = shutil.which("vpncmd")
        if not binary_name:
            return {"ok": False, "message": "vpncmd was not found in PATH."}
        binary = Path(binary_name).resolve()
        if not binary.is_file() or not (binary.parent / "hamcore.se2").is_file():
            return {"ok": False, "message": f"SoftEther files are incomplete under {binary.parent}."}
        argv = [str(binary), "localhost", "/CLIENT", "/CMD", *arguments]
        if privileged and os.geteuid() != 0:
            pkexec = shutil.which("pkexec")
            if not pkexec:
                return {"ok": False, "message": "pkexec is unavailable for SoftEther client management."}
            argv.insert(0, pkexec)
        try:
            result = subprocess.run(
                argv,
                cwd=binary.parent,
                env=self._command_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": f"vpncmd {arguments[0]} timed out."}
        except OSError as error:
            return {"ok": False, "message": f"Could not run vpncmd: {error}"}
        output = result.stdout.strip()[-2500:]
        self.log(
            f"vpncmd result (exit {result.returncode}): {output[:650] or '(no output)' }",
            "DEBUG",
        )
        return {
            "ok": result.returncode == 0,
            "message": output or f"vpncmd {arguments[0]} exited with code {result.returncode}.",
            "return_code": result.returncode,
        }

    def _run_vpncmd_batch(
        self, commands: list[list[str]], *, privileged: bool = False, timeout: float = 45.0
    ) -> dict[str, object]:
        """Run fixed management commands in one vpncmd invocation."""
        command_summary = " ; ".join(self._format_debug_command(command) for command in commands)
        self.log(f"vpncmd batch request: {command_summary}", "DEBUG")
        binary_name = shutil.which("vpncmd")
        if not binary_name:
            return {"ok": False, "message": "vpncmd was not found in PATH."}
        binary = Path(binary_name).resolve()
        if not binary.is_file() or not (binary.parent / "hamcore.se2").is_file():
            return {"ok": False, "message": f"SoftEther files are incomplete under {binary.parent}."}
        script_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".txt", prefix="softether-vpncmd-", delete=False
            ) as command_file:
                script_path = Path(command_file.name)
                for command in commands:
                    command_file.write(" ".join(command) + "\n")
            argv = [str(binary), "localhost", "/CLIENT", f"/IN:{script_path}"]
            if privileged and os.geteuid() != 0:
                pkexec = shutil.which("pkexec")
                if not pkexec:
                    return {"ok": False, "message": "pkexec is unavailable for SoftEther client management."}
                argv.insert(0, pkexec)
            result = subprocess.run(
                argv,
                cwd=binary.parent,
                env=self._command_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": "Timed out waiting for authorization or SoftEther commands."}
        except OSError as error:
            return {"ok": False, "message": f"Could not run SoftEther command batch: {error}"}
        finally:
            if script_path is not None:
                script_path.unlink(missing_ok=True)
        full_output = result.stdout.strip()
        output = full_output[-6000:]
        self.log(
            f"vpncmd batch result (exit {result.returncode}): {output[:650] or '(no output)' }",
            "DEBUG",
        )
        lower_output = full_output.casefold()
        completed_commands = lower_output.count("the command completed successfully.")
        error_marker = re.search(
            r"command not found|error occurred|error executing command|permission denied|access denied",
            lower_output,
        ) is not None
        failed = (
            result.returncode != 0
            or error_marker
            or completed_commands != len(commands)
        )
        return {
            "ok": not failed,
            "message": output or f"vpncmd command batch exited with code {result.returncode}.",
            "return_code": result.returncode,
        }

    @staticmethod
    def _format_debug_command(arguments: list[str]) -> str:
        secret_flags = ("/password:", "/otp:", "/pincode:", "/secret:", "/privatekey:")
        command_name = arguments[0] if arguments else "(empty)"
        rendered = [command_name]
        for index, argument in enumerate(arguments[1:], start=1):
            if argument.casefold().startswith(secret_flags):
                key = argument.split(":", 1)[0]
                rendered.append(f"{key}:<redacted>")
            elif index >= 2 and command_name.casefold() in {
                "accountpasswordset",
                "accountsecurecertset",
                "accountopensslengineset",
            }:
                rendered.append("<redacted>")
            else:
                rendered.append(argument)
        return " ".join(rendered)

    def connect_vpngate(
        self,
        server_ip: str,
        approved_fingerprint: str | None = None,
        port: int | None = None,
    ) -> dict[str, object]:
        """Connect using anonymous auth and explicit trust-on-first-use certificate pinning."""
        try:
            server_ip = str(ipaddress.IPv4Address(server_ip))
        except ipaddress.AddressValueError:
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "invalid_server",
                "message": "The selected catalog entry does not contain a valid IPv4 address.",
            }
        if approved_fingerprint is not None:
            approved_fingerprint = approved_fingerprint.lower().replace(":", "")
            if not re.fullmatch(r"[0-9a-f]{64}", approved_fingerprint):
                return {
                    "ok": False,
                    "action": "connect_vpngate",
                    "code": "invalid_fingerprint",
                    "message": "The approved server certificate fingerprint is invalid.",
                }
        if port is not None and (type(port) is not int or not 1 <= port <= 65535):
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "invalid_port",
                "message": "The selected SoftEther TCP port is invalid.",
            }

        if (
            self.network_session is not None
            and self.network_session.status.phase in {"active", "guarded", "vpn_lost", "cleanup_pending"}
            and getattr(self.network_session, "network_configurator", None) is not None
        ):
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "disconnect_required",
                "message": "Disconnect the current or guarded VPN session before choosing another server.",
                "details": "Sentry keeps the existing IPv4 route and DNS guard until an explicit Disconnect.",
            }

        if (
            self.network_session is not None
            and self.network_session.status.phase == "recovery_failed"
        ):
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "dhcp_recovery_failed",
                "message": "Sentry could not recover the previous VPN adapter address. Resolve that state before connecting.",
                "details": self.network_session.status.detail,
            }

        self.log(f"Checking the SoftEther Client before connecting to {server_ip}.")
        nic_list = self._run_vpncmd(["NicList"], privileged=False)
        if not nic_list["ok"]:
            detail = str(nic_list.get("message", ""))
            self.log(f"SoftEther Client is not ready: {detail}", "WARN")
            service_unavailable = "connection to the server failed" in detail.casefold()
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "service_not_running" if service_unavailable else "management_failed",
                "message": (
                    "The SoftEther VPN Client service is not running. Start it, then connect again."
                    if service_unavailable
                    else "Sentry could not check the SoftEther VPN Client service."
                ),
                "details": detail,
            }

        create_nic = not vpncmd_has_table_value(
            str(nic_list["message"]), "Virtual Network Adapter Name", VPNGATE_NIC
        )
        if create_nic:
            self.log(f"Will create the {VPNGATE_NIC} virtual network adapter during connection setup.")

        candidate: tuple[int, str, str] | None = None
        candidate_ports = (port,) if port is not None else VPNGATE_PORTS
        for candidate_port in candidate_ports:
            probe_started = time.monotonic()
            try:
                certificate_pem = self._read_server_certificate(server_ip, candidate_port)
                certificate_der = ssl.PEM_cert_to_DER_cert(certificate_pem)
                fingerprint = hashlib.sha256(certificate_der).hexdigest()
            except (OSError, ssl.SSLError, ValueError) as error:
                elapsed_ms = round((time.monotonic() - probe_started) * 1000)
                self.log(
                    f"VPN Gate probe {server_ip}:{candidate_port} failed after {elapsed_ms} ms: {error}",
                    "DEBUG",
                )
                self.log(f"Could not inspect {server_ip}:{candidate_port}: {error}", "WARN")
                continue

            elapsed_ms = round((time.monotonic() - probe_started) * 1000)
            self.log(
                f"VPN Gate TLS probe {server_ip}:{candidate_port} succeeded in {elapsed_ms} ms; "
                f"certificate SHA-256 {fingerprint}.",
                "DEBUG",
            )

            if approved_fingerprint != fingerprint:
                code = (
                    "server_certificate_changed"
                    if approved_fingerprint is not None
                    else "server_certificate_confirmation_required"
                )
                self.log(
                    f"Certificate trust confirmation is required for {server_ip}:{candidate_port} "
                    f"(SHA-256 {fingerprint}).",
                    "WARN",
                )
                return {
                    "ok": False,
                    "action": "connect_vpngate",
                    "code": code,
                    "server_ip": server_ip,
                    "port": candidate_port,
                    "certificate_sha256": fingerprint,
                    "previous_certificate_sha256": approved_fingerprint or "",
                    "message": "Review and explicitly trust this VPN Gate server certificate before connecting.",
                }
            candidate = (candidate_port, fingerprint, certificate_pem)
            break

        if candidate is None:
            if port is not None:
                failure_message = (
                    f"The listed SoftEther TCP port {port} did not provide a readable server certificate."
                )
                self.log(f"{failure_message} Server: {server_ip}.", "ERROR")
            else:
                failure_message = (
                    "No SoftEther listener with a readable certificate responded on ports 443, 5555, or 992."
                )
                self.log(f"{failure_message} Server: {server_ip}.", "ERROR")
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "server_unreachable",
                "message": failure_message,
            }

        selected_port, fingerprint, certificate_pem = candidate

        account_list = self._run_vpncmd(["AccountList"], privileged=False)
        if not account_list["ok"]:
            detail = str(account_list.get("message", ""))
            self.log(f"Could not inspect SoftEther connection profiles: {detail}", "ERROR")
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "management_failed",
                "message": "Could not read the SoftEther connection profiles.",
                "details": detail,
            }
        profile_exists = vpncmd_has_table_value(
            str(account_list["message"]), "VPN Connection Setting Name", VPNGATE_PROFILE
        )

        if self.network_session is not None and self.network_session.status.phase == "active":
            cleanup_status = self.stop_network_session()
            if cleanup_status is not None and cleanup_status.phase != "idle":
                return {
                    "ok": False,
                    "action": "connect_vpngate",
                    "code": "dhcp_cleanup_failed",
                    "message": "Sentry could not release the previous VPN adapter address before reconnecting.",
                    "details": cleanup_status.detail,
                }

        self.log(
            f"Configuring VPN Gate connection to {server_ip}:{selected_port} "
            "with anonymous authentication and a pinned certificate."
        )
        commands: list[list[str]] = [["NicCreate", VPNGATE_NIC]] if create_nic else []
        if profile_exists:
            # Disconnect only if the app-owned profile is active; SoftEther reports an
            # error (not a harmless no-op) when AccountDisconnect is used while idle.
            profile_status = self._run_vpncmd(
                ["AccountStatusGet", VPNGATE_PROFILE], privileged=False, timeout=5.0
            )
            profile_status_text = str(profile_status.get("message", ""))
            if profile_status["ok"] and connection_text_state(profile_status_text) in {
                "connected",
                "connecting",
            }:
                commands.append(["AccountDisconnect", VPNGATE_PROFILE])
            commands.extend([
                ["AccountSet", VPNGATE_PROFILE, f"/SERVER:{server_ip}:{selected_port}", "/HUB:VPNGATE"],
                ["AccountNicSet", VPNGATE_PROFILE, f"/NICNAME:{VPNGATE_NIC}"],
                ["AccountUsernameSet", VPNGATE_PROFILE, "/USERNAME:vpn"],
                ["AccountAnonymousSet", VPNGATE_PROFILE],
            ])
        else:
            commands.extend([[
                "AccountCreate",
                VPNGATE_PROFILE,
                f"/SERVER:{server_ip}:{selected_port}",
                "/HUB:VPNGATE",
                "/USERNAME:vpn",
                f"/NICNAME:{VPNGATE_NIC}",
            ], ["AccountAnonymousSet", VPNGATE_PROFILE]])
        # AccountCreate defaults to infinite retries and older profiles may
        # carry a startup flag. Keep this app-owned profile under explicit GUI
        # control so a failed attempt does not reconnect after the UI gives up.
        commands.extend(
            [
                ["AccountRetrySet", VPNGATE_PROFILE, "/NUM:0", "/INTERVAL:15"],
                ["AccountStartupRemove", VPNGATE_PROFILE],
            ]
        )

        cert_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".pem", prefix="softether-gate-cert-", delete=False
            ) as cert_file:
                cert_file.write(certificate_pem)
                cert_path = Path(cert_file.name)
            commands.append(["AccountServerCertSet", VPNGATE_PROFILE, f"/LOADCERT:{cert_path}"])
            commands.extend(
                [
                    ["AccountEncryptEnable", VPNGATE_PROFILE],
                    ["AccountServerCertEnable", VPNGATE_PROFILE],
                    ["AccountConnect", VPNGATE_PROFILE],
                ]
            )
            connected = self._run_vpncmd_batch(commands)
        finally:
            if cert_path is not None:
                cert_path.unlink(missing_ok=True)
        if not connected["ok"]:
            detail = str(connected.get("message", ""))
            self.log(f"VPN Gate profile setup failed on {server_ip}:{selected_port}: {detail}", "ERROR")
            return {
                "ok": False,
                "action": "connect_vpngate",
                "code": "profile_failed",
                "message": "Could not configure or start the anonymous VPN Gate connection.",
                "details": detail,
            }

        deadline = time.monotonic() + 45.0
        last_status_text = "No AccountStatusGet response was received."
        while time.monotonic() < deadline:
            status = self._run_vpncmd(
                ["AccountStatusGet", VPNGATE_PROFILE], privileged=False, timeout=4.0
            )
            status_text = str(status.get("message", ""))
            if status_text:
                last_status_text = status_text
            if not status["ok"] and certificate_was_rejected(status_text):
                self._run_vpncmd(["AccountDisconnect", VPNGATE_PROFILE], privileged=False)
                self.log(f"VPN Gate certificate verification failed: {status_text}", "ERROR")
                return {
                    "ok": False,
                    "action": "connect_vpngate",
                    "code": "server_certificate_untrusted",
                    "message": "SoftEther could not verify the pinned VPN Gate server certificate.",
                    "details": status_text,
                }
            if status["ok"] and connection_is_established(status_text):
                self.log(f"VPN Gate connection established to {server_ip}:{selected_port}.")
                network_status = self.start_network_session(server_ip)
                response: dict[str, object] = {
                    "ok": True,
                    "action": "connect_vpngate",
                    "server_ip": server_ip,
                    "port": selected_port,
                    "certificate_sha256": fingerprint,
                    "message": f"VPN Gate session established to {server_ip}:{selected_port}; certificate pinned.",
                    "details": status_text,
                }
                if network_status is not None:
                    response.update(
                        {
                            "dhcp_status": network_status.phase,
                            "dhcp_interface": network_status.interface,
                            "dhcp_address": network_status.address,
                            "dhcp_lifetime_seconds": network_status.lifetime_seconds,
                            "dhcp_detail": network_status.detail,
                            "route_status": network_status.route_status,
                            "dns_status": network_status.dns_status,
                        }
                    )
                    if network_status.phase == "active":
                        self.log(
                            f"Sentry applied DHCP address {network_status.address} on "
                            f"{network_status.interface}; IPv4 routes and VPN DNS are active. IPv6 is not routed."
                        )
                    else:
                        self.log(
                            f"VPN session is connected but DHCP address setup is "
                            f"{network_status.phase}: {network_status.detail}",
                            "ERROR",
                        )
                        if network_status.phase in {"failed", "cleanup_pending", "guarded"}:
                            self._run_vpncmd(["AccountDisconnect", VPNGATE_PROFILE], privileged=False)
                            return {
                                "ok": False,
                                "action": "connect_vpngate",
                                "code": "network_setup_failed",
                                "message": "The VPN session connected, but system network setup did not complete.",
                                "details": network_status.detail,
                                "dhcp_status": network_status.phase,
                                "dhcp_detail": network_status.detail,
                                "dhcp_interface": network_status.interface,
                                "dhcp_address": network_status.address,
                                "route_status": network_status.route_status,
                                "dns_status": network_status.dns_status,
                            }
                return response
            time.sleep(1)

        self._run_vpncmd(["AccountDisconnect", VPNGATE_PROFILE], privileged=False)
        self.log(
            f"SoftEther did not establish a session on {server_ip}:{selected_port} within 45 seconds. "
            f"Last AccountStatusGet response: {last_status_text}",
            "ERROR",
        )
        return {
            "ok": False,
            "action": "connect_vpngate",
            "code": "server_unreachable",
            "message": "The VPN Gate server did not establish a session within 45 seconds.",
            "details": last_status_text,
        }

    def disconnect_vpngate(self) -> dict[str, object]:
        network_status = self.stop_network_session()
        result = self._run_vpncmd(["AccountDisconnect", VPNGATE_PROFILE], privileged=False)
        detail = str(result.get("message", ""))
        already_disconnected = (
            "error code: 37" in detail.casefold()
            and "not connected" in detail.casefold()
        )
        if result["ok"] or already_disconnected:
            if already_disconnected:
                self.log("The GUI-managed VPN Gate account was already disconnected.")
            else:
                self.log("Disconnected the GUI-managed VPN Gate account.")
            response: dict[str, object] = {
                "ok": True,
                "action": "disconnect_vpngate",
                "message": (
                    "VPN Gate account was already disconnected."
                    if already_disconnected
                    else "VPN Gate account disconnected."
                ),
            }
            if network_status is not None:
                response["dhcp_status"] = network_status.phase
                response["dhcp_detail"] = network_status.detail
                response["route_status"] = network_status.route_status
                response["dns_status"] = network_status.dns_status
                if network_status.phase not in {"idle", "failed"}:
                    response["message"] = (
                        "VPN Gate account disconnected, but Sentry network cleanup needs attention."
                    )
                    response["details"] = network_status.detail
                    response["code"] = "network_cleanup_pending"
                    response["ok"] = False
            return response
        self.log(f"Could not disconnect the GUI-managed VPN Gate account: {detail}", "ERROR")
        return {
            "ok": False,
            "action": "disconnect_vpngate",
            "code": "disconnect_failed",
            "message": "Could not disconnect the GUI-managed VPN Gate account.",
            "details": detail,
        }

class SentryRequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        server = cast(SentryServer, self.server)
        state = server.state
        peer_credentials = self._peer_credentials()
        if peer_credentials is None or not server.authorize_peer(peer_credentials[1]):
            self._send_error("unauthorized", "This user is not authorized to control SoftEther Sentry.")
            return

        raw = self.rfile.readline(MAX_MESSAGE_BYTES + 1)
        if len(raw) > MAX_MESSAGE_BYTES or not raw.endswith(b"\n"):
            self._send_error("invalid_request", "Request must be one newline-terminated JSON object under 4 KiB.")
            return

        try:
            request = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_error("invalid_request", "Request is not valid UTF-8 JSON.")
            return

        if not isinstance(request, dict) or request.get("version") != PROTOCOL_VERSION:
            self._send_error("unsupported_version", "Unsupported Sentry protocol version.")
            return

        message_type = request.get("type")
        if not isinstance(message_type, str):
            self._send_error("invalid_request", "Request type must be a string.")
            return
        allowed = (
            message_type in ALLOWED_MESSAGES
            or message_type in CONNECTION_MESSAGES
            or message_type in LAB_MESSAGES
            or message_type in FIREWALL_MESSAGES
        )
        if message_type == "connect_vpngate":
            required_fields = {"version", "type", "server_ip"}
            optional_fields = {"approved_fingerprint", "port"}
        elif message_type in {"hello", "heartbeat"}:
            required_fields = {"version", "type", "gui_instance_id"}
            optional_fields = set()
        else:
            required_fields = {"version", "type"}
            optional_fields = set()
        if (
            not allowed
            or not required_fields.issubset(request)
            or not set(request).issubset(required_fields | optional_fields)
            or ("port" in request and (type(request["port"]) is not int))
            or (
                "approved_fingerprint" in request
                and not isinstance(request["approved_fingerprint"], str)
            )
            or (
                "gui_instance_id" in request
                and (
                    not isinstance(request["gui_instance_id"], str)
                    or re.fullmatch(r"[0-9a-f]{32}", request["gui_instance_id"]) is None
                )
            )
        ):
            self._send_error("invalid_request", "Unsupported message or unexpected fields.")
            return

        if message_type in {"start_client", "stop_client", *CONNECTION_MESSAGES, *LAB_MESSAGES, *FIREWALL_MESSAGES}:
            status = state.receive("get_status")
            if not state._action_lock.acquire(blocking=False):
                status["action_result"] = {
                    "ok": False,
                    "action": message_type,
                    "code": "action_in_progress",
                    "message": "Another SoftEther action is already running. Wait for it to finish, then retry.",
                }
            else:
                try:
                    if message_type in {"start_client", "stop_client"}:
                        action_result = state.control_softether_client(message_type)
                    elif message_type == "connect_vpngate":
                        action_result = state.connect_vpngate(
                            str(request["server_ip"]),
                            approved_fingerprint=request.get("approved_fingerprint"),
                            port=request.get("port"),
                        )
                    elif message_type in CONNECTION_MESSAGES:
                        action_result = state.disconnect_vpngate()
                    elif message_type == "connect_lab":
                        action_result = state.connect_lab()
                    elif message_type == "disconnect_lab":
                        action_result = state.disconnect_lab()
                    elif message_type == "reset_managed_state":
                        action_result = state.reset_managed_state()
                    else:
                        action_result = state.control_firewall(message_type)
                    status["action_result"] = action_result
                    status.update(state._firewall_status_fields())
                finally:
                    state._action_lock.release()
        else:
            if message_type in {"hello", "heartbeat"}:
                status = state.receive(
                    message_type,
                    gui_instance_id=str(request["gui_instance_id"]),
                    peer_pid=peer_credentials[0],
                    peer_uid=peer_credentials[1],
                )
            else:
                status = state.receive(message_type)
        if message_type in {
            "start_client", "stop_client", *CONNECTION_MESSAGES, *LAB_MESSAGES, *FIREWALL_MESSAGES
        }:
            with state._events_lock:
                status["sentry_events"] = list(state._events)[-24:]
            with state._softether_status_lock:
                state._softether_status_checked_at = 0.0
        self._send_status(status)
        action_result = status.get("action_result")
        if (
            message_type == "reset_managed_state"
            and isinstance(action_result, dict)
            and action_result.get("ok") is True
        ):
            server.request_shutdown_after_response()

    def _send_status(self, status: dict[str, object]) -> None:
        """Keep one JSON-line status response within the client protocol bound."""

        def encode() -> bytes:
            return json.dumps(status, separators=(",", ":")).encode("utf-8") + b"\n"

        encoded = encode()
        if len(encoded) > MAX_RESPONSE_BYTES:
            events = status.get("sentry_events", [])
            event_list = events if isinstance(events, list) else []
            for limit in (12, 6, 0):
                status["sentry_events"] = event_list[-limit:] if limit else []
                encoded = encode()
                if len(encoded) <= MAX_RESPONSE_BYTES:
                    break

        if len(encoded) > MAX_RESPONSE_BYTES:
            for field in (
                "vpn_detail",
                "lab_vpn_detail",
                "dhcp_detail",
                "firewall_detail",
            ):
                value = status.get(field)
                if isinstance(value, str) and len(value) > 2000:
                    status[field] = value[:2000] + "…"
            action_result = status.get("action_result")
            if isinstance(action_result, dict):
                for field, limit in (("message", 1000), ("details", 3000)):
                    value = action_result.get(field)
                    if isinstance(value, str) and len(value) > limit:
                        action_result[field] = value[:limit] + "…"
            encoded = encode()

        if len(encoded) > MAX_RESPONSE_BYTES:
            action_result = status.get("action_result")
            fallback: dict[str, object] = {
                "version": PROTOCOL_VERSION,
                "type": "status",
                "sentry": "online",
                "gui": status.get("gui", "unknown"),
                "action_in_progress": status.get("action_in_progress", False),
                "sentry_events": [],
            }
            if isinstance(action_result, dict):
                fallback["action_result"] = {
                    "ok": action_result.get("ok") is True,
                    "action": str(action_result.get("action", "unknown")),
                    "code": str(action_result.get("code", "response_trimmed")),
                    "message": str(action_result.get("message", "Sentry action completed."))[:600],
                }
            encoded = json.dumps(fallback, separators=(",", ":")).encode("utf-8") + b"\n"
        self.wfile.write(encoded)

    def _peer_credentials(self) -> tuple[int, int, int] | None:
        if not hasattr(socket, "SO_PEERCRED"):
            return None
        try:
            credentials = self.request.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            if len(credentials) != struct.calcsize("3i"):
                return None
            return struct.unpack("3i", credentials)
        except (OSError, TypeError, struct.error):
            return None

    def _same_user(self) -> bool:
        credentials = self._peer_credentials()
        return credentials is not None and credentials[1] == os.getuid()

    def _send_error(self, code: str, message: str) -> None:
        response = {
            "version": PROTOCOL_VERSION,
            "type": "error",
            "code": code,
            "message": message,
        }
        self.wfile.write(json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n")


class SentryServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        path: Path,
        network_session: DhcpNetworkSession | None = None,
        peer_authorizer: Callable[[int], bool] | None = None,
        firewall_manager: FirewallTableManager | None = None,
        shutdown_on_reset: bool = False,
    ) -> None:
        self.state = MonitorState(network_session, firewall_manager)
        self.peer_authorizer = peer_authorizer or (lambda peer_uid: peer_uid == os.getuid())
        self.shutdown_on_reset = shutdown_on_reset
        self._network_poll_stop = threading.Event()
        self._network_poll_thread: threading.Thread | None = None
        super().__init__(str(path), SentryRequestHandler)

    def request_shutdown_after_response(self) -> None:
        if self.shutdown_on_reset:
            threading.Thread(target=self.shutdown, name="sentry-orderly-stop", daemon=True).start()

    def authorize_peer(self, peer_uid: int) -> bool:
        try:
            return bool(self.peer_authorizer(peer_uid))
        except (OSError, KeyError, ValueError):
            return False

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        if self.state.network_session is not None:
            self._network_poll_thread = threading.Thread(
                target=self._poll_network_session,
                name="sentry-dhcp-lifecycle",
                daemon=True,
            )
            self._network_poll_thread.start()
        try:
            super().serve_forever(poll_interval)
        finally:
            self._network_poll_stop.set()
            if self._network_poll_thread is not None:
                self._network_poll_thread.join(timeout=2.0)

    def _poll_network_session(self) -> None:
        session = self.state.network_session
        if session is None:
            return
        while not self._network_poll_stop.is_set():
            self.state.poll_network_session()
            self.state.reconcile_network_with_softether()
            delay = session.seconds_until_action()
            wait_seconds = 2.0 if delay is None else max(0.1, min(delay, 2.0))
            self._network_poll_stop.wait(wait_seconds)


def _existing_server_responds(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(0.5)
            connection.connect(str(path))
            connection.sendall(
                json.dumps({"version": PROTOCOL_VERSION, "type": "get_status"}).encode("utf-8")
                + b"\n"
            )
            return connection.recv(MAX_RESPONSE_BYTES).endswith(b"\n")
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="SoftEther VPN Sentry local development preview")
    parser.add_argument("--socket", type=Path, default=default_socket_path())
    parser.add_argument("--log-file", type=Path)
    args = parser.parse_args()
    if args.log_file is not None:
        redirect_process_output(create_rotating_logger(args.log_file))
    path: Path = args.socket
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)

    if _existing_server_responds(path):
        return 0
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        parser.error(f"cannot remove stale socket {path}: {error}")

    server: SentryServer | None = None
    try:
        server = SentryServer(path)
        os.chmod(path, 0o600)
        server.serve_forever(poll_interval=0.5)
    except (OSError, RuntimeError) as error:
        parser.error(f"cannot start Sentry monitor: {error}")
    except KeyboardInterrupt:
        pass
    finally:
        if server is not None:
            server.server_close()
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
