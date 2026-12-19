#!/usr/bin/env python3
"""Monitor-only Sentry companion process for the Linux GUI preview."""

from __future__ import annotations

import argparse
import json
import os
import socket
import socketserver
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

from protocol import PROTOCOL_VERSION, socket_path as default_socket_path

MAX_MESSAGE_BYTES = 4096
ALLOWED_MESSAGES = {"hello", "heartbeat", "get_status"}


class MonitorState:
    def __init__(self) -> None:
        self.started_at = time.monotonic()
        self.last_gui_heartbeat: float | None = None
        self.heartbeat_count = 0

    def receive(self, message_type: str) -> dict[str, object]:
        now = time.monotonic()
        if message_type in {"hello", "heartbeat"}:
            self.last_gui_heartbeat = now
            self.heartbeat_count += 1

        if self.last_gui_heartbeat is None:
            gui_status = "waiting"
        elif now - self.last_gui_heartbeat <= 6:
            gui_status = "connected"
        else:
            gui_status = "heartbeat_lost"

        return {
            "version": PROTOCOL_VERSION,
            "type": "status",
            "sentry": "online",
            "gui": gui_status,
            "softether_client": "not_monitored",
            "vpn_connection": "not_monitored",
            "firewall": "not_managed",
            "protection": "not_implemented",
            "uptime_seconds": int(now - self.started_at),
            "heartbeat_count": self.heartbeat_count,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }


class SentryRequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        if not self._same_user():
            self._send_error("unauthorized", "Sentry preview accepts only same-user clients.")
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
        if message_type not in ALLOWED_MESSAGES or set(request) != {"version", "type"}:
            self._send_error("invalid_request", "Unsupported message or unexpected fields.")
            return

        status = self.server.state.receive(message_type)
        self.wfile.write(json.dumps(status, separators=(",", ":")).encode("utf-8") + b"\n")

    def _same_user(self) -> bool:
        if not hasattr(socket, "SO_PEERCRED"):
            return True  # The per-user runtime directory and 0600 socket still restrict access.
        try:
            credentials = self.request.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
            )
            _pid, uid, _gid = struct.unpack("3i", credentials)
            return uid == os.getuid()
        except OSError:
            return False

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

    def __init__(self, path: Path) -> None:
        self.state = MonitorState()
        super().__init__(str(path), SentryRequestHandler)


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
            return connection.recv(MAX_MESSAGE_BYTES).endswith(b"\n")
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="SoftEther VPN Sentry monitor-only preview")
    parser.add_argument("--socket", type=Path, default=default_socket_path())
    args = parser.parse_args()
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
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
