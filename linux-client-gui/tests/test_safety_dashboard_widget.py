import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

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

        self.assertEqual(actions, ["start", "stop"])
        self.assertEqual(panel.protection_value.text(), "Unavailable")
        self.assertEqual(panel.sentry_value.text(), "Starting…")
        self.assertEqual(panel.firewall_value.text(), "Not managed")
        panel.close()


if __name__ == "__main__":
    unittest.main()
