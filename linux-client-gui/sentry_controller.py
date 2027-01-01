"""Own the GUI-side Sentry monitor and action threads."""

from __future__ import annotations

import subprocess
import sys
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from catalog import Server
from sentry.client import SentryActionThread, SentryHeartbeatThread, exchange
from sentry.lifecycle import cleanup_obsolete_monitors
from sentry.protocol import SYSTEM_SOCKET_PATH, socket_path, system_service_installed
from state import ConnectionStateMachine


class VpnGateOutcome(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    BUSY = "busy"
    CERTIFICATE_REVIEW = "certificate_review"
    SERVICE_NOT_RUNNING = "service_not_running"
    SERVER_UNREACHABLE = "server_unreachable"
    CERTIFICATE_UNTRUSTED = "certificate_untrusted"
    FAILED = "failed"


@dataclass(frozen=True)
class VpnGateActionResult:
    """Controller interpretation of a Sentry VPN Gate action response."""

    outcome: VpnGateOutcome
    action: str
    server: Server | None
    message: str
    details: str
    endpoint: str
    certificate_fingerprint: str
    raw: dict[str, object]


class SentryController(QObject):
    """Start Sentry, forward heartbeat status, and serialize GUI actions."""

    MONITOR_START_TIMEOUT_SECONDS = 3.0

    status_received = Signal(object)
    unavailable = Signal(str)
    service_action_result = Signal(object)
    vpngate_action_result = Signal(object)
    lab_action_result = Signal(object)
    firewall_action_result = Signal(object)
    queued_connect_ready = Signal(object)
    action_failed = Signal(str)
    lifecycle_event = Signal(str, str)

    def __init__(
        self,
        data_dir: Path,
        connection_state: ConnectionStateMachine | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.data_dir = data_dir
        self.connection_state = connection_state or ConnectionStateMachine()
        self.gui_instance_id = uuid.uuid4().hex
        self.system_managed = system_service_installed()
        self.socket_file = SYSTEM_SOCKET_PATH if self.system_managed else socket_path()
        self._process: subprocess.Popen[bytes] | None = None
        self._heartbeat_thread: SentryHeartbeatThread | None = None
        self._action_thread: SentryActionThread | None = None
        self._retired_action_threads: list[SentryActionThread] = []
        self._requested_action: str | None = None

    @property
    def busy(self) -> bool:
        return self._requested_action is not None

    def start(self) -> None:
        """Connect to managed Sentry or launch the preview monitor, then heartbeat."""
        monitor_ready = False
        if self.system_managed:
            try:
                exchange(self.socket_file, "get_status")
                monitor_ready = True
            except (OSError, ValueError) as error:
                self.unavailable.emit(f"Managed Sentry service is unavailable: {error}")
        else:
            monitor = Path(__file__).resolve().parent / "sentry" / "monitor.py"
            try:
                for level, message in cleanup_obsolete_monitors(self.socket_file, monitor):
                    self.lifecycle_event.emit(level, message)
            except OSError as error:
                self.lifecycle_event.emit("WARN", f"Could not check for stale Sentry monitors: {error}")
            try:
                exchange(self.socket_file, "get_status")
                monitor_ready = True
            except (OSError, ValueError):
                try:
                    log_path = self.data_dir / "sentry-process.log"
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    with log_path.open("a", encoding="utf-8") as monitor_output:
                        self._process = subprocess.Popen(
                            [
                                sys.executable,
                                str(monitor),
                                "--socket",
                                str(self.socket_file),
                                "--log-file",
                                str(log_path),
                            ],
                            stdin=subprocess.DEVNULL,
                            stdout=monitor_output,
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                            close_fds=True,
                        )
                except OSError as error:
                    self.unavailable.emit(f"Could not start monitor: {error}")
                else:
                    monitor_ready = self._wait_for_preview_monitor(log_path)
        if not monitor_ready:
            return
        if self._heartbeat_thread is not None and self._heartbeat_thread.isRunning():
            return
        self._heartbeat_thread = SentryHeartbeatThread(
            self.socket_file, self.gui_instance_id
        )
        self._heartbeat_thread.status_received.connect(self.status_received)
        self._heartbeat_thread.unavailable.connect(self.unavailable)
        self._heartbeat_thread.start()

    def _wait_for_preview_monitor(self, log_path: Path) -> bool:
        """Wait briefly for the preview process to bind its socket."""
        deadline = time.monotonic() + self.MONITOR_START_TIMEOUT_SECONDS
        last_error = "the monitor socket did not become available"
        while True:
            try:
                exchange(self.socket_file, "get_status")
                return True
            except (OSError, ValueError) as error:
                last_error = str(error)

            process = self._process
            exit_code = process.poll() if process is not None else None
            if exit_code is not None:
                self.unavailable.emit(
                    "Sentry monitor exited during startup "
                    f"(exit code {exit_code}; {last_error}). "
                    f"Check the process log at {log_path}."
                )
                return False
            if time.monotonic() >= deadline:
                self.unavailable.emit(
                    "Sentry monitor did not create its control socket within "
                    f"{self.MONITOR_START_TIMEOUT_SECONDS:g} seconds ({last_error}). "
                    f"Check the process log at {log_path}."
                )
                return False
            time.sleep(0.1)

    def request(
        self,
        action: str,
        payload: dict[str, object] | None = None,
        timeout_seconds: float = 80.0,
    ) -> bool:
        """Start a single validated action request; return false if one is active."""
        if self.busy:
            return False
        self._requested_action = action
        thread = SentryActionThread(
            self.socket_file,
            action,
            payload=payload,
            timeout_seconds=timeout_seconds,
        )
        self._action_thread = thread
        thread.succeeded.connect(self._on_action_succeeded)
        thread.failed.connect(self._on_action_failed)
        thread.finished.connect(lambda current=thread: self._on_action_thread_finished(current))
        thread.finished.connect(thread.deleteLater)
        thread.start()
        return True

    def stop_heartbeat(self) -> None:
        thread = self._heartbeat_thread
        if thread is not None and thread.isRunning():
            thread.requestInterruption()
            thread.wait(2500)
        self._heartbeat_thread = None

    def stop_preview_monitor(self) -> bool:
        """Stop only the preview monitor process started by this controller."""
        if self.system_managed:
            return True
        process = self._process
        self._process = None
        if process is None or process.poll() is not None:
            return True
        process.terminate()
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                return False
        return process.poll() is not None

    def _release_action(self) -> None:
        thread = self._action_thread
        self._action_thread = None
        self._requested_action = None
        if thread is not None and thread.isRunning():
            self._retired_action_threads.append(thread)

    def _on_action_thread_finished(self, thread: SentryActionThread) -> None:
        """Drop a worker reference only after Qt reports that it has stopped."""
        if self._action_thread is thread:
            self._action_thread = None
        with suppress(ValueError):
            self._retired_action_threads.remove(thread)

    def wait_for_action(self, timeout_ms: int = 3000) -> bool:
        """Keep worker objects alive until each action thread has stopped."""
        threads = list(self._retired_action_threads)
        if self._action_thread is not None:
            threads.append(self._action_thread)
        return all(not thread.isRunning() or thread.wait(timeout_ms) for thread in threads)

    def _on_action_succeeded(self, response: object) -> None:
        if not isinstance(response, dict):
            self._on_action_failed("Sentry returned an invalid action response.")
            return
        result = response.get("action_result")
        if not isinstance(result, dict):
            self._on_action_failed("Sentry returned no action result.")
            return
        action = str(result.get("action", self._requested_action or "start_client"))
        self._release_action()
        if action in {"connect_vpngate", "disconnect_vpngate"}:
            self.vpngate_action_result.emit(self._process_vpngate_result(result, action))
        elif action in {"connect_lab", "disconnect_lab"}:
            self.lab_action_result.emit(result)
        elif action in {
            "enable_firewall", "release_firewall", "repair_firewall", "reset_managed_state"
        }:
            self.firewall_action_result.emit(response)
        else:
            queued_server = None
            if action == "start_client":
                if result.get("ok") is True:
                    queued_server = self.connection_state.take_queued_connect()
                else:
                    self.connection_state.clear_queued_connect()
            elif action == "stop_client":
                self.connection_state.clear_queued_connect()
            self.service_action_result.emit(result)
            if queued_server is not None:
                self.queued_connect_ready.emit(queued_server)

    def _process_vpngate_result(
        self, result: dict[str, object], action: str
    ) -> VpnGateActionResult:
        server = self.connection_state.pending_server
        message = str(result.get("message", "No details returned."))
        details = str(result.get("details", ""))
        code = str(result.get("code", ""))
        if code == "action_in_progress":
            outcome = VpnGateOutcome.BUSY
            self.connection_state.finish()
        elif result.get("ok") is True and action == "connect_vpngate":
            outcome = VpnGateOutcome.CONNECTED
            self.connection_state.complete_connect(server)
        elif result.get("ok") is True and action == "disconnect_vpngate":
            outcome = VpnGateOutcome.DISCONNECTED
            self.connection_state.complete_disconnect()
        else:
            outcome = {
                "server_certificate_confirmation_required": VpnGateOutcome.CERTIFICATE_REVIEW,
                "server_certificate_changed": VpnGateOutcome.CERTIFICATE_REVIEW,
                "service_not_running": VpnGateOutcome.SERVICE_NOT_RUNNING,
                "server_unreachable": VpnGateOutcome.SERVER_UNREACHABLE,
                "server_certificate_untrusted": VpnGateOutcome.CERTIFICATE_UNTRUSTED,
            }.get(code, VpnGateOutcome.FAILED)
            self.connection_state.finish()

        server_ip = str(result.get("server_ip", getattr(server, "ip", "")))
        port = str(result.get("port", ""))
        return VpnGateActionResult(
            outcome=outcome,
            action=action,
            server=server,
            message=message,
            details=details,
            endpoint=f"{server_ip}:{port}",
            certificate_fingerprint=str(result.get("certificate_sha256", "")),
            raw=result,
        )

    def _on_action_failed(self, message: str) -> None:
        action = self._requested_action
        if action == "start_client":
            self.connection_state.clear_queued_connect()
        self._release_action()
        if action in {
            "enable_firewall", "release_firewall", "repair_firewall", "reset_managed_state"
        }:
            self.firewall_action_result.emit(
                {
                    "ok": False,
                    "action": action,
                    "code": "transport_error",
                    "message": f"Could not complete the Sentry firewall request: {message}",
                    "firewall_status": "unknown",
                    "firewall_detail": "Firewall status is unknown because Sentry did not return an action result.",
                    "firewall_enable_available": False,
                    "firewall_release_available": False,
                }
            )
        elif action in {"connect_lab", "disconnect_lab"}:
            self.lab_action_result.emit(
                {
                    "ok": False,
                    "action": action,
                    "code": "transport_error",
                    "message": f"Could not complete the VM lab connection request: {message}",
                }
            )
        else:
            self.action_failed.emit(message)
