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


def test_japanese_catalog_translates_gui_generated_status_template(tmp_path):
    from pathlib import Path
    import shutil
    import subprocess

    import pytest
    from PySide6.QtCore import QCoreApplication, QTranslator

    lrelease = shutil.which("pyside6-lrelease")
    if lrelease is None:
        pytest.skip("pyside6-lrelease is not available")

    gui_root = Path(__file__).resolve().parents[1]
    source = gui_root / "translations" / "softether_gui_ja_JP.ts"
    compiled = tmp_path / "softether_gui_ja_JP.qm"
    subprocess.run([lrelease, str(source), "-qm", str(compiled)], check=True, capture_output=True, text=True)

    app = QCoreApplication.instance() or QCoreApplication([])
    translator = QTranslator()
    assert translator.load(str(compiled))
    assert app.installTranslator(translator)
    try:
        translated = QCoreApplication.translate("ServerBrowser", "Connection state changed: {0}.")
        assert translated == "接続状態が変わりました: {0}。"
        assert translated.format("Connecting") == "接続状態が変わりました: Connecting。"
    finally:
        app.removeTranslator(translator)
