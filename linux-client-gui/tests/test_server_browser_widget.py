import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from catalog import Server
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
        panel.sort_changed.connect(lambda index, descending: events.append(("sort", index, descending)))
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
        self.assertEqual(panel.country_tree.columnCount(), 7)
        self.assertEqual(panel.favorite_tree.columnCount(), 7)
        self.assertTrue(panel.refresh_button.toolTip())
        self.assertTrue(panel.search_box.toolTip())
        self.assertTrue(panel.sort_combo.toolTip())
        self.assertTrue(panel.sort_direction_button.toolTip())
        self.assertTrue(panel.tabs.tabToolTip(0))
        self.assertTrue(panel.tabs.tabToolTip(1))
        self.assertTrue(panel.country_tree.headerItem().toolTip(0))
        self.assertIn("background-color: #172638", panel.favorite_tree.styleSheet())
        self.assertIn("color: #e2eaf3", panel.favorite_tree.styleSheet())
        panel.close()

    def test_sort_direction_toggle_and_reselecting_active_sort_reverse_order(self):
        panel = ServerBrowserPanel(sort_order="ping")
        changes = []
        panel.sort_changed.connect(lambda index, descending: changes.append((index, descending)))

        self.assertFalse(panel.sort_descending)
        self.assertEqual(panel.sort_direction_button.text(), "Ascending ↑")
        panel.sort_direction_button.click()
        self.assertTrue(panel.sort_descending)
        self.assertEqual(panel.sort_direction_button.text(), "Descending ↓")

        index = panel.sort_combo.currentIndex()
        panel.sort_combo.choice_at_popup_open = panel.sort_combo.currentData()
        panel.sort_combo.activated.emit(index)
        self.assertFalse(panel.sort_descending)
        self.assertEqual(changes[-1], (index, False))
        panel.close()

    def test_populates_country_tree_and_shows_empty_filter_state(self):
        panel = ServerBrowserPanel(sort_order="speed")
        servers = [
            Server("jp-fast", "203.0.113.10", "Japan", "JP", speed_bps=200, sessions=2),
            Server("us-relay", "203.0.113.20", "United States", "US", speed_bps=100),
        ]

        panel.populate_tree(panel.country_tree, servers, "Japan", favorites_view=False)

        self.assertEqual(panel.country_tree.topLevelItemCount(), 1)
        country = panel.country_tree.topLevelItem(0)
        self.assertIn("Japan (JP)", country.text(0))
        self.assertEqual(country.childCount(), 1)
        self.assertEqual(country.child(0).text(0), "jp-fast")
        self.assertTrue(country.isExpanded())

        panel.populate_tree(panel.country_tree, servers, "unmatched", favorites_view=False)
        self.assertEqual(panel.country_tree.topLevelItemCount(), 1)
        self.assertEqual(panel.country_tree.topLevelItem(0).text(0), "No servers match this filter.")
        panel.close()

    def test_favorites_tree_marks_catalog_presence_and_saved_missing_entries(self):
        panel = ServerBrowserPanel()
        listed = Server("listed", "203.0.113.10", "Japan", "JP")
        missing = Server("missing", "203.0.113.20", "Japan", "JP")

        panel.populate_tree(
            panel.favorite_tree,
            [listed, missing],
            "",
            favorites_view=True,
            listed_server_keys={listed.key},
            active_server_ip=missing.ip,
            favorite_labels={listed.key: "Shizuoka", missing.key: "Kyoto"},
        )

        country = panel.favorite_tree.topLevelItem(0)
        listed_row = country.child(0)
        missing_row = country.child(1)
        self.assertEqual(listed_row.text(0), "✓  listed")
        self.assertEqual(missing_row.text(0), "● CONNECTED · ○  missing")
        self.assertEqual(listed_row.text(1), listed.ip)
        self.assertEqual(listed_row.text(2), "Shizuoka")
        self.assertEqual(missing_row.text(1), missing.ip)
        self.assertEqual(missing_row.text(2), "Kyoto")
        self.assertEqual(listed_row.foreground(0).color().name(), "#62d98c")
        self.assertEqual(missing_row.foreground(0).color().name(), "#7cc7ff")
        self.assertIn("Found in the latest server list", listed_row.toolTip(0))
        self.assertIn("Not in the latest server list", missing_row.toolTip(0))
        self.assertIn("Currently connected to this server", missing_row.toolTip(0))
        panel.close()


if __name__ == "__main__":
    unittest.main()
