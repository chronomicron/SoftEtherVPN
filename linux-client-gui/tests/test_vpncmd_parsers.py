from pathlib import Path
import unittest

from sentry.vpncmd_parsers import (
    certificate_was_rejected,
    connection_text_state,
    vpncmd_has_table_value,
)


FIXTURES = Path(__file__).parent / "fixtures" / "vpncmd"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class VpncmdParserTests(unittest.TestCase):
    def test_parses_real_connected_and_disconnected_status_excerpts(self):
        self.assertEqual(connection_text_state(fixture("account_status_connected.txt")), "connected")
        self.assertEqual(
            connection_text_state(fixture("account_status_disconnected.txt")), "disconnected"
        )

    def test_matches_adapter_and_account_names_in_vpncmd_tables(self):
        nic_list = fixture("nic_list_enabled.txt")
        account_list = fixture("account_list_offline.txt")

        self.assertTrue(vpncmd_has_table_value(nic_list, "Virtual Network Adapter Name", "jp_adapter"))
        self.assertTrue(vpncmd_has_table_value(account_list, "VPN Connection Setting Name", "jp_laund"))
        self.assertFalse(vpncmd_has_table_value(account_list, "VPN Connection Setting Name", "laund"))

    def test_reports_connecting_and_unknown_status(self):
        self.assertEqual(connection_text_state("Session Status | Trying to Connect"), "connecting")
        self.assertEqual(connection_text_state("status output changed"), "unknown")

    def test_detects_certificate_rejection_text(self):
        self.assertTrue(certificate_was_rejected("The server certificate is not trusted."))
        self.assertFalse(certificate_was_rejected("The VPN account is not connected."))


if __name__ == "__main__":
    unittest.main()
