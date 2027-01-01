import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from widgets.activity_log import ActivityLogPanel


class ActivityLogPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_clear_and_debug_actions_are_emitted(self):
        panel = ActivityLogPanel(debug_enabled=False)
        clear_calls = []
        debug_calls = []
        panel.clear_requested.connect(lambda: clear_calls.append(True))
        panel.debug_toggled.connect(debug_calls.append)

        panel.clear_button.click()
        panel.debug_button.click()

        self.assertEqual(clear_calls, [True])
        self.assertEqual(debug_calls, [True])
        self.assertTrue(panel.clear_button.toolTip())
        self.assertTrue(panel.debug_button.toolTip())
        self.assertTrue(panel.log_output.isReadOnly())
        panel.close()


if __name__ == "__main__":
    unittest.main()
