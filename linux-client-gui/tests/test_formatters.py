import unittest

from formatters import (
    format_number,
    format_speed,
    format_timestamp,
    format_tray_status,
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
        self.assertIn("No Sentry firewall is active", active)
        self.assertIn("No Sentry firewall is active", preview)

        protected = format_vpn_status_detail(
            "SoftEther session connected.",
            "active",
            "vpn_vpngate",
            "10.2.3.4/16",
            route_status="active",
            dns_status="active",
            firewall_status="active",
        )
        self.assertIn("connected-state firewall is active", protected)
        self.assertIn("boot-time lockdown is not managed", protected)

    def test_tray_status_keeps_firewall_state_separate_from_vpn_state(self) -> None:
        status = format_tray_status(
            "connected", "219.100.37.104", "active", "active", "not_managed"
        )

        self.assertEqual(
            status,
            "VPN Connected · 219.100.37.104 · IPv4 routed · DNS configured · Firewall not managed",
        )
        self.assertNotIn("protected", status.casefold())

    def test_tray_status_does_not_infer_route_or_firewall_from_connected_session(self) -> None:
        status = format_tray_status("connected", "219.100.37.104")

        self.assertIn("VPN Connected", status)
        self.assertIn("IPv4 route unknown", status)
        self.assertIn("DNS unknown", status)
        self.assertIn("Firewall not managed", status)


if __name__ == "__main__":
    unittest.main()
