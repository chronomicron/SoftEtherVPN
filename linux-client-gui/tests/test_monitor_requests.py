import json
import io
import os
import struct
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sentry import monitor
from sentry.monitor import MAX_MESSAGE_BYTES, PROTOCOL_VERSION, MonitorState, SentryRequestHandler


class MemoryRequest:
    def __init__(self, raw: bytes):
        self.reader = io.BytesIO(raw)
        self.writer = MemoryWriter()

    def makefile(self, mode, _buffering=-1):
        return self.reader if "r" in mode else self.writer

    def sendall(self, value: bytes) -> None:
        self.writer.write(value)

    def getsockopt(self, *_args):
        return struct.pack("3i", os.getpid(), os.getuid(), os.getgid())


class MemoryWriter:
    def __init__(self):
        self.data = bytearray()

    def write(self, value: bytes) -> int:
        self.data.extend(value)
        return len(value)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def getvalue(self) -> bytes:
        return bytes(self.data)


def request_response(raw: bytes, state: MonitorState | None = None) -> dict[str, object]:
    state = state or MonitorState()
    state.receive = Mock(  # type: ignore[method-assign]
        return_value={
            "version": PROTOCOL_VERSION,
            "type": "status",
            "sentry_events": [],
        }
    )
    server = SimpleNamespace(state=state)
    request = MemoryRequest(raw)
    SentryRequestHandler(request, ("local", 0), server)
    return json.loads(request.writer.getvalue().decode("utf-8"))


def encoded_request(**fields: object) -> bytes:
    return json.dumps({"version": PROTOCOL_VERSION, **fields}).encode("utf-8") + b"\n"


class TestSentryRequest:
    def test_accepts_status_request(self):
        state = MonitorState()

        response = request_response(encoded_request(type="get_status"), state)

        assert response["type"] == "status"
        state.receive.assert_called_once_with("get_status")  # type: ignore[attr-defined]

    def test_rejects_unknown_action_and_extra_fields(self):
        unknown = request_response(encoded_request(type="execute_shell"))
        extra = request_response(encoded_request(type="get_status", command="vpnclient stop"))

        assert unknown["code"] == "invalid_request"
        assert extra["code"] == "invalid_request"

    def test_rejects_boolean_and_string_ports(self):
        boolean_port = request_response(
            encoded_request(type="connect_vpngate", server_ip="192.0.2.1", port=True)
        )
        string_port = request_response(
            encoded_request(type="connect_vpngate", server_ip="192.0.2.1", port="443")
        )

        assert boolean_port["code"] == "invalid_request"
        assert string_port["code"] == "invalid_request"

    def test_rejects_oversized_and_unterminated_messages(self):
        oversized = request_response(b"{" + b" " * MAX_MESSAGE_BYTES + b"}\n")
        unterminated = request_response(b'{"version":12,"type":"get_status"}')

        assert oversized["code"] == "invalid_request"
        assert unterminated["code"] == "invalid_request"

    def test_action_lock_returns_structured_busy_result(self):
        state = MonitorState()
        assert state._action_lock.acquire(blocking=False)
        try:
            response = request_response(
                encoded_request(type="connect_vpngate", server_ip="192.0.2.1"), state
            )
        finally:
            state._action_lock.release()

        result = response["action_result"]
        assert isinstance(result, dict)
        assert result["code"] == "action_in_progress"
        state.receive.assert_called_once_with("get_status")  # type: ignore[attr-defined]

    def test_same_user_check_fails_closed_when_peer_credentials_are_unavailable(self):
        handler = object.__new__(SentryRequestHandler)
        handler.request = Mock()
        handler.request.getsockopt.side_effect = OSError("peer credentials unavailable")

        assert handler._same_user() is False

    def test_same_user_check_fails_closed_when_peer_credentials_api_is_missing(self):
        handler = object.__new__(SentryRequestHandler)
        handler.request = MemoryRequest(b"")

        with patch.object(monitor, "socket", SimpleNamespace()):
            assert handler._same_user() is False
