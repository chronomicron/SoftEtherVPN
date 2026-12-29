import unittest

from catalog import Server
from state import ConnectionPhase, ConnectionStateMachine


def server() -> Server:
    return Server("relay", "203.0.113.10", "Japan", "JP", softether_tcp_port=443)


class ConnectionStateMachineTests(unittest.TestCase):
    def test_observed_service_and_vpn_states_select_phases(self):
        state = ConnectionStateMachine()
        self.assertEqual(state.phase, ConnectionPhase.UNKNOWN)

        changes = state.observe("stopped", "disconnected")
        self.assertEqual(changes, (True, True))
        self.assertEqual(state.phase, ConnectionPhase.SERVICE_STOPPED)
        self.assertFalse(state.connected)

        state.observe("running", "disconnected")
        self.assertEqual(state.phase, ConnectionPhase.IDLE)

        state.observe("running", "connecting")
        self.assertEqual(state.phase, ConnectionPhase.CONNECTING)

        state.observe("running", "connected")
        self.assertEqual(state.phase, ConnectionPhase.CONNECTED_UNVERIFIED)
        self.assertTrue(state.connected)

    def test_connect_and_disconnect_operations_complete_explicitly(self):
        state = ConnectionStateMachine()
        selected = server()
        state.observe("running", "disconnected")

        state.begin("connect_vpngate", selected)
        self.assertEqual(state.phase, ConnectionPhase.CONNECTING)
        self.assertTrue(state.connection_action_pending)
        self.assertIs(state.pending_server, selected)
        state.complete_connect(selected)
        self.assertEqual(state.phase, ConnectionPhase.CONNECTED_UNVERIFIED)
        self.assertTrue(state.connected)
        self.assertEqual(state.active_server_ip, selected.ip)
        self.assertIsNone(state.pending_action)

        state.begin("disconnect_vpngate")
        self.assertEqual(state.phase, ConnectionPhase.DISCONNECTING)
        state.complete_disconnect()
        self.assertEqual(state.phase, ConnectionPhase.IDLE)
        self.assertFalse(state.connected)
        self.assertIsNone(state.active_server_ip)

    def test_service_operations_and_queued_connection(self):
        state = ConnectionStateMachine()
        selected = server()
        state.observe("stopped", "disconnected")

        state.queue_connect(selected)
        state.begin("start_client")
        self.assertEqual(state.phase, ConnectionPhase.STARTING_SERVICE)
        self.assertFalse(state.connection_action_pending)
        state.observe("running", "disconnected")
        self.assertEqual(state.phase, ConnectionPhase.STARTING_SERVICE)
        state.complete_service_start()
        self.assertEqual(state.phase, ConnectionPhase.IDLE)
        self.assertIs(state.take_queued_connect(), selected)
        self.assertIsNone(state.take_queued_connect())

        state.begin("stop_client")
        self.assertEqual(state.phase, ConnectionPhase.STOPPING_SERVICE)
        state.complete_service_stop()
        self.assertEqual(state.phase, ConnectionPhase.SERVICE_STOPPED)
        self.assertFalse(state.connected)

    def test_connected_property_tracks_observed_vpn_state_during_operations(self):
        state = ConnectionStateMachine()
        state.observe("running", "connected", "203.0.113.10")
        self.assertTrue(state.connected)
        self.assertEqual(state.active_server_ip, "203.0.113.10")

        state.begin("disconnect_vpngate")
        self.assertTrue(state.connected)
        state.observe("running", "disconnected")
        self.assertFalse(state.connected)
        self.assertIsNone(state.active_server_ip)
        self.assertEqual(state.phase, ConnectionPhase.DISCONNECTING)

        state.complete_disconnect()
        self.assertFalse(state.connected)
        self.assertEqual(state.phase, ConnectionPhase.IDLE)

    def test_guarded_network_state_allows_explicit_disconnect_cleanup(self):
        state = ConnectionStateMachine()
        state.observe("running", "disconnected", network_guarded=True)

        self.assertFalse(state.connected)
        self.assertTrue(state.disconnect_available)
        self.assertEqual(state.phase, ConnectionPhase.IDLE)

        state.begin("disconnect_vpngate")
        self.assertEqual(state.phase, ConnectionPhase.DISCONNECTING)
        state.complete_disconnect()

        self.assertFalse(state.network_guarded)
        self.assertFalse(state.disconnect_available)
        self.assertEqual(state.phase, ConnectionPhase.IDLE)

    def test_rejects_unknown_operations(self):
        with self.assertRaisesRegex(ValueError, "Unsupported connection operation"):
            ConnectionStateMachine().begin("run_arbitrary_command")

    def test_rejects_overlapping_or_phase_invalid_operations(self):
        state = ConnectionStateMachine()
        state.begin("start_client")
        with self.assertRaisesRegex(RuntimeError, "already in progress"):
            state.begin("connect_vpngate", server())

        state.finish()
        with self.assertRaisesRegex(RuntimeError, "Cannot begin disconnect_vpngate"):
            state.begin("disconnect_vpngate")


if __name__ == "__main__":
    unittest.main()
