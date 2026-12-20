import unittest
from pathlib import Path

from catalog import Server, parse_vpngate_csv, parse_vpngate_softether_ports

FIXTURE_DIR = Path(__file__).parent / "fixtures"


class CatalogParserTests(unittest.TestCase):
    def test_parses_vpngate_csv_preamble_and_quoted_fields(self):
        csv_text = '''VPN Gate Public VPN Relay Servers List\n#HostName,IP,Score,Ping,Speed,CountryLong,CountryShort,NumVpnSessions,Uptime,TotalUsers,TotalTraffic,LogType,Operator,Message,SETcpPort\nrelay.example,203.0.113.10,1000,25,20000000,Japan,JP,3,3600000,25,1000,2,operator,"hello, world",443\n'''

        servers = parse_vpngate_csv(csv_text)

        self.assertEqual(len(servers), 1)
        server = servers[0]
        self.assertIsInstance(server, Server)
        self.assertEqual(server.hostname, "relay.example")
        self.assertEqual(server.ip, "203.0.113.10")
        self.assertEqual(server.country, "Japan")
        self.assertEqual(server.country_code, "JP")
        self.assertEqual(server.sessions, 3)
        self.assertEqual(server.softether_tcp_port, 443)
        self.assertEqual(server.message, "hello, world")

    def test_rejects_csv_without_expected_header(self):
        with self.assertRaisesRegex(ValueError, "expected VPN Gate CSV header"):
            parse_vpngate_csv("not a VPN Gate catalog\n")

    def test_rejects_header_without_usable_servers(self):
        with self.assertRaisesRegex(ValueError, "no usable server entries"):
            parse_vpngate_csv("#HostName,IP,CountryLong,CountryShort\n")

    def test_parses_softether_tcp_port_from_html_table(self):
        html = """<table><tr><th>IP</th><th>Protocols</th><th>Port</th></tr>
        <tr><td>203.0.113.10</td><td>SSL-VPN</td><td>TCP: 1279</td></tr></table>"""

        self.assertEqual(parse_vpngate_softether_ports(html), {"203.0.113.10": 1279})

    def test_ignores_invalid_ip_and_port_values(self):
        html = """<table>
        <tr><td>999.1.1.1</td><td>SSL-VPN</td><td>TCP: 443</td></tr>
        <tr><td>203.0.113.11</td><td>SSL-VPN</td><td>TCP: 70000</td></tr>
        </table>"""

        self.assertEqual(parse_vpngate_softether_ports(html), {})

    def test_parses_captured_vpngate_table_excerpt(self):
        html = (FIXTURE_DIR / "vpngate" / "servers_table_excerpt.html").read_text(
            encoding="utf-8"
        )

        self.assertEqual(parse_vpngate_softether_ports(html), {"219.100.37.224": 443})


if __name__ == "__main__":
    unittest.main()
