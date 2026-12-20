import tempfile
import unittest
from pathlib import Path

from catalog import Server
from storage import CatalogStorage


class CatalogStorageTests(unittest.TestCase):
    def test_round_trips_catalog_and_favorites(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = CatalogStorage(Path(directory))
            server = Server(
                hostname="relay.example",
                ip="203.0.113.10",
                country="Japan",
                country_code="JP",
                sessions=4,
                softether_tcp_port=443,
            )

            storage.save_catalog([server], "2026-12-20T12:00:00+00:00")
            storage.save_favorites({server.key: {"hostname": server.hostname, "ip": server.ip}})

            loaded_servers, fetched_at = storage.load_catalog()
            self.assertEqual(loaded_servers, {server.key: server})
            self.assertEqual(fetched_at, "2026-12-20T12:00:00+00:00")
            self.assertEqual(
                storage.load_favorites(),
                {server.key: {"hostname": server.hostname, "ip": server.ip}},
            )

    def test_missing_or_malformed_files_load_as_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = CatalogStorage(Path(directory))
            self.assertEqual(storage.load_catalog(), ({}, None))
            self.assertEqual(storage.load_favorites(), {})

            storage.cache_path.write_text("not json", encoding="utf-8")
            storage.favorites_path.write_text("not json", encoding="utf-8")
            self.assertEqual(storage.load_catalog(), ({}, None))
            self.assertEqual(storage.load_favorites(), {})


if __name__ == "__main__":
    unittest.main()
