"""Per-user persistence helpers for the VPN Gate catalog and favorites."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any
from collections.abc import Iterable

from catalog import Server


class CatalogStorage:
    """Read and write the GUI's cache and favorite snapshots."""

    def __init__(self, data_dir: Path) -> None:
        self.cache_path = data_dir / "vpngate-catalog.json"
        self.favorites_path = data_dir / "favorites.json"

    def load_favorites(self) -> dict[str, dict[str, Any]]:
        try:
            value = json.loads(self.favorites_path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return {
                    str(key): snapshot
                    for key, snapshot in value.items()
                    if isinstance(snapshot, dict)
                }
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def save_favorites(self, favorites: dict[str, dict[str, Any]]) -> None:
        self.favorites_path.write_text(
            json.dumps(favorites, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def load_catalog(self) -> tuple[dict[str, Server], str | None]:
        try:
            value = json.loads(self.cache_path.read_text(encoding="utf-8"))
            raw_servers = value.get("servers", [])
            fetched_at = value.get("fetched_at")
            servers = {
                server.key: server
                for raw in raw_servers
                if isinstance(raw, dict) and (server := Server.from_dict(raw)) is not None
            }
            return servers, fetched_at
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            return {}, None

    def save_catalog(self, servers: Iterable[Server], fetched_at: str | None) -> None:
        payload = {
            "fetched_at": fetched_at,
            "servers": [asdict(server) for server in servers],
        }
        self.cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
