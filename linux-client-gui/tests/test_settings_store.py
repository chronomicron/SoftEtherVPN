from settings_store import SettingsStore


def test_get_or_create_persists_defaults_with_expected_types(tmp_path):
    path = tmp_path / "config" / "settings.ini"
    store = SettingsStore(path)

    assert store.get_or_create("catalog/refresh_on_startup", True) is True
    assert store.get_or_create("catalog/url", "https://example.test/feed") == (
        "https://example.test/feed"
    )
    store.sync()

    reopened = SettingsStore(path)
    assert reopened.value("catalog/refresh_on_startup", False, value_type=bool) is True
    assert reopened.value("catalog/url", "", value_type=str) == (
        "https://example.test/feed"
    )


def test_existing_value_is_read_without_replacing_it(tmp_path):
    path = tmp_path / "settings.ini"
    store = SettingsStore(path)
    store.set_value("logging/debug_enabled", True)
    store.sync()

    reopened = SettingsStore(path)
    assert reopened.get_or_create("logging/debug_enabled", False) is True
    assert reopened.value("logging/debug_enabled", False, value_type=bool) is True


def test_separate_ini_files_do_not_share_values(tmp_path):
    first = SettingsStore(tmp_path / "first" / "settings.ini")
    second = SettingsStore(tmp_path / "second" / "settings.ini")
    first.set_value("catalog/url", "https://example.test/first")
    first.sync()

    assert second.get_or_create("catalog/url", "default-url") == "default-url"
    assert not second.contains("unrelated/key")
