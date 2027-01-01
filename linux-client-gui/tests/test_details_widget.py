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
        panel.reconnect_requested.connect(lambda: actions.append("reconnect"))

        panel.favorite_button.setEnabled(True)
        panel.connect_button.setEnabled(True)
        panel.disconnect_button.setEnabled(True)
        panel.favorite_button.click()
        panel.connect_button.click()
        panel.disconnect_button.click()
        panel.reconnect_button.setEnabled(True)
        panel.reconnect_button.click()

        self.assertEqual(actions, ["favorite", "connect", "disconnect", "reconnect"])
        self.assertTrue(panel.favorite_button.toolTip())
        self.assertTrue(panel.connect_button.toolTip())
        self.assertTrue(panel.disconnect_button.toolTip())
        self.assertTrue(panel.reconnect_button.toolTip())
        self.assertTrue(panel.label_editor.toolTip())
        self.assertTrue(panel.note_editor.toolTip())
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

    def test_favorite_note_editor_is_enabled_only_for_favorites(self):
        panel = ServerDetailsPanel()
        notes = []
        labels = []
        panel.note_edited.connect(notes.append)
        panel.label_edited.connect(labels.append)

        self.assertFalse(panel.note_editor.isEnabled())
        self.assertFalse(panel.label_editor.isEnabled())
        panel.set_favorite_note("Saved reminder", True)
        panel.set_favorite_label("Kyoto", True)
        self.assertTrue(panel.note_editor.isEnabled())
        self.assertTrue(panel.label_editor.isEnabled())
        self.assertEqual(panel.note_editor.toPlainText(), "Saved reminder")
        self.assertEqual(panel.label_editor.text(), "Kyoto")
        self.assertEqual(notes, [])
        self.assertEqual(labels, [])

        panel.note_editor.setPlainText("Try this relay for radio")
        panel.label_editor.setText("Shizuoka")
        self.assertEqual(notes, ["Try this relay for radio"])
        self.assertEqual(labels, ["Shizuoka"])

        panel.set_favorite_note("", False)
        panel.set_favorite_label("", False)
        self.assertFalse(panel.note_editor.isEnabled())
        self.assertFalse(panel.label_editor.isEnabled())
        panel.close()


if __name__ == "__main__":
    unittest.main()
