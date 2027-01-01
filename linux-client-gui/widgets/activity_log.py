"""Activity log panel widget and its user-action signals."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout


class ActivityLogPanel(QFrame):
    clear_requested = Signal()
    debug_toggled = Signal(bool)

    def __init__(self, debug_enabled: bool, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("logPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        heading_row = QHBoxLayout()
        heading = QLabel(self.tr("Activity log"))
        heading.setFont(QFont(heading.font().family(), 10, QFont.Weight.Bold))
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        self.clear_button = QPushButton(self.tr("Clear"))
        self.clear_button.setToolTip(self.tr("Clear the visible activity log. Saved log history is not deleted."))
        self.clear_button.clicked.connect(self.clear_requested)
        heading_row.addWidget(self.clear_button)
        self.debug_button = QPushButton()
        self.debug_button.setObjectName("debugToggle")
        self.debug_button.setCheckable(True)
        self.debug_button.setToolTip(self.tr("Show detailed GUI, Sentry, and SoftEther diagnostics in the activity log."))
        self.debug_button.setChecked(debug_enabled)
        self.debug_button.toggled.connect(self.debug_toggled)
        heading_row.addWidget(self.debug_button)
        layout.addLayout(heading_row)

        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("activityLog")
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(500)
        self.log_output.setPlaceholderText(
            self.tr("Application and connection messages will appear here.")
        )
        layout.addWidget(self.log_output)
        self.setMinimumHeight(125)


__all__ = ["ActivityLogPanel"]
