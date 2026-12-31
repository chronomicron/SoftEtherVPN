import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from widgets.connection_prompts import ConnectionPrompts


class VpnLossPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_each_recovery_choice_maps_to_a_stable_action(self):
        parent = QWidget()
        prompts = ConnectionPrompts(parent)

        for label, expected in (
            ("Reconnect VPN", "reconnect"),
            ("Release firewall", "release"),
            ("Keep firewall active", "keep"),
        ):
            def fake_exec(dialog, wanted=label):
                dialog._test_clicked = next(
                    button for button in dialog.buttons() if button.text() == wanted
                )
                return 0

            with (
                patch.object(QMessageBox, "exec", fake_exec),
                patch.object(
                    QMessageBox,
                    "clickedButton",
                    lambda dialog: dialog._test_clicked,
                ),
            ):
                self.assertEqual(prompts.choose_after_vpn_loss_with_firewall(), expected)

        parent.close()


if __name__ == "__main__":
    unittest.main()
