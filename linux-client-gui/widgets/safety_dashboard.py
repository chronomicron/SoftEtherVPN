"""Persistent safety-status dashboard and SoftEther service controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout


class SafetyDashboard(QFrame):
    start_service_requested = Signal()
    stop_service_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("previewSafety")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        heading = QLabel("Safety status")
        heading.setObjectName("safetyHeading")
        heading.setFont(QFont(heading.font().family(), heading.font().pointSize() + 3, QFont.Weight.Bold))
        explanation = QLabel(
            "VPN Gate connection is available. System-wide traffic routing and firewall protection "
            "are not verified or managed in this preview."
        )
        explanation.setObjectName("safetyExplanation")
        explanation.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(explanation)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.protection_value, self.protection_detail, self.protection_dot, _ = self._add_card(
            cards,
            "VPN PROTECTION",
            "Unavailable",
            "No VPN connection is monitored.",
            "#ffd166",
        )
        self.sentry_value, self.sentry_detail, self.sentry_dot, _ = self._add_card(
            cards,
            "SENTRY SERVICE",
            "Starting…",
            "Waiting for the GUI heartbeat.",
            "#b2c2d1",
        )
        self.vpn_value, self.vpn_detail, self.vpn_dot, vpn_layout = self._add_card(
            cards,
            "SOFTETHER VPN CLIENT",
            "Service state unknown",
            "Starting or stopping the service does not connect a VPN account.",
            "#b2c2d1",
        )
        service_actions = QHBoxLayout()
        service_actions.setSpacing(6)
        self.start_service_button = QPushButton("Start")
        self.start_service_button.setObjectName("serviceControlButton")
        self.start_service_button.clicked.connect(self.start_service_requested)
        self.stop_service_button = QPushButton("Stop")
        self.stop_service_button.setObjectName("serviceControlButton")
        self.stop_service_button.clicked.connect(self.stop_service_requested)
        service_actions.addWidget(self.start_service_button)
        service_actions.addWidget(self.stop_service_button)
        vpn_layout.addLayout(service_actions)

        self.firewall_value, self.firewall_detail, self.firewall_dot, _ = self._add_card(
            cards,
            "FIREWALL",
            "Not managed",
            "No firewall rules are changed.",
            "#b2c2d1",
        )
        layout.addLayout(cards)

    @staticmethod
    def _add_card(
        row: QHBoxLayout,
        title: str,
        value: str,
        detail: str,
        indicator_color: str,
    ) -> tuple[QLabel, QLabel, QLabel, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("safetyCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(11, 9, 11, 9)
        layout.setSpacing(4)
        title_label = QLabel(title)
        title_label.setObjectName("safetyCardTitle")
        layout.addWidget(title_label)
        row_layout = QHBoxLayout()
        row_layout.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {indicator_color}; font-size: 13pt;")
        value_label = QLabel(value)
        value_label.setObjectName("safetyCardValue")
        value_label.setWordWrap(True)
        row_layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        row_layout.addWidget(value_label, 1)
        layout.addLayout(row_layout)
        detail_label = QLabel(detail)
        detail_label.setObjectName("safetyCardDetail")
        detail_label.setWordWrap(True)
        layout.addWidget(detail_label)
        row.addWidget(card, 1)
        return value_label, detail_label, dot, layout


__all__ = ["SafetyDashboard"]
