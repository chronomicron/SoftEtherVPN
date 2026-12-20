import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sentry_controller import SentryController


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

    def test_releases_completed_action_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            controller = SentryController(Path(directory))
            with patch("sentry_controller.SentryActionThread", StubActionThread):
                controller.request("start_client")
            thread = StubActionThread.instances[0]

            controller._release_action()

            self.assertFalse(controller.busy)
            self.assertTrue(thread.deleted)


if __name__ == "__main__":
    unittest.main()
