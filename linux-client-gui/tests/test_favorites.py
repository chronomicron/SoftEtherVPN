from dataclasses import replace

from catalog import Server
from favorites import FavoritesModel
from storage import CatalogStorage


def server(hostname: str, ip: str, *, speed_bps: int = 0) -> Server:
    return Server(
        hostname=hostname,
        ip=ip,
        country="Japan",
        country_code="JP",
        speed_bps=speed_bps,
    )


def test_toggle_adds_and_removes_favorite_persistently(tmp_path):
    storage = CatalogStorage(tmp_path)
    favorites = FavoritesModel(storage)
    entry = server("relay.example", "203.0.113.10")

    assert favorites.toggle(entry) is True
    favorites.save()
    reopened = FavoritesModel(storage)
    assert reopened.contains(entry.key)

    assert reopened.toggle(entry) is False
    reopened.save()
    assert FavoritesModel(storage).servers({}) == []


def test_favorite_missing_from_refreshed_catalog_remains_saved(tmp_path):
    storage = CatalogStorage(tmp_path)
    favorite = server("often-used.example", "203.0.113.20", speed_bps=100)
    favorites = FavoritesModel(storage)
    favorites.toggle(favorite)
    favorites.save()

    # A successful refresh with no matching row must not prune this favorite.
    favorites.refresh_snapshots([])
    favorites.save()

    reopened = FavoritesModel(storage)
    assert len(reopened) == 1
    assert reopened.servers({}) == [favorite]


def test_refresh_updates_listed_snapshot_and_keeps_unlisted_favorite(tmp_path):
    storage = CatalogStorage(tmp_path)
    listed = server("listed.example", "203.0.113.30", speed_bps=100)
    missing = server("missing.example", "203.0.113.40", speed_bps=200)
    favorites = FavoritesModel(storage)
    favorites.toggle(listed)
    favorites.toggle(missing)
    favorites.set_note(listed.key, "Mainly use this one for Japanese radio.")
    favorites.set_note(missing.key, "Backup relay to try when the first is busy.")
    favorites.set_label(listed.key, "Shizuoka")
    favorites.set_label(missing.key, "Kyoto")

    updated_listed = replace(listed, speed_bps=999)
    favorites.refresh_snapshots([updated_listed])
    favorites.save()

    reopened = FavoritesModel(storage)
    resolved = reopened.servers({updated_listed.key: updated_listed})
    assert resolved == [updated_listed, missing]
    assert len(reopened) == 2
    assert reopened.note(listed.key) == "Mainly use this one for Japanese radio."
    assert reopened.note(missing.key) == "Backup relay to try when the first is busy."
    assert reopened.label(listed.key) == "Shizuoka"
    assert reopened.label(missing.key) == "Kyoto"
    assert reopened.display_label(listed.key) == "Shizuoka"
    assert reopened.display_label(missing.key) == "Kyoto"


def test_favorite_note_first_line_is_display_label_when_short_label_is_empty(tmp_path):
    favorites = FavoritesModel(CatalogStorage(tmp_path))
    entry = server("radio.example", "203.0.113.50")
    favorites.toggle(entry)
    favorites.set_note(entry.key, "Ishikawa\nListen to the evening program")

    assert favorites.display_label(entry.key) == "Ishikawa"

    favorites.set_label(entry.key, "Kyoto")
    assert favorites.display_label(entry.key) == "Kyoto"
