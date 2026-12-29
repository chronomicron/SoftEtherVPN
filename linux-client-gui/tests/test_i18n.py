from PySide6.QtCore import QSettings

from i18n import LANGUAGES, locale_for_language, selected_language


def test_language_menu_has_supported_choices():
    assert set(LANGUAGES) == {"system", "en", "fr", "ja"}


def test_explicit_language_maps_to_qt_catalog_locale():
    assert locale_for_language("en") is None
    assert locale_for_language("fr") == "fr_FR"
    assert locale_for_language("ja") == "ja_JP"


def test_unknown_language_does_not_select_a_catalog():
    assert locale_for_language("de") is None


def test_selected_language_persists_in_settings_ini(tmp_path):
    path = tmp_path / "SoftEtherVPN" / "LinuxClientGuiPreview" / "settings.ini"
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("ui/language", "ja")
    settings.sync()

    assert selected_language(path) == "ja"
    reopened = QSettings(str(path), QSettings.Format.IniFormat)
    assert reopened.value("ui/language") == "ja"
