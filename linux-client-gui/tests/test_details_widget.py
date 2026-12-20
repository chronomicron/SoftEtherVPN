import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from widgets.details import ServerDetailsPanel


class ServerDetailsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_actions_emit_signals_and_fields_are_exposed(self):
        panel = ServerDetailsPanel()
        actions = []
        panel.favorite_requested.connect(lambda: actions.append("favorite"))
        panel.connect_requested.connect(lambda: actions.append("connect"))
        panel.disconnect_requested.connect(lambda: actions.append("disconnect"))

        panel.favorite_button.setEnabled(True)
        panel.connect_button.setEnabled(True)
        panel.disconnect_button.setEnabled(True)
        panel.favorite_button.click()
        panel.connect_button.click()
        panel.disconnect_button.click()

        self.assertEqual(actions, ["favorite", "connect", "disconnect"])
        self.assertEqual(
            set(panel.detail_values),
            {
                "country",
                "server",
                "ip",
                "softether_port",
                "sessions",
                "uptime",
                "speed",
                "ping",
                "score",
                "catalog",
                "logging",
                "operator",
            },
        )
        panel.close()


if __name__ == "__main__":
    unittest.main()
