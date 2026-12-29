"""Qt translation-catalog discovery for the GUI preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLocale, QSettings, QStandardPaths, QTranslator
from PySide6.QtWidgets import QApplication


LANGUAGES = {
    "system": "Use system language",
    "en": "English",
    "fr": "Français",
    "ja": "日本語",
}


def settings_path() -> Path:
    config_location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppConfigLocation
    )
    config_dir = (
        Path(config_location)
        if config_location
        else Path.home() / ".config" / "softether-client-gui-preview"
    )
    return config_dir / "settings.ini"


def selected_language(path: Path) -> str:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setFallbacksEnabled(False)
    selected = str(settings.value("ui/language", "system")).strip().lower()
    return selected if selected in LANGUAGES else "system"


def locale_for_language(language: str) -> str | None:
    if language == "system":
        system_locale = QLocale.system().name()
        language = system_locale.split("_", maxsplit=1)[0].lower()
    return {"fr": "fr_FR", "ja": "ja_JP"}.get(language)


def install_translator(app: QApplication, path: Path) -> QTranslator | None:
    locale = locale_for_language(selected_language(path))
    if locale is None:
        return None
    catalog = Path(__file__).parent / "translations" / f"softether_gui_{locale}.qm"
    translator = QTranslator(app)
    if not translator.load(str(catalog)):
        return None
    app.installTranslator(translator)
    return translator

