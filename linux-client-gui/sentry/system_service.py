"""Root-owned systemd entry point for the managed SoftEther Sentry service."""

from __future__ import annotations

import grp
import json
import os
import pwd
import signal
import socket
import stat
import sys
from pathlib import Path
from collections.abc import Mapping

from .dhcp_address import AddressJournal, DhcpAddressManager
from .firewall_manager import FirewallJournal, FirewallManagerError, FirewallTableManager
from .dns_manager import DnsJournal, SystemdResolvedManager
from .network_session import DhcpNetworkSession
from .network_configurator import SystemNetworkConfigurator
from .route_manager import IPv4RouteManager, RouteJournal
from .monitor import MAX_RESPONSE_BYTES, PROTOCOL_VERSION, SentryServer

SOCKET_DIRECTORY = Path("/run/softether-sentry")
SOCKET_PATH = SOCKET_DIRECTORY / "control.sock"
STATE_DIRECTORY = Path("/var/lib/softether-sentry")
JOURNAL_PATH = STATE_DIRECTORY / "dhcp-address.json"
ROUTE_JOURNAL_PATH = STATE_DIRECTORY / "ipv4-routes.json"
DNS_JOURNAL_PATH = STATE_DIRECTORY / "dns-link.json"
FIREWALL_JOURNAL_PATH = STATE_DIRECTORY / "firewall-table.json"
CONTROL_GROUP = "softether-sentry"
DISABLE_ROUTE_DNS_ENV = "SOFTETHER_SENTRY_DISABLE_ROUTE_DNS"


def _make_network_configurator(
    environ: Mapping[str, str] | None = None,
) -> SystemNetworkConfigurator | None:
    """Build the route/DNS owner, with an explicit test-only disable switch.

    DHCP address ownership remains active when this switch is set. The default
    keeps existing managed-service behavior unchanged.
    """
    environment = os.environ if environ is None else environ
    value = environment.get(DISABLE_ROUTE_DNS_ENV, "0").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        print(
            f"Managed Sentry route and DNS configuration disabled by {DISABLE_ROUTE_DNS_ENV}; "
            "DHCP address handling remains enabled."
        )
        return None
    if value not in {"", "0", "false", "no", "off"}:
        raise ValueError(f"{DISABLE_ROUTE_DNS_ENV} must be a boolean value.")
    return SystemNetworkConfigurator(
        IPv4RouteManager(RouteJournal(ROUTE_JOURNAL_PATH)),
        SystemdResolvedManager(DnsJournal(DNS_JOURNAL_PATH)),
    )


def user_in_control_group(peer_uid: int, group_name: str = CONTROL_GROUP) -> bool:
    """Authorize root or a local account in the configured Sentry group."""
    if peer_uid == 0:
        return True
    group = grp.getgrnam(group_name)
    user = pwd.getpwuid(peer_uid)
    return group.gr_gid in os.getgrouplist(user.pw_name, user.pw_gid)


def _socket_is_responsive(path: Path) -> bool:
    request = json.dumps({"version": PROTOCOL_VERSION, "type": "get_status"}).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(0.5)
            connection.connect(str(path))
            connection.sendall(request)
            response = bytearray()
            while len(response) <= MAX_RESPONSE_BYTES:
                chunk = connection.recv(min(4096, MAX_RESPONSE_BYTES + 1 - len(response)))
                if not chunk:
                    break
                response.extend(chunk)
                if b"\n" in chunk:
                    break
        if len(response) > MAX_RESPONSE_BYTES or not response.endswith(b"\n"):
            return False
        result = json.loads(response.decode("utf-8"))
        return isinstance(result, dict) and result.get("version") == PROTOCOL_VERSION
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False


def _prepare_runtime() -> int:
    group = grp.getgrnam(CONTROL_GROUP)
    SOCKET_DIRECTORY.mkdir(mode=0o750, parents=True, exist_ok=True)
    info = SOCKET_DIRECTORY.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise PermissionError(f"Unsafe Sentry runtime directory: {SOCKET_DIRECTORY}")
    if info.st_gid != group.gr_gid:
        raise PermissionError(
            f"Sentry runtime directory has the wrong control group: {SOCKET_DIRECTORY}"
        )
    os.chmod(SOCKET_DIRECTORY, 0o750)

    STATE_DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = STATE_DIRECTORY.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0:
        raise PermissionError(f"Unsafe Sentry state directory: {STATE_DIRECTORY}")
    os.chmod(STATE_DIRECTORY, 0o700)
    return group.gr_gid


def _require_recovered_network_session(server: SentryServer) -> None:
    """Keep the managed API closed if a previous owned address remains."""
    network_session = server.state.network_session
    if network_session is None:
        raise RuntimeError("Managed Sentry did not create its DHCP session owner.")
    status = network_session.status
    if status.phase not in {"idle", "guarded"}:
        detail = status.detail or status.phase
        raise RuntimeError(f"DHCP startup recovery did not complete: {detail}")


def _recover_firewall_table(firewall_manager: FirewallTableManager) -> None:
    """Verify and promote an interrupted owned firewall apply on service start.

    Recovery never loads or removes firewall rules. A matching Sentry-owned
    table may promote an ``applying`` journal to ``active``. Missing or changed
    state is left intact for status reporting and explicit Release.
    """
    try:
        record = firewall_manager.journal.load()
        if record is None:
            return
        firewall_manager.recover()
    except FirewallManagerError as exc:
        print(f"Firewall startup recovery needs attention: {exc}", file=sys.stderr)
        return
    print("Verified the journaled Sentry firewall table during startup.", file=sys.stderr)


def _cleanup_managed_state(server: SentryServer) -> None:
    """Collect all app-owned state before an orderly service shutdown."""
    state = server.state
    try:
        with state._action_lock:
            result = state.reset_managed_state()
    except Exception as exc:
        print(f"Could not clean up managed Sentry state during shutdown: {exc}", file=sys.stderr)
        return
    if result.get("ok") is not True:
        detail = str(result.get("details") or result.get("message") or "reset did not complete")
        print(f"Could not clean up managed Sentry state during shutdown: {detail}", file=sys.stderr)


def main() -> int:
    if os.geteuid() != 0:
        print("The managed Sentry service must run as root under systemd.", file=sys.stderr)
        return 1
    server: SentryServer | None = None
    socket_identity: tuple[int, int] | None = None
    try:
        group_gid = _prepare_runtime()
        if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
            info = SOCKET_PATH.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
                raise PermissionError(f"Refusing to replace an unexpected path: {SOCKET_PATH}")
            if _socket_is_responsive(SOCKET_PATH):
                return 0
            SOCKET_PATH.unlink()

        network_session = DhcpNetworkSession(
            DhcpAddressManager(AddressJournal(JOURNAL_PATH)),
            network_configurator=_make_network_configurator(),
        )
        firewall_manager = FirewallTableManager(FirewallJournal(FIREWALL_JOURNAL_PATH))
        _recover_firewall_table(firewall_manager)
        server = SentryServer(
            SOCKET_PATH,
            network_session=network_session,
            firewall_manager=firewall_manager,
            peer_authorizer=user_in_control_group,
            shutdown_on_reset=True,
        )
        socket_info = SOCKET_PATH.lstat()
        socket_identity = (socket_info.st_dev, socket_info.st_ino)
        _require_recovered_network_session(server)
        if socket_info.st_uid != 0 or socket_info.st_gid != group_gid:
            raise PermissionError("Sentry control socket was created with the wrong owner or group.")
        os.chmod(SOCKET_PATH, 0o660)
    except (OSError, KeyError, RuntimeError, ValueError) as exc:
        if server is not None:
            server.server_close()
            if socket_identity is not None:
                try:
                    failed_socket = SOCKET_PATH.lstat()
                except FileNotFoundError:
                    failed_socket = None
                if failed_socket is not None and (
                    failed_socket.st_dev,
                    failed_socket.st_ino,
                ) == socket_identity:
                    SOCKET_PATH.unlink(missing_ok=True)
        print(f"Could not prepare managed SoftEther Sentry: {exc}", file=sys.stderr)
        return 1

    def stop_service(_signum: int, _frame: object) -> None:
        raise SystemExit(0)

    previous_handler = signal.signal(signal.SIGTERM, stop_service)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        _cleanup_managed_state(server)
        server.server_close()
        if socket_identity is not None:
            try:
                current_socket = SOCKET_PATH.lstat()
            except FileNotFoundError:
                pass
            else:
                if (current_socket.st_dev, current_socket.st_ino) == socket_identity:
                    SOCKET_PATH.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
