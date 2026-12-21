import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentry_controller import SentryController
from catalog import Server
from sentry.protocol import PROTOCOL_VERSION
from state import ConnectionStateMachine


class StubSignal:
    def connect(self, _callback):
        pass


class StubActionThread:
    instances = []

    def __init__(self, socket_file, action, payload=None, timeout_seconds=80.0):
        self.socket_file = socket_file
        self.action = action
        self.payload = payload
        self.timeout_seconds = timeout_seconds
        self.succeeded = StubSignal()
        self.failed = StubSignal()
        self.running = False
        self.deleted = False
        self.instances.append(self)

    def start(self):
        self.running = True

    def isRunning(self):
        return self.running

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

    def test_monitor_owns_rotating_process_log(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            with (
                patch("sentry_controller.cleanup_obsolete_monitors", return_value=[]),
                patch("sentry_controller.exchange", side_effect=OSError("missing socket")),
                patch("sentry_controller.subprocess.Popen") as popen,
                patch("sentry_controller.SentryHeartbeatThread", StubHeartbeatThread),
            ):
                controller.start()

            command = popen.call_args.args[0]
            self.assertIn("--log-file", command)
            self.assertEqual(command[command.index("--log-file") + 1], str(Path(directory) / "sentry-process.log"))
            self.assertEqual(popen.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(popen.call_args.kwargs["stderr"], subprocess.DEVNULL)

    def test_startup_cleanup_events_are_forwarded_to_the_gui(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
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
            self.assertTrue(thread.deleted)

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

            self.assertEqual(vpngate_results, [{"ok": True, "action": "connect_vpngate"}])
            self.assertEqual(service_results, [{"ok": True}])

    def test_rejects_response_without_action_result(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            errors = []
            controller.action_failed.connect(errors.append)
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
                controller._on_action_succeeded({"type": "status"})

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
