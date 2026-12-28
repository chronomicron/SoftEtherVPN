from pathlib import Path
import unittest

from sentry.vpncmd_parsers import (
    certificate_was_rejected,
    connection_text_state,
    vpncmd_active_account_names,
    vpncmd_has_table_value,
    vpncmd_nic_mac,
    vpncmd_server_ipv4,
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

    def test_lists_all_active_profiles_from_account_list(self):
        output = (
            "VPN Connection Setting Name |lab-test\nStatus |Connected\n"
            "VPN Connection Setting Name |lab-ipv6\nStatus |Offline\n"
            "VPN Connection Setting Name |other\nStatus |Retrying\n"
        )

        self.assertEqual(vpncmd_active_account_names(output), ("lab-test", "other"))

    def test_reports_connecting_and_unknown_status(self):
        self.assertEqual(connection_text_state("Session Status | Trying to Connect"), "connecting")
        self.assertEqual(connection_text_state("status output changed"), "unknown")

    def test_detects_certificate_rejection_text(self):
        self.assertTrue(certificate_was_rejected("The server certificate is not trusted."))
        self.assertFalse(certificate_was_rejected("The VPN account is not connected."))

    def test_extracts_valid_connected_server_ipv4(self):
        output = "Server Name | 219.100.37.104\nPort Number | TCP Port 443\n"
        self.assertEqual(vpncmd_server_ipv4(output), "219.100.37.104")

    def test_rejects_ambiguous_or_invalid_connected_server_address(self):
        self.assertIsNone(vpncmd_server_ipv4("Server Name | relay.example\n"))
        self.assertIsNone(vpncmd_server_ipv4("Server Name | 999.100.37.104\n"))
        self.assertIsNone(
            vpncmd_server_ipv4(
                "Server Name | 219.100.37.104\nServer Name | 219.100.37.105\n"
            )
        )

    def test_parses_mac_only_from_matching_nic_get_setting_result(self):
        output = "Device Name | VPNGate\nMAC Address | 5E:10:64:E0:57:57\n"

        assert vpncmd_nic_mac(output, "VPNGate") == bytes.fromhex("5e1064e05757")
        assert vpncmd_nic_mac(output, "jp_adapter") is None

    def test_rejects_ambiguous_or_invalid_nic_mac_fields(self):
        assert vpncmd_nic_mac(
            "Device Name | VPNGate\nMAC Address | 00:00:00:00:00:00\n", "VPNGate"
        ) is None
        assert vpncmd_nic_mac(
            "Device Name | VPNGate\nMAC Address | 01:00:5e:00:00:01\n", "VPNGate"
        ) is None
        assert vpncmd_nic_mac(
            "Device Name | VPNGate\nMAC Address | 5e:10:64:e0:57:57\n"
            "MAC Address | 5e:10:64:e0:57:58\n",
            "VPNGate",
        ) is None


if __name__ == "__main__":
    unittest.main()
