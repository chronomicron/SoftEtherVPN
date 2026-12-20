"""Own the GUI-side Sentry monitor and action threads."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from sentry.client import SentryActionThread, SentryHeartbeatThread, exchange
from sentry.protocol import socket_path


class SentryController(QObject):
    """Start Sentry, forward heartbeat status, and serialize GUI actions."""

    status_received = Signal(object)
    unavailable = Signal(str)
    action_succeeded = Signal(object)
    action_failed = Signal(str)

    def __init__(self, data_dir: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.data_dir = data_dir
        self.socket_file = socket_path()
        self._process: subprocess.Popen[bytes] | None = None
        self._heartbeat_thread: SentryHeartbeatThread | None = None
        self._action_thread: SentryActionThread | None = None

    @property
    def busy(self) -> bool:
        return self._action_thread is not None and self._action_thread.isRunning()

    def start(self) -> None:
        """Ensure the per-user monitor is present, then begin heartbeats."""
        try:
            exchange(self.socket_file, "get_status")
        except (OSError, ValueError):
            monitor = Path(__file__).resolve().parent / "sentry" / "monitor.py"
            try:
                with (self.data_dir / "sentry-process.log").open("ab") as monitor_log:
                    self._process = subprocess.Popen(
                        [sys.executable, str(monitor), "--socket", str(self.socket_file)],
                        stdin=subprocess.DEVNULL,
                        stdout=monitor_log,
                        stderr=subprocess.STDOUT,
                        start_new_session=True,
                        close_fds=True,
                    )
            except OSError as error:
                self.unavailable.emit(f"Could not start monitor: {error}")
        if self._heartbeat_thread is not None and self._heartbeat_thread.isRunning():
            return
        self._heartbeat_thread = SentryHeartbeatThread(self.socket_file)
        self._heartbeat_thread.status_received.connect(self.status_received)
        self._heartbeat_thread.unavailable.connect(self.unavailable)
        self._heartbeat_thread.start()

    def request(
        self,
        action: str,
        payload: dict[str, object] | None = None,
        timeout_seconds: float = 80.0,
    ) -> bool:
        """Start a single validated action request; return false if one is active."""
        if self.busy:
            return False
        thread = SentryActionThread(
            self.socket_file,
            action,
            payload=payload,
            timeout_seconds=timeout_seconds,
        )
        self._action_thread = thread
        thread.succeeded.connect(self._on_action_succeeded)
        thread.failed.connect(self._on_action_failed)
        thread.start()
        return True

    def stop_heartbeat(self) -> None:
        thread = self._heartbeat_thread
        if thread is not None and thread.isRunning():
            thread.requestInterruption()
            thread.wait(2500)
        self._heartbeat_thread = None

    def _release_action(self) -> None:
        thread = self._action_thread
        self._action_thread = None
        if thread is not None:
            thread.deleteLater()

    def _on_action_succeeded(self, response: object) -> None:
        self._release_action()
        self.action_succeeded.emit(response)

    def _on_action_failed(self, message: str) -> None:
        self._release_action()
        self.action_failed.emit(message)
