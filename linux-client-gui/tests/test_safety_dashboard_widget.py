import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit

from state import ConnectionPhase
from widgets.safety_dashboard import SafetyDashboard


class SafetyDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_service_buttons_emit_requests_and_cards_are_exposed(self):
        panel = SafetyDashboard()
        actions = []
        panel.start_service_requested.connect(lambda: actions.append("start"))
        panel.stop_service_requested.connect(lambda: actions.append("stop"))

        panel.start_service_button.click()
        panel.stop_service_button.click()
        firewall_actions = []
        panel.firewall_enable_requested.connect(lambda: firewall_actions.append("enable"))
        panel.firewall_release_requested.connect(lambda: firewall_actions.append("release"))
        panel.firewall_repair_requested.connect(lambda: firewall_actions.append("repair"))
        reset_actions = []
        panel.reset_managed_state_requested.connect(lambda: reset_actions.append("reset"))
        self.assertTrue(panel.reset_managed_state_button.isEnabled())
        panel.reset_managed_state_button.click()
        self.assertEqual(reset_actions, ["reset"])

        self.assertEqual(actions, ["start", "stop"])
        self.assertEqual(panel.protection_value.text(), "Unavailable")
        self.assertEqual(panel.sentry_value.text(), "Starting…")
        self.assertEqual(panel.firewall_value.text(), "Not managed")
        self.assertTrue(panel.start_service_button.toolTip())
        self.assertTrue(panel.stop_service_button.toolTip())
        self.assertTrue(panel.enable_firewall_button.toolTip())
        self.assertTrue(panel.release_firewall_button.toolTip())
        self.assertTrue(panel.repair_firewall_button.toolTip())
        self.assertTrue(panel.reset_managed_state_button.toolTip())
        self.assertTrue(panel.auto_firewall_checkbox.toolTip())
        card_titles = panel.findChildren(QLabel, "safetyCardTitle")
        self.assertEqual(len(card_titles), 4)
        self.assertTrue(all(title.toolTip() for title in card_titles))
        self.assertFalse(panel.enable_firewall_button.isEnabled())
        self.assertFalse(panel.release_firewall_button.isEnabled())
        self.assertFalse(panel.repair_firewall_button.isEnabled())
        self.assertIn("direct traffic may leave", panel.firewall_detail.text().lower())
        self.assertIn("Sentry", panel.enable_firewall_button.toolTip())
        panel.show_firewall_status(
            "inactive", "No Sentry table is active. Direct traffic may leave outside the VPN."
        )
        self.assertEqual(panel.firewall_value.text(), "Inactive")
        self.assertIn("may leave outside the VPN", panel.firewall_detail.text())
        self.assertIn("#ff7474", panel.firewall_dot.styleSheet())
        panel.show_firewall_status(
            "inactive", "Path is ready.", enable_available=True
        )
        self.assertTrue(panel.enable_firewall_button.isEnabled())
        panel.enable_firewall_button.click()
        panel.show_firewall_status(
            "active", "Sentry owns the table.", release_available=True
        )
        self.assertTrue(panel.release_firewall_button.isEnabled())
        panel.release_firewall_button.click()
        self.assertEqual(firewall_actions, ["enable", "release"])
        panel.show_firewall_status("unknown", "Ownership could not be verified.")
        self.assertTrue(panel.reset_managed_state_button.isEnabled())
        self.assertFalse(panel.enable_firewall_button.isEnabled())
        self.assertFalse(panel.release_firewall_button.isEnabled())
        panel.show_firewall_status(
            "unknown", "The table is missing.", release_available=True,
            repair_available=True,
        )
        self.assertTrue(panel.release_firewall_button.isEnabled())
        self.assertTrue(panel.repair_firewall_button.isEnabled())
        panel.repair_firewall_button.click()
        self.assertEqual(panel.firewall_value.text(), "Unknown")
        self.assertEqual(firewall_actions, ["enable", "release", "repair"])
        self.assertIn("#ffd166", panel.firewall_dot.styleSheet())
        panel.show_firewall_status("unknown", "Reset in progress.", pending=True)
        self.assertFalse(panel.reset_managed_state_button.isEnabled())
        self.assertIsInstance(panel.vpn_detail, QPlainTextEdit)
        self.assertTrue(panel.vpn_detail.isReadOnly())
        self.assertEqual(
            panel.vpn_detail.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        )
        self.assertEqual(
            panel.vpn_detail.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )
        panel.close()

    def test_show_phase_updates_status_text_detail_and_indicator(self):
        panel = SafetyDashboard()

        panel.show_phase(ConnectionPhase.CONNECTING)
        self.assertEqual(panel.protection_value.text(), "Connecting")
        self.assertIn("not reported", panel.protection_detail.text().lower())

        panel.show_phase(ConnectionPhase.CONNECTED_UNVERIFIED, address="10.211.1.152/16")
        self.assertEqual(panel.protection_value.text(), "Unverified")
        self.assertIn("10.211.1.152/16", panel.protection_detail.text())
        self.assertIn("#ffd166", panel.protection_dot.styleSheet())
        panel.close()

    def test_every_connection_phase_has_a_visible_presentation(self):
        panel = SafetyDashboard()
        for phase in ConnectionPhase:
            panel.show_phase(phase)
            self.assertTrue(panel.protection_value.text(), phase.name)
            self.assertTrue(panel.protection_detail.text(), phase.name)
            self.assertIn("color:", panel.protection_dot.styleSheet(), phase.name)
        panel.close()

    def test_automatic_firewall_preference_is_persistent_ui_state(self):
        panel = SafetyDashboard()
        changes = []
        panel.auto_firewall_toggled.connect(changes.append)

        panel.set_auto_firewall_checked(True)
        self.assertTrue(panel.auto_firewall_checkbox.isChecked())
        self.assertEqual(changes, [])
        panel.auto_firewall_checkbox.setChecked(False)
        self.assertEqual(changes, [False])
        panel.close()


if __name__ == "__main__":
    unittest.main()
