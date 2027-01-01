"""Server details and action panel."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QPlainTextEdit,
    QVBoxLayout,
)


class ServerDetailsPanel(QFrame):
    favorite_requested = Signal()
    connect_requested = Signal()
    disconnect_requested = Signal()
    reconnect_requested = Signal()
    note_edited = Signal(str)
    label_edited = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("detailsPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        action_heading = QLabel(self.tr("Actions"))
        action_heading.setObjectName("detailsHeading")
        action_heading.setFont(QFont(action_heading.font().family(), 11, QFont.Weight.Bold))
        layout.addWidget(action_heading)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        self.favorite_button = QPushButton(self.tr("Add to favorites"))
        self.favorite_button.setToolTip(self.tr("Save or remove the selected server in your personal favorites."))
        self.favorite_button.setEnabled(False)
        self.favorite_button.clicked.connect(self.favorite_requested)
        action_grid.addWidget(self.favorite_button, 0, 1)
        self.connect_button = QPushButton(self.tr("Connect"))
        self.connect_button.setObjectName("connectButton")
        self.connect_button.setEnabled(False)
        self.connect_button.setToolTip(
            self.tr("Connect to the selected VPN Gate server using anonymous authentication.")
        )
        self.connect_button.clicked.connect(self.connect_requested)
        action_grid.addWidget(self.connect_button, 1, 0)
        self.disconnect_button = QPushButton(self.tr("Disconnect"))
        self.disconnect_button.setEnabled(False)
        self.disconnect_button.setToolTip(self.tr("Disconnect the VPN Gate connection managed by this app."))
        self.disconnect_button.clicked.connect(self.disconnect_requested)
        action_grid.addWidget(self.disconnect_button, 1, 1)
        self.reconnect_button = QPushButton(self.tr("Reconnect"))
        self.reconnect_button.setObjectName("reconnectButton")
        self.reconnect_button.setToolTip(
            self.tr("Clear guarded VPN network state and reconnect while keeping the Sentry firewall active.")
        )
        self.reconnect_button.setEnabled(False)
        self.reconnect_button.setVisible(False)
        self.reconnect_button.clicked.connect(self.reconnect_requested)
        action_grid.addWidget(self.reconnect_button, 2, 0, 1, 2)
        layout.addLayout(action_grid)

        divider = QFrame()
        divider.setObjectName("detailsDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        details_heading = QLabel(self.tr("Server details"))
        details_heading.setObjectName("detailsHeading")
        details_heading.setFont(QFont(details_heading.font().family(), 11, QFont.Weight.Bold))
        layout.addWidget(details_heading)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(5)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail_values: dict[str, QLabel] = {}
        fields = (
            ("country", self.tr("Country")),
            ("server", self.tr("Server")),
            ("ip", self.tr("IP address")),
            ("softether_port", self.tr("SoftEther TCP port")),
            ("sessions", self.tr("Sessions")),
            ("uptime", self.tr("Uptime")),
            ("speed", self.tr("Speed")),
            ("ping", self.tr("Ping")),
            ("score", self.tr("Score")),
            ("catalog", self.tr("Catalog")),
            ("logging", self.tr("Logging")),
            ("operator", self.tr("Operator")),
        )
        for key, descriptor in fields:
            label = QLabel(f"{descriptor}:")
            label.setObjectName("detailsFieldLabel")
            value = QLabel("—")
            value.setObjectName("detailsFieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
            self.detail_values[key] = value
            if key == "ip":
                self.label_editor = QLineEdit()
                self.label_editor.setObjectName("favoriteLabelEditor")
                self.label_editor.setPlaceholderText(self.tr("Kyoto, Shizuoka, or another location"))
                self.label_editor.setToolTip(self.tr("Add a private label to remember where or why you use this server."))
                self.label_editor.setClearButtonEnabled(True)
                self.label_editor.setEnabled(False)
                self.label_editor.textChanged.connect(self.label_edited)
                label = QLabel(self.tr("Your label:"))
                label.setObjectName("detailsFieldLabel")
                form.addRow(label, self.label_editor)
        layout.addLayout(form)
        note_heading = QLabel(self.tr("Your note"))
        note_heading.setObjectName("detailsHeading")
        note_heading.setFont(QFont(note_heading.font().family(), 10, QFont.Weight.Bold))
        layout.addWidget(note_heading)
        self.note_editor = QPlainTextEdit()
        self.note_editor.setObjectName("favoriteNoteEditor")
        self.note_editor.setPlaceholderText(self.tr("Add a nickname, reminder, or other note for this favorite"))
        self.note_editor.setToolTip(self.tr("Save a private note with this favorite. The note stays on this computer."))
        self.note_editor.setFixedHeight(72)
        self.note_editor.setEnabled(False)
        self.note_editor.textChanged.connect(
            lambda: self.note_edited.emit(self.note_editor.toPlainText())
        )
        layout.addWidget(self.note_editor)
        self.note_status = QLabel(self.tr("Save this server as a favorite to add a note."))
        self.note_status.setObjectName("favoriteNoteStatus")
        self.note_status.setWordWrap(True)
        layout.addWidget(self.note_status)
        layout.addStretch(1)

    def set_favorite_note(self, note: str, enabled: bool) -> None:
        blocker = QSignalBlocker(self.note_editor)
        self.note_editor.setPlainText(note)
        self.note_editor.setEnabled(enabled)
        del blocker
        self.note_status.setText(
            self.tr("Saved automatically as you edit.")
            if enabled
            else self.tr("Save this server as a favorite to add a note.")
        )

    def set_favorite_label(self, label: str, enabled: bool) -> None:
        blocker = QSignalBlocker(self.label_editor)
        self.label_editor.setText(label)
        self.label_editor.setEnabled(enabled)
        self.label_editor.setToolTip(
            self.tr("Saved automatically as you edit.")
            if enabled
            else self.tr("Save this server as a favorite to add a label.")
        )
        del blocker

    def set_note_status(self, text: str) -> None:
        self.note_status.setText(text)


__all__ = ["ServerDetailsPanel"]
