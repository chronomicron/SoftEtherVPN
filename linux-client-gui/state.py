"""Explicit client and VPN connection state for the GUI."""

from __future__ import annotations

from enum import Enum, auto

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


class ConnectionStateMachine:
    """Track one app-managed SoftEther service and VPN Gate operation."""

    _OPERATION_PHASES = {
        "start_client": ConnectionPhase.STARTING_SERVICE,
        "stop_client": ConnectionPhase.STOPPING_SERVICE,
        "connect_vpngate": ConnectionPhase.CONNECTING,
        "disconnect_vpngate": ConnectionPhase.DISCONNECTING,
    }

    def __init__(self) -> None:
        self.phase = ConnectionPhase.UNKNOWN
        self.pending_action: str | None = None
        self.pending_server: Server | None = None
        self.queued_server: Server | None = None
        self.client_status = "unknown"
        self.vpn_status = "unknown"
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def connection_action_pending(self) -> bool:
        return self.pending_action in {"connect_vpngate", "disconnect_vpngate"}

    def begin(self, action: str, server: Server | None = None) -> None:
        phase = self._OPERATION_PHASES.get(action)
        if phase is None:
            raise ValueError(f"Unsupported connection operation: {action}")
        self.pending_action = action
        self.pending_server = server if action == "connect_vpngate" else None
        self.phase = phase

    def observe(self, client_status: str, vpn_status: str) -> tuple[bool, bool]:
        """Apply a heartbeat and return service/VPN status-change flags."""
        client_changed = client_status in {"running", "stopped"} and client_status != self.client_status
        vpn_changed = vpn_status in {"connected", "connecting", "disconnected"} and vpn_status != self.vpn_status
        self.client_status = client_status
        self.vpn_status = vpn_status
        if not self.connection_action_pending:
            self._connected = vpn_status == "connected"
        if self.pending_action is None:
            self._reconcile()
        return client_changed, vpn_changed

    def finish(self) -> None:
        self.pending_action = None
        self.pending_server = None
        self._reconcile()

    def complete_connect(self) -> None:
        self._connected = True
        self.vpn_status = "connected"
        self.finish()

    def complete_disconnect(self) -> None:
        self._connected = False
        self.vpn_status = "disconnected"
        self.finish()

    def complete_service_stop(self) -> None:
        self._connected = False
        self.client_status = "stopped"
        self.vpn_status = "disconnected"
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
        if self._connected:
            self.phase = ConnectionPhase.CONNECTED_UNVERIFIED
        elif self.client_status == "stopped":
            self.phase = ConnectionPhase.SERVICE_STOPPED
        elif self.vpn_status == "connecting":
            self.phase = ConnectionPhase.CONNECTING
        elif self.client_status == "running" or self.vpn_status == "disconnected":
            self.phase = ConnectionPhase.IDLE
        else:
            self.phase = ConnectionPhase.UNKNOWN
