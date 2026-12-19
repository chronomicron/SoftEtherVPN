"""Qt heartbeat client for the monitor-only Sentry preview."""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .protocol import PROTOCOL_VERSION

MAX_MESSAGE_BYTES = 4096


def exchange(socket_file: Path, message_type: str, timeout: float = 1.5) -> dict[str, object]:
    """Send one versioned message and return the Sentry response."""
    request = json.dumps(
        {"version": PROTOCOL_VERSION, "type": message_type}, separators=(",", ":")
    ).encode("utf-8") + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(socket_file))
        connection.sendall(request)
        chunks = bytearray()
        while len(chunks) <= MAX_MESSAGE_BYTES:
            chunk = connection.recv(min(1024, MAX_MESSAGE_BYTES + 1 - len(chunks)))
            if not chunk:
                break
            chunks.extend(chunk)
            if b"\n" in chunk:
                break
    if len(chunks) > MAX_MESSAGE_BYTES or not chunks.endswith(b"\n"):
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

    def __init__(self, socket_file: Path, interval_seconds: float = 2.0) -> None:
        super().__init__()
        self.socket_file = socket_file
        self.interval_seconds = interval_seconds

    def run(self) -> None:
        first = True
        while not self.isInterruptionRequested():
            try:
                status = exchange(self.socket_file, "hello" if first else "heartbeat")
                first = False
                self.status_received.emit(status)
            except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
                self.unavailable.emit(str(error))
            self.msleep(round(self.interval_seconds * 1000))
