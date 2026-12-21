"""Per-user INI settings access for the Linux GUI preview."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings


class SettingsStore:
    """Small typed wrapper around the app's per-user INI file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._settings = QSettings(str(path), QSettings.Format.IniFormat)
        self._settings.setFallbacksEnabled(False)

    def contains(self, key: str) -> bool:
        return self._settings.contains(key)

    def value(
        self,
        key: str,
        default: Any = None,
        *,
        value_type: type[Any] | None = None,
    ) -> Any:
        if value_type is None:
            return self._settings.value(key, default)
        return self._settings.value(key, default, type=value_type)

    def get_or_create(self, key: str, default: Any) -> Any:
        if self.contains(key):
            return self.value(key, default, value_type=type(default))
        self.set_value(key, default)
        return default

    def set_value(self, key: str, value: Any) -> None:
        self._settings.setValue(key, value)

    def sync(self) -> None:
        self._settings.sync()
