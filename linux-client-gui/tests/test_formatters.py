import unittest

from formatters import (
    format_number,
    format_speed,
    format_timestamp,
    format_uptime,
    format_vpn_status_detail,
)


class FormatterTests(unittest.TestCase):
    def test_format_uptime(self) -> None:
        self.assertEqual(format_uptime(0), "—")
        self.assertEqual(format_uptime(-1), "—")
        self.assertEqual(format_uptime(59_999), "<1m")
        self.assertEqual(format_uptime(125_000), "2m")
        self.assertEqual(format_uptime(3_661_000), "1h 1m")
        self.assertEqual(format_uptime(90_000_000), "1d 1h")

    def test_format_speed(self) -> None:
        self.assertEqual(format_speed(0), "—")
        self.assertEqual(format_speed(-50), "—")
        self.assertEqual(format_speed(12_345_678), "12.3 Mb/s")

    def test_format_number(self) -> None:
        self.assertEqual(format_number(0), "—")
        self.assertEqual(format_number(-1), "—")
        self.assertEqual(format_number(123_456), "123,456")

    def test_format_timestamp_empty_and_invalid(self) -> None:
        self.assertEqual(format_timestamp(None), "Never")
        self.assertEqual(format_timestamp(""), "Never")
        self.assertEqual(format_timestamp("not-a-timestamp"), "not-a-timestamp")

    def test_format_timestamp_valid(self) -> None:
        result = format_timestamp("2026-12-20T12:34:56+00:00")
        self.assertRegex(result, r"^2026-12-20 \d{2}:\d{2}:\d{2} .+$")

    def test_vpn_status_detail_distinguishes_address_failure_and_unverified_routes(self) -> None:
        active = format_vpn_status_detail(
            "SoftEther session connected.", "active", "renamed_vpn0", "10.2.3.4/16"
        )
        failed = format_vpn_status_detail(
            "SoftEther session connected.", "failed", dhcp_detail="No matching adapter."
        )
        preview = format_vpn_status_detail(
            "SoftEther session connected.",
            "not_managed",
            dhcp_detail="DHCP is not managed by this Sentry process.",
        )

        self.assertIn("10.2.3.4/16 on renamed_vpn0", active)
        self.assertIn("IPv4 routes are not verified", active)
        self.assertIn("Tunnel or network setup failed: No matching adapter.", failed)
        self.assertIn("DHCP is not managed", preview)
        for detail in (active, failed, preview):
            self.assertIn("not firewall protection or a kill switch", detail)


if __name__ == "__main__":
    unittest.main()
