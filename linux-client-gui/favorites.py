"""Favorite server snapshots and catalog reconciliation."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from collections.abc import Iterable

from catalog import Server
from storage import CatalogStorage


class FavoritesModel:
    """Keep saved favorites available when they disappear from the live catalog."""

    def __init__(self, storage: CatalogStorage) -> None:
        self._storage = storage
        self._snapshots = storage.load_favorites()

    def __len__(self) -> int:
        return len(self._snapshots)

    def contains(self, server_key: str) -> bool:
        return server_key in self._snapshots

    def snapshot(self, server_key: str) -> dict[str, Any] | None:
        return self._snapshots.get(server_key)

    def note(self, server_key: str) -> str:
        snapshot = self._snapshots.get(server_key, {})
        value = snapshot.get("note", "")
        return value if isinstance(value, str) else ""

    def set_note(self, server_key: str, note: str) -> bool:
        snapshot = self._snapshots.get(server_key)
        if snapshot is None:
            return False
        updated = dict(snapshot)
        updated["note"] = note
        self._snapshots[server_key] = updated
        return True

    def label(self, server_key: str) -> str:
        snapshot = self._snapshots.get(server_key, {})
        value = snapshot.get("label", "")
        return value if isinstance(value, str) else ""

    def display_label(self, server_key: str) -> str:
        """Prefer the short label, then fall back to the first nonempty note line."""
        label = self.label(server_key).strip()
        if label:
            return label
        note = self.note(server_key)
        return next((line.strip() for line in note.splitlines() if line.strip()), "")

    def set_label(self, server_key: str, label: str) -> bool:
        snapshot = self._snapshots.get(server_key)
        if snapshot is None:
            return False
        updated = dict(snapshot)
        updated["label"] = label
        self._snapshots[server_key] = updated
        return True

    def toggle(self, server: Server) -> bool:
        """Toggle a server favorite and return True if it is now saved."""
        if server.key in self._snapshots:
            del self._snapshots[server.key]
            return False
        self._snapshots[server.key] = asdict(server)
        return True

    def refresh_snapshots(self, servers: Iterable[Server]) -> None:
        """Update snapshots for listed favorites without dropping missing ones."""
        for server in servers:
            if server.key in self._snapshots:
                note = self.note(server.key)
                label = self.label(server.key)
                snapshot = asdict(server)
                snapshot["note"] = note
                snapshot["label"] = label
                self._snapshots[server.key] = snapshot

    def resolve(self, server_key: str, catalog: dict[str, Server]) -> Server | None:
        current = catalog.get(server_key)
        if current is not None:
            return current
        snapshot = self._snapshots.get(server_key)
        return Server.from_dict(snapshot) if snapshot is not None else None

    def servers(self, catalog: dict[str, Server]) -> list[Server]:
        """Return favorites in saved order, using current catalog details when listed."""
        favorites: list[Server] = []
        for key in self._snapshots:
            server = self.resolve(key, catalog)
            if server is not None:
                favorites.append(server)
        return favorites

    def save(self) -> None:
        self._storage.save_favorites(self._snapshots)
