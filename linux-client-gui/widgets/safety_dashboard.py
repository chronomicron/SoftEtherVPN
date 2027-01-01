"""Persistent safety-status dashboard and SoftEther service controls."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)

from state import ConnectionPhase


class SafetyDashboard(QFrame):
    start_service_requested = Signal()
    stop_service_requested = Signal()
    firewall_enable_requested = Signal()
    firewall_release_requested = Signal()
    firewall_repair_requested = Signal()
    reset_managed_state_requested = Signal()
    auto_firewall_toggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("previewSafety")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        heading = QLabel(self.tr("Safety status"))
        heading.setToolTip(self.tr("Shows the VPN, SoftEther service, Sentry service, and Sentry firewall states."))
        heading.setObjectName("safetyHeading")
        heading.setFont(QFont(heading.font().family(), heading.font().pointSize() + 3, QFont.Weight.Bold))
        explanation = QLabel(
            self.tr("Firewall controls affect whole-computer traffic. Sentry enables them only after verifying "
            "the connected VPN path. Forwarded traffic is blocked while the firewall is active, which "
            "can interrupt network sharing, containers, and virtual machines. Boot-time lockdown is not provided.")
        )
        explanation.setObjectName("safetyExplanation")
        explanation.setWordWrap(True)
        explanation.setToolTip(self.tr("The connected-state firewall affects traffic from the whole computer and blocks forwarded traffic."))
        layout.addWidget(heading)
        layout.addWidget(explanation)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.protection_value, self.protection_detail, self.protection_dot, _ = self._add_card(
            cards,
            self.tr("VPN PROTECTION"),
            self.tr("Unavailable"),
            self.tr("No VPN connection is monitored."),
            "#ffd166",
            title_tooltip=self.tr(
                "Shows whether the VPN is connected and whether Sentry has verified its network path."
            ),
        )
        self.sentry_value, self.sentry_detail, self.sentry_dot, _ = self._add_card(
            cards,
            self.tr("SENTRY SERVICE"),
            self.tr("Starting…"),
            self.tr("Waiting for the GUI heartbeat."),
            "#b2c2d1",
            title_tooltip=self.tr(
                "Shows whether the local Sentry management service is running and communicating with the GUI."
            ),
        )
        self.vpn_value, self.vpn_detail, self.vpn_dot, vpn_layout = self._add_card(
            cards,
            self.tr("SOFTETHER VPN CLIENT"),
            self.tr("Service state unknown"),
            self.tr("Starting or stopping the service does not connect a VPN account."),
            "#b2c2d1",
            title_tooltip=self.tr(
                "Shows whether the SoftEther VPN Client service is running. This is separate from a VPN connection."
            ),
            scrollable_detail=True,
        )
        service_actions = QHBoxLayout()
        service_actions.setSpacing(6)
        self.start_service_button = QPushButton(self.tr("Start"))
        self.start_service_button.setObjectName("serviceControlButton")
        self.start_service_button.setToolTip(self.tr("Start the local SoftEther VPN Client service. This does not connect a VPN account."))
        self.start_service_button.clicked.connect(self.start_service_requested)
        self.stop_service_button = QPushButton(self.tr("Stop"))
        self.stop_service_button.setObjectName("serviceControlButton")
        self.stop_service_button.setToolTip(self.tr("Stop the local SoftEther VPN Client service. Any active VPN session will end."))
        self.stop_service_button.clicked.connect(self.stop_service_requested)
        service_actions.addWidget(self.start_service_button)
        service_actions.addWidget(self.stop_service_button)
        vpn_layout.addLayout(service_actions)

        self.firewall_value, self.firewall_detail, self.firewall_dot, firewall_layout = self._add_card(
            cards,
            self.tr("FIREWALL"),
            self.tr("Not managed"),
            self.tr("No Sentry firewall table is active. Direct traffic may leave outside the VPN."),
            "#b2c2d1",
            title_tooltip=self.tr(
                "Shows the Sentry connected-state firewall. When active, it restricts local traffic to the VPN path, blocks forwarded traffic, and does not provide boot-time lockdown or IPv6 tunnel routing."
            ),
        )
        firewall_actions = QHBoxLayout()
        firewall_actions.setSpacing(6)
        self.enable_firewall_button = QPushButton(self.tr("Enable"))
        self.enable_firewall_button.setObjectName("firewallControlButton")
        self.enable_firewall_button.setToolTip(self.tr("Enable only after Sentry verifies the live VPN path."))
        self.enable_firewall_button.setEnabled(False)
        self.release_firewall_button = QPushButton(self.tr("Release"))
        self.release_firewall_button.setObjectName("firewallControlButton")
        self.release_firewall_button.setToolTip(self.tr("Remove only the Sentry-owned firewall table."))
        self.release_firewall_button.setEnabled(False)
        self.repair_firewall_button = QPushButton(self.tr("Repair"))
        self.repair_firewall_button.setObjectName("firewallControlButton")
        self.repair_firewall_button.setToolTip(
            self.tr("Reset orphaned SoftEtherVPN-GUI tables or apply/restore the policy after VPN verification.")
        )
        self.repair_firewall_button.setEnabled(False)
        self.enable_firewall_button.clicked.connect(self.firewall_enable_requested)
        self.release_firewall_button.clicked.connect(self.firewall_release_requested)
        self.repair_firewall_button.clicked.connect(self.firewall_repair_requested)
        firewall_actions.addWidget(self.enable_firewall_button)
        firewall_actions.addWidget(self.repair_firewall_button)
        firewall_actions.addWidget(self.release_firewall_button)
        firewall_layout.addLayout(firewall_actions)
        self.reset_managed_state_button = QPushButton(self.tr("Shutdown & Clean Up"))
        self.reset_managed_state_button.setObjectName("sentryResetButton")
        self.reset_managed_state_button.setToolTip(
            self.tr(
                "Disconnect the app-managed VPN, restore Sentry-managed network settings, remove Sentry-owned firewall tables, stop SoftEther and Sentry, then close the GUI."
            )
        )
        self.reset_managed_state_button.clicked.connect(self.reset_managed_state_requested)
        firewall_layout.addWidget(self.reset_managed_state_button)
        self.auto_firewall_checkbox = QCheckBox(
            self.tr("Enable firewall automatically after VPN verification")
        )
        self.auto_firewall_checkbox.setObjectName("autoFirewallCheckbox")
        self.auto_firewall_checkbox.setToolTip(
            self.tr(
                "When enabled, Sentry applies its connected-state firewall after it verifies VPN, DHCP, routes, and DNS. This does not provide boot-time lockdown."
            )
        )
        self.auto_firewall_checkbox.toggled.connect(self.auto_firewall_toggled)
        firewall_layout.addWidget(self.auto_firewall_checkbox)
        layout.addLayout(cards)

    def set_auto_firewall_checked(self, checked: bool) -> None:
        """Set the persisted preference without emitting a user-change signal."""
        blocker = QSignalBlocker(self.auto_firewall_checkbox)
        self.auto_firewall_checkbox.setChecked(checked)
        del blocker

    def show_phase(
        self,
        phase: ConnectionPhase,
        detail: str | None = None,
        address: str | None = None,
    ) -> None:
        """Render the safety card from the explicit connection state."""
        phase_presentation = {
            ConnectionPhase.UNKNOWN: (
                self.tr("Unknown"),
                self.tr("Sentry status is unavailable or has not been checked."),
                "#ffd166",
            ),
            ConnectionPhase.SERVICE_STOPPED: (
                self.tr("Unavailable"),
                self.tr("The SoftEther VPN Client service is stopped. Start it before connecting."),
                "#ff7474",
            ),
            ConnectionPhase.IDLE: (
                self.tr("Unavailable"),
                self.tr("The VPN is not connected. System routes and firewall are not managed."),
                "#ffd166",
            ),
            ConnectionPhase.STARTING_SERVICE: (
                self.tr("Starting service"),
                self.tr("Waiting for the SoftEther VPN Client service to start."),
                "#ffd166",
            ),
            ConnectionPhase.STOPPING_SERVICE: (
                self.tr("Stopping service"),
                self.tr("The active VPN session may end when the service stops."),
                "#ffd166",
            ),
            ConnectionPhase.CONNECTING: (
                self.tr("Connecting"),
                self.tr("SoftEther has not reported an established VPN session yet."),
                "#ffd166",
            ),
            ConnectionPhase.CONNECTED_UNVERIFIED: (
                self.tr("Unverified"),
                self.tr("VPN session connected; traffic routing and firewall protection are not verified."),
                "#ffd166",
            ),
            ConnectionPhase.DISCONNECTING: (
                self.tr("Disconnecting"),
                self.tr("Waiting for SoftEther to disconnect the app-managed VPN profile."),
                "#ffd166",
            ),
        }
        value, phase_detail, color = phase_presentation[phase]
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
            "active": (self.tr("Active"), "#62d98c"),
            "inactive": (self.tr("Inactive"), "#ff7474"),
            "unknown": (self.tr("Unknown"), "#ffd166"),
            "not_managed": (self.tr("Not managed"), "#b2c2d1"),
        }
        value, color = presentations.get(status, presentations["unknown"])
        self.firewall_value.setText(value)
        self.firewall_detail.setText(detail)
        self.firewall_dot.setStyleSheet(f"color: {color}; font-size: 13pt;")
        self.enable_firewall_button.setEnabled(enable_available and not pending)
        self.release_firewall_button.setEnabled(release_available and not pending)
        self.repair_firewall_button.setEnabled(repair_available and not pending)
        self.reset_managed_state_button.setEnabled(not pending)
        self.enable_firewall_button.setText(self.tr("Enabling…") if pending and status != "active" else self.tr("Enable"))
        self.release_firewall_button.setText(self.tr("Releasing…") if pending and release_available else self.tr("Release"))
        self.repair_firewall_button.setText(self.tr("Repairing…") if pending and repair_available else self.tr("Repair"))
        self.reset_managed_state_button.setText(
            self.tr("Shutting down…") if pending else self.tr("Shutdown & Clean Up")
        )
        self.enable_firewall_button.setToolTip(
            self.tr("Enable only after Sentry verifies the live VPN path.")
            if enable_available
            else self.tr("Enable is unavailable until Sentry verifies a connected VPN, active routes, DNS, and DHCP lease.")
        )
        self.release_firewall_button.setToolTip(
            self.tr("Remove a table with the matching Sentry ownership marker, or clear its stale journal if the table is already absent.")
            if release_available
            else self.tr("Release is available only when Sentry verifies a matching owned firewall table.")
        )
        self.repair_firewall_button.setToolTip(
            self.tr("Reset orphaned SoftEtherVPN-GUI tables or apply/restore the policy after VPN verification.")
            if repair_available
            else self.tr("Repair is available when the VPN path is verified and the Sentry firewall is inactive, missing, or orphaned.")
        )

    @staticmethod
    def _add_card(
        row: QHBoxLayout,
        title: str,
        value: str,
        detail: str,
        indicator_color: str,
        *,
        title_tooltip: str,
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
        title_label.setToolTip(title_tooltip)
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
