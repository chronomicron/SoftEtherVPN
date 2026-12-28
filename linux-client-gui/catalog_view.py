"""Data-only sorting and search rules for the VPN Gate server browser."""

from __future__ import annotations

from operator import attrgetter

from catalog import Server


def sort_servers(
    servers: list[Server], choice: str, descending: bool | None = None
) -> list[Server]:
    if descending is None:
        descending = choice in {"speed", "score"}
    if choice == "ping":
        return sorted(
            servers,
            key=lambda server: (
                server.ping_ms <= 0,
                -server.ping_ms if descending else server.ping_ms,
                -server.speed_bps,
            ),
        )
    attribute = {"score": "score", "sessions": "sessions"}.get(choice, "speed_bps")
    return sorted(servers, key=attrgetter(attribute), reverse=descending)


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
