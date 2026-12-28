import unittest

from catalog import Server
from catalog_view import matches_filter, sort_servers


def server(
    hostname: str,
    *,
    speed: int = 0,
    ping: int = 0,
    score: int = 0,
    sessions: int = 0,
    country: str = "Japan",
    operator: str = "",
) -> Server:
    return Server(
        hostname=hostname,
        ip=f"203.0.113.{len(hostname)}",
        country=country,
        country_code="JP",
        speed_bps=speed,
        ping_ms=ping,
        score=score,
        sessions=sessions,
        operator=operator,
    )


class CatalogViewTests(unittest.TestCase):
    def setUp(self):
        self.servers = [
            server("slow", speed=10, ping=80, score=100, sessions=7),
            server("fast", speed=30, ping=20, score=300, sessions=2),
            server("unknown", speed=20, ping=0, score=200, sessions=4),
        ]

    def test_sorts_by_speed_descending_by_default(self):
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "speed")],
            ["fast", "unknown", "slow"],
        )

    def test_sorts_by_ping_with_unknown_values_last(self):
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "ping")],
            ["fast", "slow", "unknown"],
        )

    def test_sort_direction_reverses_speed_sessions_and_ping(self):
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "speed", descending=False)],
            ["slow", "unknown", "fast"],
        )
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "sessions", descending=True)],
            ["slow", "unknown", "fast"],
        )
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "ping", descending=True)],
            ["slow", "fast", "unknown"],
        )

    def test_sorts_score_descending_and_sessions_ascending(self):
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "score")],
            ["fast", "unknown", "slow"],
        )
        self.assertEqual(
            [item.hostname for item in sort_servers(self.servers, "sessions")],
            ["fast", "unknown", "slow"],
        )

    def test_matches_case_insensitively_across_server_fields(self):
        item = server("relay", operator="Tokyo Radio Network")
        self.assertTrue(matches_filter(item, "TOKYO RADIO"))
        self.assertTrue(matches_filter(item, "203.0.113"))
        self.assertFalse(matches_filter(item, "france"))
        self.assertTrue(matches_filter(item, ""))


if __name__ == "__main__":
    unittest.main()
