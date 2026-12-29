import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from catalog import Server
from sentry_controller import SentryController, VpnGateOutcome
from sentry.protocol import PROTOCOL_VERSION, SYSTEM_SOCKET_PATH
from state import ConnectionStateMachine


class StubSignal:
    def __init__(self):
        self.callbacks = []

    def connect(self, _callback):
        self.callbacks.append(_callback)

    def emit(self, *args):
        for callback in self.callbacks:
            callback(*args)


class StubActionThread:
    instances = []

    def __init__(self, socket_file, action, payload=None, timeout_seconds=80.0):
        self.socket_file = socket_file
        self.action = action
        self.payload = payload
        self.timeout_seconds = timeout_seconds
        self.succeeded = StubSignal()
        self.failed = StubSignal()
        self.finished = StubSignal()
        self.running = False
        self.deleted = False
        self.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

    def wait(self, _timeout_ms):
        return not self.running

    def deleteLater(self):
        self.deleted = True


class StubHeartbeatThread:
    def __init__(self, _socket_file, gui_instance_id):
        self.status_received = StubSignal()
        self.unavailable = StubSignal()
        self.running = False
        self.gui_instance_id = gui_instance_id

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running


class SentryControllerTests(unittest.TestCase):
    def setUp(self):
        StubActionThread.instances = []

    def test_dispatches_one_action_and_rejects_a_concurrent_action(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            payload = {"server_ip": "203.0.113.10", "port": 443}

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                self.assertTrue(
                    controller.request("connect_vpngate", payload, timeout_seconds=130.0)
                )
                self.assertTrue(controller.busy)
                self.assertFalse(controller.request("stop_client"))

            thread = StubActionThread.instances[0]
            self.assertEqual(thread.action, "connect_vpngate")
            self.assertEqual(thread.payload, payload)
            self.assertEqual(thread.timeout_seconds, 130.0)
            self.assertEqual(len(StubActionThread.instances), 1)

    def test_routes_firewall_action_results_to_the_firewall_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            results = []
            controller.firewall_action_result.connect(results.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                self.assertTrue(controller.request("enable_firewall"))
            controller._on_action_succeeded(
                {
                    "action_result": {
                        "ok": True,
                        "action": "enable_firewall",
                        "message": "enabled",
                    },
                    "firewall_status": "active",
                }
            )

            self.assertEqual(results[0]["action_result"]["action"], "enable_firewall")
            thread = StubActionThread.instances[0]
            thread.running = False
            thread.finished.emit()
            self.assertFalse(controller.busy)

    def test_routes_repair_firewall_result_to_firewall_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            firewall_results = []
            service_results = []
            controller.firewall_action_result.connect(firewall_results.append)
            controller.service_action_result.connect(service_results.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                self.assertTrue(controller.request("repair_firewall"))
            controller._on_action_succeeded(
                {
                    "action_result": {
                        "ok": True,
                        "action": "repair_firewall",
                        "message": "repaired",
                    },
                    "firewall_status": "active",
                }
            )

            self.assertEqual(firewall_results[0]["action_result"]["action"], "repair_firewall")
            self.assertEqual(service_results, [])
            thread = StubActionThread.instances[0]
            thread.running = False
            thread.finished.emit()

    def test_repair_firewall_transport_failure_keeps_service_state_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            firewall_results = []
            service_results = []
            controller.firewall_action_result.connect(firewall_results.append)
            controller.service_action_result.connect(service_results.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                self.assertTrue(controller.request("repair_firewall"))
            controller._on_action_failed("socket disappeared")

            self.assertEqual(firewall_results[0]["action"], "repair_firewall")
            self.assertEqual(firewall_results[0]["firewall_status"], "unknown")
            self.assertEqual(service_results, [])

    def test_transport_failure_becomes_unknown_firewall_result(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            results = []
            controller.firewall_action_result.connect(results.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                self.assertTrue(controller.request("release_firewall"))
            controller._on_action_failed("socket disappeared")

            self.assertEqual(results[0]["firewall_status"], "unknown")
            self.assertFalse(results[0]["firewall_release_available"])

    def test_monitor_owns_rotating_process_log(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            controller.system_managed = False
            with (
                patch("sentry_controller.cleanup_obsolete_monitors", return_value=[]),
                patch(
                    "sentry_controller.exchange",
                    side_effect=[
                        OSError("missing socket"),
                        {"version": PROTOCOL_VERSION, "type": "status"},
                    ],
                ),
                patch("sentry_controller.subprocess.Popen") as popen,
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                popen.return_value.poll.return_value = None
                controller.start()

            command = popen.call_args.args[0]
            self.assertIn("--log-file", command)
            self.assertEqual(command[command.index("--log-file") + 1], str(Path(directory) / "sentry-process.log"))
            self.assertEqual(popen.call_args.kwargs["stdout"].name, str(Path(directory) / "sentry-process.log"))
            self.assertEqual(popen.call_args.kwargs["stderr"], subprocess.STDOUT)
            self.assertTrue(controller._heartbeat_thread.running)

    def test_preview_monitor_startup_reports_child_exit_and_skips_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            controller.system_managed = False
            unavailable = []
            controller.unavailable.connect(unavailable.append)
            with (
                patch("sentry_controller.cleanup_obsolete_monitors", return_value=[]),
                patch("sentry_controller.exchange", side_effect=OSError("no socket")),
                patch("sentry_controller.subprocess.Popen") as popen,
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                popen.return_value.poll.return_value = 2
                controller.start()

            self.assertEqual(len(unavailable), 1)
            self.assertIn("exit code 2", unavailable[0])
            self.assertIn("sentry-process.log", unavailable[0])
            self.assertIsNone(controller._heartbeat_thread)

    def test_managed_service_uses_system_socket_without_starting_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("sentry_controller.system_service_installed", return_value=True):
                controller = SentryController(Path(directory))
            self.assertTrue(controller.system_managed)
            self.assertEqual(controller.socket_file, SYSTEM_SOCKET_PATH)

            status = {"version": PROTOCOL_VERSION, "type": "status"}
            with (
                patch("sentry_controller.exchange", return_value=status),
                patch("sentry_controller.subprocess.Popen") as popen,
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                controller.start()

            popen.assert_not_called()

    def test_managed_service_unavailable_does_not_fall_back_to_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("sentry_controller.system_service_installed", return_value=True):
                controller = SentryController(Path(directory))
            unavailable = []
            controller.unavailable.connect(unavailable.append)

            with (
                patch("sentry_controller.exchange", side_effect=OSError("service down")),
                patch("sentry_controller.subprocess.Popen") as popen,
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                controller.start()

            self.assertEqual(len(unavailable), 1)
            self.assertIn("Managed Sentry service is unavailable", unavailable[0])
            popen.assert_not_called()

    def test_startup_cleanup_events_are_forwarded_to_the_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            controller.system_managed = False
            events = []
            controller.lifecycle_event.connect(lambda level, message: events.append((level, message)))
            status = {"version": PROTOCOL_VERSION, "type": "status"}
            with (
                patch(
                    "sentry_controller.cleanup_obsolete_monitors",
                    return_value=[("INFO", "Removed stale monitor-v11.sock.")],
                ) as cleanup,
                patch("sentry_controller.exchange", return_value=status),
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                controller.start()

            cleanup.assert_called_once_with(
                controller.socket_file,
                Path(__file__).resolve().parents[1] / "sentry" / "monitor.py",
            )
            self.assertEqual(events, [("INFO", "Removed stale monitor-v11.sock.")])

    def test_releases_completed_action_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
            thread = StubActionThread.instances[0]

            controller._release_action()

            self.assertFalse(controller.busy)
            self.assertFalse(thread.deleted)
            self.assertIn(thread, controller._retired_action_threads)
            thread.running = False
            thread.finished.emit()
            self.assertFalse(controller.busy)
            self.assertNotIn(thread, controller._retired_action_threads)
            self.assertTrue(thread.deleted)

    def test_wait_for_action_waits_for_live_thread_and_accepts_completed_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("release_firewall")
            thread = StubActionThread.instances[0]

            self.assertFalse(controller.wait_for_action(timeout_ms=0))
            thread.running = False
            self.assertTrue(controller.wait_for_action(timeout_ms=0))

    def test_routes_vpngate_and_service_results_by_action(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            vpngate_results = []
            service_results = []
            controller.vpngate_action_result.connect(vpngate_results.append)
            controller.service_action_result.connect(service_results.append)

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("connect_vpngate")
                controller._on_action_succeeded(
                    {"action_result": {"ok": True, "action": "connect_vpngate"}}
                )
                controller.request("stop_client")
                controller._on_action_succeeded({"action_result": {"ok": True}})

            self.assertEqual(len(vpngate_results), 1)
            self.assertIs(vpngate_results[0].outcome, VpnGateOutcome.CONNECTED)
            self.assertEqual(
                vpngate_results[0].raw,
                {"ok": True, "action": "connect_vpngate"},
            )
            self.assertEqual(service_results, [{"ok": True}])

    def test_connection_result_is_classified_and_reconciles_state_before_gui_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            state = ConnectionStateMachine()
            state.observe("running", "disconnected")
            selected = Server("relay", "203.0.113.10", "Japan", "JP")
            state.begin("connect_vpngate", selected)
            controller = SentryController(Path(directory), state)
            received = []
            controller.vpngate_action_result.connect(received.append)

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("connect_vpngate")
                controller._on_action_succeeded(
                    {
                        "action_result": {
                            "ok": False,
                            "action": "connect_vpngate",
                            "code": "server_unreachable",
                            "message": "No listener responded.",
                            "details": "Ports 443 and 5555 timed out.",
                        }
                    }
                )

            self.assertEqual(len(received), 1)
            self.assertIs(received[0].outcome, VpnGateOutcome.SERVER_UNREACHABLE)
            self.assertIs(received[0].server, selected)
            self.assertEqual(received[0].details, "Ports 443 and 5555 timed out.")
            self.assertIsNone(state.pending_action)
            self.assertEqual(state.phase.name, "IDLE")

    def test_disconnect_result_completes_state_in_controller(self):
        with tempfile.TemporaryDirectory() as directory:
            state = ConnectionStateMachine()
            state.observe("running", "connected")
            state.begin("disconnect_vpngate")
            controller = SentryController(Path(directory), state)
            received = []
            controller.vpngate_action_result.connect(received.append)

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("disconnect_vpngate")
                controller._on_action_succeeded(
                    {
                        "action_result": {
                            "ok": True,
                            "action": "disconnect_vpngate",
                            "message": "Disconnected.",
                        }
                    }
                )

            self.assertIs(received[0].outcome, VpnGateOutcome.DISCONNECTED)
            self.assertFalse(state.connected)
            self.assertIsNone(state.pending_action)

    def test_rejects_response_without_action_result(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            errors = []
            controller.action_failed.connect(errors.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
                controller._on_action_succeeded({"type": "status"})
            thread = StubActionThread.instances[0]
            thread.running = False
            thread.finished.emit()

            self.assertEqual(errors, ["Sentry returned no action result."])
            self.assertFalse(controller.busy)

    def test_successful_service_start_releases_queued_server_to_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            state = ConnectionStateMachine()
            controller = SentryController(Path(directory), state)
            selected = Server("relay", "203.0.113.10", "Japan", "JP", softether_tcp_port=443)
            ready = []
            controller.queued_connect_ready.connect(ready.append)
            state.queue_connect(selected)

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
                controller._on_action_succeeded(
                    {"action_result": {"ok": True, "action": "start_client"}}
                )

            self.assertEqual(ready, [selected])
            self.assertIsNone(state.queued_server)

    def test_failed_service_start_clears_queued_server(self):
        with tempfile.TemporaryDirectory() as directory:
            state = ConnectionStateMachine()
            controller = SentryController(Path(directory), state)
            selected = Server("relay", "203.0.113.10", "Japan", "JP")
            state.queue_connect(selected)

            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
                controller._on_action_failed("authorization failed")

            self.assertIsNone(state.queued_server)


if __name__ == "__main__":
    unittest.main()
