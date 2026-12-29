"""Explicit client and VPN connection state for the GUI."""

from __future__ import annotations

from enum import Enum, StrEnum, auto

from catalog import Server


class ConnectionPhase(Enum):
    UNKNOWN = auto()
    SERVICE_STOPPED = auto()
    IDLE = auto()
    STARTING_SERVICE = auto()
    STOPPING_SERVICE = auto()
    CONNECTING = auto()
    CONNECTED_UNVERIFIED = auto()
    DISCONNECTING = auto()


class ConnectionAction(StrEnum):
    START_CLIENT = "start_client"
    STOP_CLIENT = "stop_client"
    CONNECT_VPNGATE = "connect_vpngate"
    DISCONNECT_VPNGATE = "disconnect_vpngate"


class ConnectionStateMachine:
    """Track one app-managed SoftEther service and VPN Gate operation."""

    _OPERATION_PHASES = {
        ConnectionAction.START_CLIENT: ConnectionPhase.STARTING_SERVICE,
        ConnectionAction.STOP_CLIENT: ConnectionPhase.STOPPING_SERVICE,
        ConnectionAction.CONNECT_VPNGATE: ConnectionPhase.CONNECTING,
        ConnectionAction.DISCONNECT_VPNGATE: ConnectionPhase.DISCONNECTING,
    }
    _ALLOWED_OPERATION_PHASES = {
        ConnectionAction.START_CLIENT: set(ConnectionPhase) - {
            ConnectionPhase.STARTING_SERVICE,
            ConnectionPhase.STOPPING_SERVICE,
            ConnectionPhase.CONNECTING,
            ConnectionPhase.DISCONNECTING,
        },
        ConnectionAction.STOP_CLIENT: set(ConnectionPhase) - {
            ConnectionPhase.STARTING_SERVICE,
            ConnectionPhase.STOPPING_SERVICE,
            ConnectionPhase.CONNECTING,
            ConnectionPhase.DISCONNECTING,
        },
        ConnectionAction.CONNECT_VPNGATE: set(ConnectionPhase) - {
            ConnectionPhase.STARTING_SERVICE,
            ConnectionPhase.STOPPING_SERVICE,
            ConnectionPhase.CONNECTING,
            ConnectionPhase.DISCONNECTING,
        },
        ConnectionAction.DISCONNECT_VPNGATE: {
            ConnectionPhase.UNKNOWN,
            ConnectionPhase.SERVICE_STOPPED,
            ConnectionPhase.IDLE,
            ConnectionPhase.CONNECTING,
            ConnectionPhase.CONNECTED_UNVERIFIED,
        },
    }

    def __init__(self) -> None:
        self.phase = ConnectionPhase.UNKNOWN
        self.pending_action: ConnectionAction | None = None
        self.pending_server: Server | None = None
        self.active_server_ip: str | None = None
        self.queued_server: Server | None = None
        self.client_status = "unknown"
        self.vpn_status = "unknown"
        self.network_guarded = False

    @property
    def connected(self) -> bool:
        return self.vpn_status == "connected"

    @property
    def connection_action_pending(self) -> bool:
        return self.pending_action in {
            ConnectionAction.CONNECT_VPNGATE,
            ConnectionAction.DISCONNECT_VPNGATE,
        }

    @property
    def disconnect_available(self) -> bool:
        """Whether Sentry has a live session or guarded network state to clean up."""
        return self.connected or self.network_guarded

    def begin(self, action: ConnectionAction | str, server: Server | None = None) -> None:
        try:
            operation = ConnectionAction(action)
        except ValueError as exc:
            raise ValueError(f"Unsupported connection operation: {action}") from exc
        if self.pending_action is not None:
            raise RuntimeError(f"Connection operation already in progress: {self.pending_action}")
        if self.phase not in self._ALLOWED_OPERATION_PHASES[operation]:
            raise RuntimeError(
                f"Cannot begin {operation.value} while in phase {self.phase.name}."
            )
        if operation is ConnectionAction.DISCONNECT_VPNGATE and not self.disconnect_available:
            raise RuntimeError(
                "Cannot begin disconnect_vpngate when no VPN session or guarded network state exists."
            )
        self.pending_action = operation
        self.pending_server = server if operation is ConnectionAction.CONNECT_VPNGATE else None
        phase = self._OPERATION_PHASES[operation]
        self.phase = phase

    def observe(
        self,
        client_status: str,
        vpn_status: str,
        vpn_server_ip: str | None = None,
        network_guarded: bool = False,
    ) -> tuple[bool, bool]:
        """Apply a heartbeat and return service/VPN status-change flags."""
        client_changed = client_status in {"running", "stopped"} and client_status != self.client_status
        vpn_changed = vpn_status in {"connected", "connecting", "disconnected"} and vpn_status != self.vpn_status
        self.client_status = client_status
        self.vpn_status = vpn_status
        self.network_guarded = network_guarded
        self.active_server_ip = vpn_server_ip if vpn_status == "connected" else None
        if self.pending_action is None:
            self._reconcile()
        return client_changed, vpn_changed

    def finish(self) -> None:
        self.pending_action = None
        self.pending_server = None
        self._reconcile()

    def complete_connect(self, server: Server | None = None) -> None:
        self.vpn_status = "connected"
        self.network_guarded = False
        if server is not None and server.ip:
            self.active_server_ip = server.ip
        self.finish()

    def complete_disconnect(self) -> None:
        self.vpn_status = "disconnected"
        self.network_guarded = False
        self.active_server_ip = None
        self.finish()

    def complete_service_start(self) -> None:
        self.client_status = "running"
        if self.vpn_status not in {"connected", "connecting"}:
            self.vpn_status = "disconnected"
        self.finish()

    def complete_service_stop(self) -> None:
        self.client_status = "stopped"
        self.vpn_status = "disconnected"
        self.network_guarded = False
        self.active_server_ip = None
        self.finish()

    def queue_connect(self, server: Server) -> None:
        self.queued_server = server

    def take_queued_connect(self) -> Server | None:
        server = self.queued_server
        self.queued_server = None
        return server

    def clear_queued_connect(self) -> None:
        self.queued_server = None

    def _reconcile(self) -> None:
        if self.connected:
            self.phase = ConnectionPhase.CONNECTED_UNVERIFIED
        elif self.client_status == "stopped":
            self.phase = ConnectionPhase.SERVICE_STOPPED
        elif self.vpn_status == "connecting":
            self.phase = ConnectionPhase.CONNECTING
        elif self.client_status == "running" or self.vpn_status == "disconnected":
            self.phase = ConnectionPhase.IDLE
        else:
            self.phase = ConnectionPhase.UNKNOWN
