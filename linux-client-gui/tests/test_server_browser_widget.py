import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from widgets.server_browser import ServerBrowserPanel


class ServerBrowserPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_controls_emit_actions_and_preserve_initial_view(self):
        panel = ServerBrowserPanel(search_text="Japan", sort_order="ping", selected_tab=1)
        events = []
        panel.refresh_requested.connect(lambda: events.append("refresh"))
        panel.search_changed.connect(lambda value: events.append(("search", value)))
        panel.sort_changed.connect(lambda index: events.append(("sort", index)))
        panel.tab_changed.connect(lambda index: events.append(("tab", index)))

        panel.refresh_button.click()
        panel.search_box.setText("Tokyo")
        panel.sort_combo.setCurrentIndex(panel.sort_combo.findData("score"))
        panel.tabs.setCurrentIndex(0)

        self.assertEqual(panel.tabs.currentIndex(), 0)
        self.assertEqual(panel.search_box.text(), "Tokyo")
        self.assertEqual(panel.sort_combo.currentData(), "score")
        self.assertIn("refresh", events)
        self.assertIn(("search", "Tokyo"), events)
        self.assertTrue(any(event[0] == "sort" for event in events if isinstance(event, tuple)))
        self.assertIn(("tab", 0), events)
        self.assertEqual(panel.country_tree.columnCount(), 5)
        self.assertEqual(panel.favorite_tree.columnCount(), 5)
        panel.close()


if __name__ == "__main__":
    unittest.main()
