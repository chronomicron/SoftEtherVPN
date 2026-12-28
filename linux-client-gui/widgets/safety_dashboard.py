"""Persistent safety-status dashboard and SoftEther service controls."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from state import ConnectionPhase


_PHASE_PRESENTATION = {
    ConnectionPhase.UNKNOWN: (
        "Unknown",
        "Sentry status is unavailable or has not been checked.",
        "#ffd166",
    ),
    ConnectionPhase.SERVICE_STOPPED: (
        "Unavailable",
        "The SoftEther VPN Client service is stopped. Start it before connecting.",
        "#ff7474",
    ),
    ConnectionPhase.IDLE: (
        "Unavailable",
        "The VPN is not connected. System routes and firewall are not managed.",
        "#ffd166",
    ),
    ConnectionPhase.STARTING_SERVICE: (
        "Starting service",
        "Waiting for the SoftEther VPN Client service to start.",
        "#ffd166",
    ),
    ConnectionPhase.STOPPING_SERVICE: (
        "Stopping service",
        "The active VPN session may end when the service stops.",
        "#ffd166",
    ),
    ConnectionPhase.CONNECTING: (
        "Connecting",
        "SoftEther has not reported an established VPN session yet.",
        "#ffd166",
    ),
    ConnectionPhase.CONNECTED_UNVERIFIED: (
        "Unverified",
        "VPN session connected; traffic routing and firewall protection are not verified.",
        "#ffd166",
    ),
    ConnectionPhase.DISCONNECTING: (
        "Disconnecting",
        "Waiting for SoftEther to disconnect the app-managed VPN profile.",
        "#ffd166",
    ),
}


class SafetyDashboard(QFrame):
    start_service_requested = Signal()
    stop_service_requested = Signal()
    firewall_enable_requested = Signal()
    firewall_release_requested = Signal()
    firewall_repair_requested = Signal()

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
            "Firewall controls affect whole-computer traffic. Sentry enables them only after verifying "
            "the connected VPN path. Forwarded traffic is blocked while the firewall is active, which "
            "can interrupt network sharing, containers, and virtual machines. Boot-time lockdown is not provided."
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
            scrollable_detail=True,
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

        self.firewall_value, self.firewall_detail, self.firewall_dot, firewall_layout = self._add_card(
            cards,
            "FIREWALL",
            "Not managed",
            "No Sentry firewall table is active. Direct traffic may leave outside the VPN.",
            "#b2c2d1",
        )
        firewall_actions = QHBoxLayout()
        firewall_actions.setSpacing(6)
        self.enable_firewall_button = QPushButton("Enable")
        self.enable_firewall_button.setObjectName("firewallControlButton")
        self.enable_firewall_button.setToolTip("Enable only after Sentry verifies the live VPN path.")
        self.enable_firewall_button.setEnabled(False)
        self.release_firewall_button = QPushButton("Release")
        self.release_firewall_button.setObjectName("firewallControlButton")
        self.release_firewall_button.setToolTip("Remove only the Sentry-owned firewall table.")
        self.release_firewall_button.setEnabled(False)
        self.repair_firewall_button = QPushButton("Repair")
        self.repair_firewall_button.setObjectName("firewallControlButton")
        self.repair_firewall_button.setToolTip(
            "Reapply the saved policy only after Sentry verifies the connected VPN path."
        )
        self.repair_firewall_button.setEnabled(False)
        self.enable_firewall_button.clicked.connect(self.firewall_enable_requested)
        self.release_firewall_button.clicked.connect(self.firewall_release_requested)
        self.repair_firewall_button.clicked.connect(self.firewall_repair_requested)
        firewall_actions.addWidget(self.enable_firewall_button)
        firewall_actions.addWidget(self.repair_firewall_button)
        firewall_actions.addWidget(self.release_firewall_button)
        firewall_layout.addLayout(firewall_actions)
        layout.addLayout(cards)

    def show_phase(
        self,
        phase: ConnectionPhase,
        detail: str | None = None,
        address: str | None = None,
    ) -> None:
        """Render the safety card from the explicit connection state."""
        value, phase_detail, color = _PHASE_PRESENTATION[phase]
        if detail:
            phase_detail = detail
        if address:
            phase_detail = f"{phase_detail} VPN adapter address: {address}."
        self.protection_value.setText(value)
        self.protection_detail.setText(phase_detail)
        self.protection_dot.setStyleSheet(f"color: {color}; font-size: 13pt;")

    def show_firewall_status(
        self,
        status: str,
        detail: str,
        *,
        enable_available: bool = False,
        release_available: bool = False,
        repair_available: bool = False,
        pending: bool = False,
    ) -> None:
        """Show Sentry's observed table state without inferring packet visibility."""
        presentations = {
            "active": ("Active", "#62d98c"),
            "inactive": ("Inactive", "#ff7474"),
            "unknown": ("Unknown", "#ffd166"),
            "not_managed": ("Not managed", "#b2c2d1"),
        }
        value, color = presentations.get(status, presentations["unknown"])
        self.firewall_value.setText(value)
        self.firewall_detail.setText(detail)
        self.firewall_dot.setStyleSheet(f"color: {color}; font-size: 13pt;")
        self.enable_firewall_button.setEnabled(enable_available and not pending)
        self.release_firewall_button.setEnabled(release_available and not pending)
        self.repair_firewall_button.setEnabled(repair_available and not pending)
        self.enable_firewall_button.setText("Enabling…" if pending and status != "active" else "Enable")
        self.release_firewall_button.setText("Releasing…" if pending and release_available else "Release")
        self.repair_firewall_button.setText("Repairing…" if pending and repair_available else "Repair")
        self.enable_firewall_button.setToolTip(
            "Enable only after Sentry verifies the live VPN path."
            if enable_available
            else "Enable is unavailable until Sentry verifies a connected VPN, active routes, DNS, and DHCP lease."
        )
        self.release_firewall_button.setToolTip(
            "Remove a table with the matching Sentry ownership marker, or clear its stale journal if the table is already absent."
            if release_available
            else "Release is available only when Sentry verifies a matching owned firewall table."
        )
        self.repair_firewall_button.setToolTip(
            "Reapply the saved policy after verifying the live VPN path."
            if repair_available
            else "Repair is available only when the Sentry table is missing and the VPN path is verified."
        )

    @staticmethod
    def _add_card(
        row: QHBoxLayout,
        title: str,
        value: str,
        detail: str,
        indicator_color: str,
        *,
        scrollable_detail: bool = False,
    ) -> tuple[QLabel, QLabel | QPlainTextEdit, QLabel, QVBoxLayout]:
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
        if scrollable_detail:
            detail_label: QLabel | QPlainTextEdit = QPlainTextEdit()
            detail_label.setReadOnly(True)
            detail_label.setObjectName("safetyCardDetail")
            detail_label.setPlainText(detail)
            detail_label.setMaximumHeight(68)
            detail_label.setMinimumHeight(50)
            detail_label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            detail_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            detail_label.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
            detail_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            detail_label = QLabel(detail)
            detail_label.setObjectName("safetyCardDetail")
            detail_label.setWordWrap(True)
        layout.addWidget(detail_label)
        row.addWidget(card, 1)
        return value_label, detail_label, dot, layout


__all__ = ["SafetyDashboard"]
