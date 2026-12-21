"""Qt heartbeat and action client for the Sentry development preview."""

from __future__ import annotations

import json
import socket
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .protocol import PROTOCOL_VERSION

MAX_RESPONSE_BYTES = 32768


def exchange(
    socket_file: Path,
    message_type: str,
    timeout: float = 1.5,
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    """Send one versioned message and return the Sentry response."""
    request_data: dict[str, object] = {"version": PROTOCOL_VERSION, "type": message_type}
    if payload:
        request_data.update(payload)
    request = json.dumps(request_data, separators=(",", ":")).encode("utf-8") + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(socket_file))
        connection.sendall(request)
        chunks = bytearray()
        while len(chunks) <= MAX_RESPONSE_BYTES:
            chunk = connection.recv(min(4096, MAX_RESPONSE_BYTES + 1 - len(chunks)))
            if not chunk:
                break
            chunks.extend(chunk)
            if b"\n" in chunk:
                break
    if len(chunks) > MAX_RESPONSE_BYTES or not chunks.endswith(b"\n"):
        raise ValueError("Sentry returned an incomplete or oversized status message.")
    response = json.loads(chunks.decode("utf-8"))
    if not isinstance(response, dict):
        raise ValueError("Sentry returned an invalid status message.")
    if response.get("version") != PROTOCOL_VERSION or response.get("type") != "status":
        message = response.get("message", "Unsupported response")
        raise ValueError(str(message))
    return response


class SentryHeartbeatThread(QThread):
    status_received = Signal(object)
    unavailable = Signal(str)

    def __init__(
        self,
        socket_file: Path,
        gui_instance_id: str,
        interval_seconds: float = 2.0,
    ) -> None:
        super().__init__()
        self.socket_file = socket_file
        self.gui_instance_id = gui_instance_id
        self.interval_seconds = interval_seconds

    def run(self) -> None:
        first = True
        while not self.isInterruptionRequested():
            try:
                status = exchange(
                    self.socket_file,
                    "hello" if first else "heartbeat",
                    timeout=8.0,
                    payload={"gui_instance_id": self.gui_instance_id},
                )
                first = False
                self.status_received.emit(status)
            except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
                self.unavailable.emit(str(error))
            self.msleep(round(self.interval_seconds * 1000))


class SentryActionThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        socket_file: Path,
        action: str,
        payload: dict[str, object] | None = None,
        timeout_seconds: float = 80.0,
    ) -> None:
        super().__init__()
        self.socket_file = socket_file
        self.action = action
        self.payload = payload
        self.timeout_seconds = timeout_seconds

    def run(self) -> None:
        try:
            self.succeeded.emit(
                exchange(
                    self.socket_file,
                    self.action,
                    timeout=self.timeout_seconds,
                    payload=self.payload,
                )
            )
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            self.failed.emit(str(error))
