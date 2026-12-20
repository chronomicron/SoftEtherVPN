"""Data-only sorting and search rules for the VPN Gate server browser."""

from __future__ import annotations

from catalog import Server


def sort_servers(servers: list[Server], choice: str) -> list[Server]:
    if choice == "ping":
        return sorted(
            servers,
            key=lambda server: (server.ping_ms <= 0, server.ping_ms, -server.speed_bps),
        )
    if choice == "score":
        return sorted(servers, key=lambda server: server.score, reverse=True)
    if choice == "sessions":
        return sorted(servers, key=lambda server: server.sessions)
    return sorted(servers, key=lambda server: server.speed_bps, reverse=True)


def matches_filter(server: Server, query: str) -> bool:
    if not query:
        return True
    content = " ".join(
        (
            server.hostname,
            server.ip,
            server.country,
            server.country_code,
            server.operator,
            server.message,
        )
    )
    return query.casefold() in content.casefold()
