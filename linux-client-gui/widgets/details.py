"""Server details and action panel."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFormLayout, QFrame, QGridLayout, QLabel, QPushButton, QVBoxLayout


class ServerDetailsPanel(QFrame):
    favorite_requested = Signal()
    connect_requested = Signal()
    disconnect_requested = Signal()

    FIELDS = (
        ("country", "Country"),
        ("server", "Server"),
        ("ip", "IP address"),
        ("softether_port", "SoftEther TCP port"),
        ("sessions", "Sessions"),
        ("uptime", "Uptime"),
        ("speed", "Speed"),
        ("ping", "Ping"),
        ("score", "Score"),
        ("catalog", "Catalog"),
        ("logging", "Logging"),
        ("operator", "Operator"),
    )

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("detailsPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        action_heading = QLabel("Actions")
        action_heading.setObjectName("detailsHeading")
        action_heading.setFont(QFont(action_heading.font().family(), 11, QFont.Weight.Bold))
        layout.addWidget(action_heading)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        self.favorite_button = QPushButton("Add to favorites")
        self.favorite_button.setEnabled(False)
        self.favorite_button.clicked.connect(self.favorite_requested)
        action_grid.addWidget(self.favorite_button, 0, 1)
        self.connect_button = QPushButton("Connect")
        self.connect_button.setObjectName("connectButton")
        self.connect_button.setEnabled(False)
        self.connect_button.setToolTip(
            "Connect to the selected VPN Gate server using anonymous authentication."
        )
        self.connect_button.clicked.connect(self.connect_requested)
        action_grid.addWidget(self.connect_button, 1, 0)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setEnabled(False)
        self.disconnect_button.setToolTip("Disconnect the VPN Gate connection managed by this app.")
        self.disconnect_button.clicked.connect(self.disconnect_requested)
        action_grid.addWidget(self.disconnect_button, 1, 1)
        layout.addLayout(action_grid)

        divider = QFrame()
        divider.setObjectName("detailsDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        details_heading = QLabel("Server details")
        details_heading.setObjectName("detailsHeading")
        details_heading.setFont(QFont(details_heading.font().family(), 11, QFont.Weight.Bold))
        layout.addWidget(details_heading)

        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(5)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail_values: dict[str, QLabel] = {}
        for key, descriptor in self.FIELDS:
            label = QLabel(f"{descriptor}:")
            label.setObjectName("detailsFieldLabel")
            value = QLabel("—")
            value.setObjectName("detailsFieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
            self.detail_values[key] = value
        layout.addLayout(form)
        layout.addStretch(1)


__all__ = ["ServerDetailsPanel"]
