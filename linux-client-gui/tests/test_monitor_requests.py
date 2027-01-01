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


def request_response(
    raw: bytes,
    state: MonitorState | None = None,
    *,
    mock_receive: bool = True,
    peer_authorizer=None,
) -> dict[str, object]:
    state = state or MonitorState()
    state._get_softether_status = Mock(  # type: ignore[method-assign]
        return_value={
            "softether_client": "unknown",
            "vpn_connection": "unknown",
            "vpn_detail": "test",
        }
    )
    if mock_receive:
        state.receive = Mock(  # type: ignore[method-assign]
            return_value={
                "version": PROTOCOL_VERSION,
                "type": "status",
                "sentry_events": [],
            }
        )
    server = SimpleNamespace(
        state=state,
        authorize_peer=peer_authorizer or (lambda peer_uid: peer_uid == os.getuid()),
        request_shutdown_after_response=Mock(),
    )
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

    def test_rejects_peer_when_service_authorizer_denies_uid(self):
        response = request_response(
            encoded_request(type="get_status"),
            peer_authorizer=lambda _peer_uid: False,
        )

        assert response["type"] == "error"
        assert response["code"] == "unauthorized"

    def test_hello_binds_instance_marker_to_kernel_peer_pid(self):
        state = MonitorState()
        instance_id = "a" * 32

        response = request_response(
            encoded_request(type="hello", gui_instance_id=instance_id),
            state,
            mock_receive=False,
        )

        assert response["type"] == "status"
        assert state.gui_instance_id == instance_id
        assert state.gui_pid == os.getpid()

    def test_heartbeat_requires_a_well_formed_gui_instance_marker(self):
        missing = request_response(encoded_request(type="heartbeat"))
        malformed = request_response(
            encoded_request(type="heartbeat", gui_instance_id="not-a-uuid")
        )

        assert missing["code"] == "invalid_request"
        assert malformed["code"] == "invalid_request"

    def test_monitor_distinguishes_live_gui_process_from_gone_process(self):
        state = MonitorState()
        state._get_softether_status = Mock(return_value={})  # type: ignore[method-assign]
        instance_id = "b" * 32

        with patch.object(state, "_process_start_ticks", return_value=1234):
            live = state.receive(
                "hello", gui_instance_id=instance_id, peer_pid=os.getpid()
            )
        with patch.object(state, "_process_start_ticks", return_value=None):
            gone = state.receive("get_status")

        assert live["gui_instance_id"] == instance_id
        assert live["gui_pid"] == os.getpid()
        assert live["gui_process_alive"] is True
        assert gone["gui_process_alive"] is False

    def test_monitor_status_reports_state_changing_action(self):
        state = MonitorState()
        state._get_softether_status = Mock(return_value={})  # type: ignore[method-assign]

        idle = state.receive("get_status")
        assert idle["action_in_progress"] is False

        assert state._action_lock.acquire(blocking=False)
        try:
            busy = state.receive("get_status")
        finally:
            state._action_lock.release()

        assert busy["action_in_progress"] is True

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

    def test_firewall_actions_are_fixed_and_serialized(self):
        state = MonitorState()
        state.control_firewall = Mock(  # type: ignore[method-assign]
            return_value={"ok": True, "action": "enable_firewall", "message": "enabled"}
        )

        response = request_response(encoded_request(type="enable_firewall"), state)

        assert response["action_result"]["action"] == "enable_firewall"
        assert response["firewall_status"] == "not_managed"
        state.control_firewall.assert_called_once_with("enable_firewall")

    def test_managed_reset_is_a_fixed_serialized_action(self):
        state = MonitorState()
        state.reset_managed_state = Mock(  # type: ignore[method-assign]
            return_value={
                "ok": True,
                "action": "reset_managed_state",
                "message": "reset complete",
            }
        )

        response = request_response(encoded_request(type="reset_managed_state"), state)

        assert response["action_result"]["action"] == "reset_managed_state"
        state.reset_managed_state.assert_called_once_with()  # type: ignore[attr-defined]

    def test_successful_managed_reset_requests_service_shutdown_after_response(self):
        state = MonitorState()
        state.reset_managed_state = Mock(  # type: ignore[method-assign]
            return_value={"ok": True, "action": "reset_managed_state", "message": "reset complete"}
        )
        server = SimpleNamespace(
            state=state,
            authorize_peer=lambda peer_uid: peer_uid == os.getuid(),
            request_shutdown_after_response=Mock(),
        )
        request = MemoryRequest(encoded_request(type="reset_managed_state"))

        SentryRequestHandler(request, ("local", 0), server)

        assert json.loads(request.writer.getvalue())["action_result"]["ok"] is True
        server.request_shutdown_after_response.assert_called_once_with()

    def test_managed_reset_rejects_client_supplied_commands(self):
        response = request_response(
            encoded_request(type="reset_managed_state", command="nft flush ruleset")
        )

        assert response["type"] == "error"
        assert response["code"] == "invalid_request"


def test_managed_reset_cleans_owned_state_in_order_and_preserves_other_rules():
    network = Mock()
    network.status = SimpleNamespace(
        phase="idle", route_status="restored", dns_status="restored", detail=""
    )
    firewall = Mock()
    firewall.inspect_status.return_value = SimpleNamespace(
        state="inactive", orphaned_owned_table=False, release_available=False, detail="inactive"
    )
    state = MonitorState(network_session=network, firewall_manager=firewall)
    state._get_softether_status = Mock(  # type: ignore[method-assign]
        side_effect=[
            {"softether_client": "running", "vpn_connection": "connected"},
            {"softether_client": "running", "vpn_connection": "disconnected"},
            {"softether_client": "stopped", "vpn_connection": "disconnected"},
        ]
    )
    state._run_vpncmd = Mock(return_value={"ok": True, "message": "disconnected"})  # type: ignore[method-assign]
    state.stop_network_session = Mock(return_value=network.status)  # type: ignore[method-assign]
    state.control_softether_client = Mock(  # type: ignore[method-assign]
        return_value={"ok": True, "message": "stopped"}
    )

    result = state.reset_managed_state()

    assert result["ok"] is True
    state._run_vpncmd.assert_called_once_with(  # type: ignore[attr-defined]
        ["AccountDisconnect", "SoftEtherGUI"], privileged=False
    )
    state.stop_network_session.assert_called_once_with()  # type: ignore[attr-defined]
    state.control_softether_client.assert_called_once_with("stop_client")  # type: ignore[attr-defined]
    firewall.release.assert_not_called()


def test_managed_reset_keeps_firewall_when_network_restore_is_unverified():
    network = Mock()
    network.status = SimpleNamespace(
        phase="cleanup_pending", route_status="guarded", dns_status="guarded",
        detail="route restoration failed",
    )
    firewall = Mock()
    state = MonitorState(network_session=network, firewall_manager=firewall)
    state._get_softether_status = Mock(  # type: ignore[method-assign]
        return_value={"softether_client": "stopped", "vpn_connection": "disconnected"}
    )
    state.stop_network_session = Mock(return_value=network.status)  # type: ignore[method-assign]

    result = state.reset_managed_state()

    assert result["ok"] is False
    assert "route restoration failed" in str(result["details"])
    firewall.inspect_status.assert_not_called()

    def test_firewall_request_rejects_extra_fields(self):
        response = request_response(
            encoded_request(type="enable_firewall", interface="enp0s8")
        )

        assert response["type"] == "error"
        assert response["code"] == "invalid_request"

    def test_vm_lab_debug_action_is_fixed_and_serialized(self):
        state = MonitorState()
        state.connect_lab = Mock(  # type: ignore[method-assign]
            return_value={"ok": True, "action": "connect_lab", "message": "connected"}
        )

        response = request_response(encoded_request(type="connect_lab"), state)

        assert response["action_result"]["action"] == "connect_lab"
        state.connect_lab.assert_called_once_with()  # type: ignore[attr-defined]

    def test_vm_lab_debug_action_rejects_client_supplied_endpoint(self):
        response = request_response(
            encoded_request(type="connect_lab", server_ip="198.51.100.4")
        )

        assert response["type"] == "error"
        assert response["code"] == "invalid_request"

    def test_large_lab_action_reply_is_trimmed_to_one_bounded_json_line(self):
        state = MonitorState()
        state._get_softether_status = Mock(  # type: ignore[method-assign]
            return_value={
                "softether_client": "running",
                "vpn_connection": "disconnected",
                "vpn_detail": "test",
            }
        )
        state.receive = Mock(  # type: ignore[method-assign]
            return_value={
                "version": PROTOCOL_VERSION,
                "type": "status",
                "sentry_events": [],
            }
        )
        state.connect_lab = Mock(  # type: ignore[method-assign]
            return_value={
                "ok": True,
                "action": "connect_lab",
                "message": "connected",
                "details": "large diagnostic output " * 10000,
            }
        )
        request = MemoryRequest(encoded_request(type="connect_lab"))
        server = SimpleNamespace(
            state=state,
            authorize_peer=lambda peer_uid: peer_uid == os.getuid(),
        )

        SentryRequestHandler(request, ("local", 0), server)

        raw = request.writer.getvalue()
        response = json.loads(raw.decode("utf-8"))
        assert len(raw) <= monitor.MAX_RESPONSE_BYTES
        assert raw.endswith(b"\n")
        assert response["action_result"]["ok"] is True
        assert response["action_result"]["details"].endswith("…")

    def test_active_firewall_status_says_when_vpn_is_not_active(self):
        manager = Mock()
        manager.inspect_status.return_value = SimpleNamespace(
            state="active", detail="The Sentry connected-state table is active.",
            release_available=True,
        )
        state = MonitorState(firewall_manager=manager)

        fields = state._firewall_status_fields()

        assert fields["firewall_status"] == "active"
        assert "ordinary traffic remains blocked until this table is released" in fields[
            "firewall_detail"
        ]
        assert fields["firewall_release_available"] is True

    def test_disconnect_keeps_firewall_owned_until_explicit_release(self):
        manager = Mock()
        manager.inspect_status.return_value = SimpleNamespace(
            state="active", detail="The Sentry connected-state table is active.",
            release_available=True,
        )
        state = MonitorState(firewall_manager=manager)
        state._run_vpncmd = Mock(return_value={"ok": True, "message": "Disconnected."})  # type: ignore[method-assign]

        result = state.disconnect_vpngate()
        fields = state._firewall_status_fields()

        assert result["ok"] is True
        manager.release.assert_not_called()
        assert fields["firewall_status"] == "active"
        assert "traffic remains blocked until this table is released" in fields["firewall_detail"]
        assert fields["firewall_release_available"] is True

    def test_firewall_enable_fails_closed_without_managed_live_network(self):
        manager = Mock()
        manager.inspect_status.return_value = SimpleNamespace(
            state="inactive", detail="No Sentry table is active."
        )
        state = MonitorState(firewall_manager=manager)

        result = state.control_firewall("enable_firewall")

        assert result["ok"] is False
        assert result["code"] == "firewall_enable_failed"
        manager.apply_connected_policy.assert_not_called()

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
