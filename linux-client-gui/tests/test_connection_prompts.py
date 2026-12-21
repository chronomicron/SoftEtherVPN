import unittest
from unittest.mock import ANY, MagicMock, patch

from catalog import Server
from widgets.connection_prompts import ConnectionPrompts


class ConnectionPromptTests(unittest.TestCase):
    def test_action_in_progress_uses_a_distinct_information_dialog(self):
        with patch("widgets.connection_prompts.QMessageBox.information") as information:
            ConnectionPrompts(object()).show_action_in_progress("Wait for the current action.")

        information.assert_called_once_with(
            ANY,
            "SoftEther action already running",
            "Wait for the current action.",
        )

    def test_certificate_review_returns_approved_fingerprint_and_port(self):
        server = Server("relay", "203.0.113.10", "Japan", "JP")
        dialog = MagicMock()
        trust_button = object()
        cancel_button = object()
        dialog.addButton.side_effect = [trust_button, cancel_button]
        dialog.clickedButton.return_value = trust_button

        with patch("widgets.connection_prompts.QMessageBox", return_value=dialog):
            accepted, fingerprint, port = ConnectionPrompts(object()).review_certificate(
                server,
                {
                    "code": "server_certificate_confirmation_required",
                    "certificate_sha256": "aabbcc",
                    "port": 443,
                },
            )

        self.assertTrue(accepted)
        self.assertEqual(fingerprint, "aabbcc")
        self.assertEqual(port, 443)
        self.assertIn("AA:BB:CC", dialog.setInformativeText.call_args.args[0])

    def test_certificate_review_rejects_cancel_or_invalid_port(self):
        server = Server("relay", "203.0.113.10", "Japan", "JP")
        dialog = MagicMock()
        trust_button = object()
        dialog.addButton.side_effect = [trust_button, object()]
        dialog.clickedButton.return_value = object()

        with patch("widgets.connection_prompts.QMessageBox", return_value=dialog):
            accepted, _, _ = ConnectionPrompts(object()).review_certificate(
                server,
                {
                    "code": "server_certificate_confirmation_required",
                    "certificate_sha256": "aabbcc",
                    "port": 70000,
                },
            )

        self.assertFalse(accepted)


if __name__ == "__main__":
    unittest.main()
