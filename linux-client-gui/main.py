#!/usr/bin/env python3
"""UI-only VPN Gate server browser prototype for Linux."""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, QThread, Qt, QStandardPaths, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QFormLayout,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from sentry.client import SentryHeartbeatThread, exchange
from sentry.protocol import socket_path as sentry_socket_path


CSV_URL = "https://www.vpngate.net/api/iphone/"
APP_ORGANIZATION = "SoftEtherVPN"
APP_NAME = "LinuxClientGuiPreview"
ROLE_SERVER_KEY = int(Qt.ItemDataRole.UserRole) + 1
ROLE_COUNTRY = int(Qt.ItemDataRole.UserRole) + 2


def _integer(value: str | None) -> int:
    try:
        return int(float((value or "").strip()))
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass(frozen=True)
class Server:
    hostname: str
    ip: str
    country: str
    country_code: str
    score: int = 0
    ping_ms: int = 0
    speed_bps: int = 0
    sessions: int = 0
    uptime_ms: int = 0
    total_users: int = 0
    total_traffic: int = 0
    log_type: str = ""
    operator: str = ""
    message: str = ""

    @property
    def key(self) -> str:
        return "|".join(
            (
                self.country_code.casefold(),
                self.hostname.casefold(),
                self.ip.casefold(),
            )
        )

    @classmethod
    def from_row(cls, row: dict[str, str]) -> Server | None:
        hostname = (row.get("HostName") or "").strip()
        ip = (row.get("IP") or "").strip()
        country = (row.get("CountryLong") or "Unknown").strip() or "Unknown"
        country_code = (row.get("CountryShort") or "").strip().upper()
        if not hostname and not ip:
            return None
        return cls(
            hostname=hostname or ip,
            ip=ip,
            country=country,
            country_code=country_code,
            score=_integer(row.get("Score")),
            ping_ms=_integer(row.get("Ping")),
            speed_bps=_integer(row.get("Speed")),
            sessions=_integer(row.get("NumVpnSessions")),
            uptime_ms=_integer(row.get("Uptime")),
            total_users=_integer(row.get("TotalUsers")),
            total_traffic=_integer(row.get("TotalTraffic")),
            log_type=(row.get("LogType") or "").strip(),
            operator=(row.get("Operator") or "").strip(),
            message=(row.get("Message") or "").strip(),
        )

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Server | None:
        try:
            return cls(
                hostname=str(value.get("hostname", "")),
                ip=str(value.get("ip", "")),
                country=str(value.get("country", "Unknown")),
                country_code=str(value.get("country_code", "")),
                score=int(value.get("score", 0)),
                ping_ms=int(value.get("ping_ms", 0)),
                speed_bps=int(value.get("speed_bps", 0)),
                sessions=int(value.get("sessions", 0)),
                uptime_ms=int(value.get("uptime_ms", 0)),
                total_users=int(value.get("total_users", 0)),
                total_traffic=int(value.get("total_traffic", 0)),
                log_type=str(value.get("log_type", "")),
                operator=str(value.get("operator", "")),
                message=str(value.get("message", "")),
            )
        except (TypeError, ValueError):
            return None


def parse_vpngate_csv(text: str) -> list[Server]:
    """Parse VPN Gate's preamble, commented header, and CSV records."""
    reader = csv.reader(io.StringIO(text, newline=""))
    headers: list[str] | None = None
    servers: dict[str, Server] = {}

    for cells in reader:
        if not cells:
            continue
        if headers is None:
            first = cells[0].strip().lstrip("\ufeff")
            if first.startswith("#HostName"):
                headers = [cell.strip() for cell in cells]
                headers[0] = headers[0].lstrip("#").strip()
            continue

        if len(cells) < len(headers):
            cells = cells + [""] * (len(headers) - len(cells))
        row = {header: cells[index].strip() for index, header in enumerate(headers)}
        server = Server.from_row(row)
        if server is not None:
            servers[server.key] = server

    if headers is None:
        raise ValueError("The response did not contain the expected VPN Gate CSV header.")
    if not servers:
        raise ValueError("The VPN Gate response contained no usable server entries.")
    return list(servers.values())


def fetch_catalog(url: str = CSV_URL) -> list[Server]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SoftEther-Linux-Client-GUI-Preview/0.1",
            "Accept": "text/csv,text/plain,*/*",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read()
    text = raw.decode("utf-8-sig", errors="replace")
    return parse_vpngate_csv(text)


def format_uptime(uptime_ms: int) -> str:
    if uptime_ms <= 0:
        return "—"
    seconds = uptime_ms // 1000
    days, seconds = divmod(seconds, 86_400)
    hours, seconds = divmod(seconds, 3_600)
    minutes = seconds // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return "<1m"


def format_speed(speed_bps: int) -> str:
    if speed_bps <= 0:
        return "—"
    return f"{speed_bps / 1_000_000:.1f} Mb/s"


def format_number(value: int) -> str:
    return f"{value:,}" if value > 0 else "—"


def format_timestamp(value: str | None) -> str:
    if not value:
        return "Never"
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except ValueError:
        return value


class CatalogFetchThread(QThread):
    succeeded = Signal(object, str)
    failed = Signal(str)

    def __init__(self, catalog_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.catalog_url = catalog_url

    def run(self) -> None:
        try:
            servers = fetch_catalog(self.catalog_url)
            fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.succeeded.emit(servers, fetched_at)
        except Exception as error:  # surfaced in the UI; last good cache is retained
            self.failed.emit(str(error))


class ServerBrowser(QMainWindow):
    COLUMNS = [
        "Country / server",
        "Sessions",
        "Uptime",
        "Speed",
        "Ping",
    ]

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("SoftEther VPN — Server Browser Preview")
        self.resize(1180, 760)
        self.setMinimumSize(760, 520)

        config_location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppConfigLocation
        )
        self.config_dir = (
            Path(config_location)
            if config_location
            else Path.home() / ".config" / "softether-client-gui-preview"
        )
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.config_dir / "settings.ini"
        self.settings = QSettings(str(self.settings_path), QSettings.Format.IniFormat)
        self.settings.setFallbacksEnabled(False)

        app_data_location = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppDataLocation
        )
        default_data_dir = (
            Path(app_data_location)
            if app_data_location
            else Path.home() / ".local" / "share" / "softether-client-gui-preview"
        )
        self.catalog_url = str(self._setting("catalog/url", CSV_URL))
        self.refresh_on_startup = bool(self._setting("catalog/refresh_on_startup", True))
        data_dir_value = str(
            self._setting("paths/data_directory", str(default_data_dir))
        ).strip() or str(default_data_dir)
        self.data_dir = Path(data_dir_value).expanduser()
        if not self.data_dir.is_absolute():
            self.data_dir = (self.config_dir / self.data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_path = self.data_dir / "vpngate-catalog.json"
        self.favorites_path = self.data_dir / "favorites.json"
        self._save_settings()

        self.servers: dict[str, Server] = {}
        self.favorites: dict[str, dict[str, Any]] = {}
        self.fetched_at: str | None = None
        self.fetch_thread: CatalogFetchThread | None = None
        self._close_after_fetch = False
        self.sentry_socket = sentry_socket_path()
        self.sentry_process: subprocess.Popen[bytes] | None = None
        self.sentry_thread: SentryHeartbeatThread | None = None
        self._last_sentry_state: str | None = None

        self._load_favorites()
        self._load_cache()
        self._build_ui()
        self._start_sentry_monitor()
        self._populate_trees()
        self._update_catalog_status()
        self._update_details()

        if self.refresh_on_startup:
            QTimer.singleShot(250, self.refresh_catalog)

    def _setting(self, key: str, default: Any) -> Any:
        if self.settings.contains(key):
            return self.settings.value(key, default, type=type(default))
        self.settings.setValue(key, default)
        return default

    def _save_settings(self) -> None:
        self.settings.setValue("catalog/url", self.catalog_url)
        self.settings.setValue("catalog/refresh_on_startup", self.refresh_on_startup)
        self.settings.setValue("paths/data_directory", str(self.data_dir))
        self.settings.sync()

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        safety = QFrame()
        safety.setObjectName("previewSafety")
        safety_layout = QVBoxLayout(safety)
        safety_layout.setContentsMargins(18, 16, 18, 16)
        safety_layout.setSpacing(10)
        heading = QLabel("Safety status")
        heading.setObjectName("safetyHeading")
        heading.setFont(QFont(heading.font().family(), heading.font().pointSize() + 3, QFont.Weight.Bold))
        explanation = QLabel(
            "Server browser preview only. VPN protection is unavailable; this app does not yet "
            "connect a tunnel or control the firewall."
        )
        explanation.setObjectName("safetyExplanation")
        explanation.setWordWrap(True)
        safety_layout.addWidget(heading)
        safety_layout.addWidget(explanation)

        status_cards = QHBoxLayout()
        status_cards.setSpacing(10)
        self.protection_value, self.protection_detail, self.protection_dot = self._add_safety_card(
            status_cards,
            "VPN PROTECTION",
            "Unavailable",
            "No VPN connection is monitored.",
            "#ffd166",
        )
        self.sentry_value, self.sentry_detail, self.sentry_dot = self._add_safety_card(
            status_cards,
            "SENTRY SERVICE",
            "Starting…",
            "Waiting for the GUI heartbeat.",
            "#b2c2d1",
        )
        self.vpn_value, self.vpn_detail, self.vpn_dot = self._add_safety_card(
            status_cards,
            "SOFTETHER VPN",
            "Not monitored",
            "Connection control is not implemented.",
            "#b2c2d1",
        )
        self.firewall_value, self.firewall_detail, self.firewall_dot = self._add_safety_card(
            status_cards,
            "FIREWALL",
            "Not managed",
            "No firewall rules are changed.",
            "#b2c2d1",
        )
        safety_layout.addLayout(status_cards)
        layout.addWidget(safety)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)

        server_panel = QWidget()
        server_layout = QVBoxLayout(server_panel)
        server_layout.setContentsMargins(0, 0, 4, 0)
        server_heading = QLabel("VPN Gate servers")
        server_heading.setFont(QFont(server_heading.font().family(), 12, QFont.Weight.Bold))
        server_layout.addWidget(server_heading)

        controls = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter by country, server name, IP, or operator")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._populate_trees)
        controls.addWidget(self.search_box, 1)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Fastest reported speed", "speed")
        self.sort_combo.addItem("Lowest reported ping", "ping")
        self.sort_combo.addItem("Highest reported score", "score")
        self.sort_combo.addItem("Fewest active sessions", "sessions")
        sort_order = str(self._setting("view/sort_order", "speed"))
        sort_index = self.sort_combo.findData(sort_order)
        if sort_index >= 0:
            self.sort_combo.setCurrentIndex(sort_index)
        self.sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        controls.addWidget(self.sort_combo)
        server_layout.addLayout(controls)

        self.catalog_status = QLabel("Loading saved catalog…")
        self.catalog_status.setObjectName("catalogStatus")
        self.catalog_status.setWordWrap(True)
        server_layout.addWidget(self.catalog_status)

        self.tabs = QTabWidget()
        self.country_tree = self._new_tree()
        self.favorite_tree = self._new_tree()
        self.country_tree.itemSelectionChanged.connect(self._update_details)
        self.favorite_tree.itemSelectionChanged.connect(self._update_details)
        self.tabs.addTab(self.country_tree, "Countries")
        self.tabs.addTab(self.favorite_tree, "Favorites")
        self.tabs.currentChanged.connect(self._update_details)
        server_layout.addWidget(self.tabs, 1)
        content_splitter.addWidget(server_panel)

        details_frame = QFrame()
        details_frame.setObjectName("detailsPanel")
        details_frame.setFrameShape(QFrame.Shape.StyledPanel)
        details_layout = QVBoxLayout(details_frame)
        details_layout.setContentsMargins(14, 12, 14, 12)
        action_heading = QLabel("Actions")
        action_heading.setObjectName("detailsHeading")
        action_heading.setFont(QFont(action_heading.font().family(), 11, QFont.Weight.Bold))
        details_layout.addWidget(action_heading)

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(8)
        action_grid.setVerticalSpacing(8)
        self.refresh_button = QPushButton("Refresh list")
        self.refresh_button.clicked.connect(self.refresh_catalog)
        action_grid.addWidget(self.refresh_button, 0, 0)
        self.favorite_button = QPushButton("Add to favorites")
        self.favorite_button.setEnabled(False)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        action_grid.addWidget(self.favorite_button, 0, 1)
        self.connect_button = QPushButton("Connect")
        self.connect_button.setObjectName("connectButton")
        self.connect_button.setEnabled(False)
        self.connect_button.setToolTip("VPN connection control is not available in this preview.")
        self.connect_button.clicked.connect(lambda _checked=False: self._connection_unavailable("Connect"))
        action_grid.addWidget(self.connect_button, 1, 0)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setEnabled(False)
        self.disconnect_button.setToolTip("VPN connection control is not available in this preview.")
        self.disconnect_button.clicked.connect(lambda _checked=False: self._connection_unavailable("Disconnect"))
        action_grid.addWidget(self.disconnect_button, 1, 1)
        details_layout.addLayout(action_grid)

        divider = QFrame()
        divider.setObjectName("detailsDivider")
        divider.setFixedHeight(1)
        details_layout.addWidget(divider)

        details_heading = QLabel("Server details")
        details_heading.setObjectName("detailsHeading")
        details_heading.setFont(QFont(details_heading.font().family(), 11, QFont.Weight.Bold))
        details_layout.addWidget(details_heading)
        details_form = QFormLayout()
        details_form.setHorizontalSpacing(12)
        details_form.setVerticalSpacing(5)
        details_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        details_form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail_values: dict[str, QLabel] = {}
        detail_fields = (
            ("country", "Country"),
            ("server", "Server"),
            ("ip", "IP address"),
            ("sessions", "Sessions"),
            ("uptime", "Uptime"),
            ("speed", "Speed"),
            ("ping", "Ping"),
            ("score", "Score"),
            ("catalog", "Catalog"),
            ("logging", "Logging"),
            ("operator", "Operator"),
        )
        for key, descriptor in detail_fields:
            label = QLabel(f"{descriptor}:")
            label.setObjectName("detailsFieldLabel")
            value = QLabel("—")
            value.setObjectName("detailsFieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            details_form.addRow(label, value)
            self.detail_values[key] = value
        details_layout.addLayout(details_form)
        details_layout.addStretch(1)
        content_splitter.addWidget(details_frame)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 2)
        content_splitter.setSizes([720, 430])

        log_panel = QFrame()
        log_panel.setObjectName("logPanel")
        log_layout = QVBoxLayout(log_panel)
        log_layout.setContentsMargins(10, 8, 10, 8)
        log_heading_row = QHBoxLayout()
        log_heading = QLabel("Activity log")
        log_heading.setFont(QFont(log_heading.font().family(), 10, QFont.Weight.Bold))
        log_heading_row.addWidget(log_heading)
        log_heading_row.addStretch(1)
        clear_log_button = QPushButton("Clear")
        clear_log_button.clicked.connect(lambda: self.log_output.clear())
        log_heading_row.addWidget(clear_log_button)
        log_layout.addLayout(log_heading_row)
        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("activityLog")
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(500)
        self.log_output.setPlaceholderText("Application and connection messages will appear here.")
        log_layout.addWidget(self.log_output)
        log_panel.setMinimumHeight(125)

        workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        workspace_splitter.addWidget(content_splitter)
        workspace_splitter.addWidget(log_panel)
        workspace_splitter.setStretchFactor(0, 4)
        workspace_splitter.setStretchFactor(1, 1)
        workspace_splitter.setSizes([500, 180])
        layout.addWidget(workspace_splitter, 1)

        self.setCentralWidget(root)
        self._append_log("Preview ready. VPN Connect and Disconnect are not implemented yet.")
        self.setStyleSheet(
            "QFrame#previewSafety { background-color: #172638; border: 1px solid #40556d; border-radius: 10px; }"
            "QLabel#safetyHeading { color: #ffffff; }"
            "QLabel#safetyExplanation { color: #e2eaf3; }"
            "QFrame#safetyCard { background-color: #263a50; border: 1px solid #4a627c; border-radius: 7px; }"
            "QLabel#safetyCardTitle { color: #bdcde0; font-size: 9pt; font-weight: bold; }"
            "QLabel#safetyCardValue { color: #ffffff; font-size: 11pt; font-weight: bold; }"
            "QLabel#safetyCardDetail { color: #e2eaf3; font-size: 9pt; }"
            "QFrame#detailsPanel { background-color: #172638; border: 1px solid #40556d; border-radius: 8px; }"
            "QLabel#detailsHeading { color: #ffffff; }"
            "QLabel#detailsFieldLabel { color: #bdcde0; font-weight: bold; }"
            "QLabel#detailsFieldValue { color: #ffffff; }"
            "QFrame#detailsDivider { background-color: #4a627c; border: none; }"
            "QFrame#logPanel { background-color: #151d27; border: 1px solid #3a4654; border-radius: 6px; }"
            "QFrame#logPanel QLabel { color: #e1e8f0; }"
            "QPlainTextEdit#activityLog { background-color: #0e151d; color: #d4e4d4; border: 1px solid #384653; font-family: monospace; }"
            "QPushButton#connectButton { background-color: #246a9b; color: white; font-weight: bold; }"
            "QPushButton#connectButton:disabled { background-color: #8b98a6; color: #f5f7fa; }"
            "QLabel#catalogStatus { color: palette(text); }"
            "QTreeWidget { selection-background-color: #cfe4ff; }"
        )

    def _add_safety_card(
        self,
        row: QHBoxLayout,
        title: str,
        value: str,
        detail: str,
        indicator_color: str,
    ) -> tuple[QLabel, QLabel, QLabel]:
        card = QFrame()
        card.setObjectName("safetyCard")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(11, 9, 11, 9)
        card_layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setObjectName("safetyCardTitle")
        card_layout.addWidget(title_label)

        value_row = QHBoxLayout()
        value_row.setSpacing(6)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {indicator_color}; font-size: 13pt;")
        value_label = QLabel(value)
        value_label.setObjectName("safetyCardValue")
        value_label.setWordWrap(True)
        value_row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        value_row.addWidget(value_label, 1)
        card_layout.addLayout(value_row)

        detail_label = QLabel(detail)
        detail_label.setObjectName("safetyCardDetail")
        detail_label.setWordWrap(True)
        card_layout.addWidget(detail_label)
        row.addWidget(card, 1)
        return value_label, detail_label, dot

    def _start_sentry_monitor(self) -> None:
        """Ensure the per-user monitor is present, then begin heartbeats."""
        try:
            exchange(self.sentry_socket, "get_status")
        except (OSError, ValueError):
            monitor = Path(__file__).resolve().parent / "sentry" / "monitor.py"
            try:
                self.sentry_process = subprocess.Popen(
                    [sys.executable, str(monitor), "--socket", str(self.sentry_socket)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
            except OSError as error:
                self._on_sentry_unavailable(f"Could not start monitor: {error}")
        self.sentry_thread = SentryHeartbeatThread(self.sentry_socket)
        self.sentry_thread.status_received.connect(self._on_sentry_status)
        self.sentry_thread.unavailable.connect(self._on_sentry_unavailable)
        self.sentry_thread.start()

    def _on_sentry_status(self, status: dict[str, object]) -> None:
        gui_status = status.get("gui", "unknown")
        count = status.get("heartbeat_count", 0)
        uptime = status.get("uptime_seconds", 0)
        self.sentry_value.setText("Running · Connected")
        self.sentry_detail.setText(
            f"GUI heartbeat: {gui_status.title()} · {count} received · {uptime}s uptime"
        )
        self.sentry_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
        if self._last_sentry_state != "online":
            self._append_log("Sentry monitor is running; GUI heartbeat detected.")
            self._last_sentry_state = "online"

    def _on_sentry_unavailable(self, reason: str) -> None:
        self.sentry_value.setText("Not responding")
        self.sentry_detail.setText(f"GUI heartbeat not detected. {reason}")
        self.sentry_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        if self._last_sentry_state != "offline":
            self._append_log(f"Sentry monitor unavailable: {reason}", "WARN")
            self._last_sentry_state = "offline"

    def _append_log(self, message: str, level: str = "INFO") -> None:
        if not hasattr(self, "log_output"):
            return
        timestamp = datetime.now().astimezone().strftime("%H:%M:%S")
        self.log_output.appendPlainText(f"[{timestamp}] {level}: {message}")

    def _connection_unavailable(self, action: str) -> None:
        self._append_log(
            f"{action} not performed: SoftEther connection control is not wired up yet.",
            "WARN",
        )

    def _new_tree(self) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setColumnCount(len(self.COLUMNS))
        tree.setHeaderLabels(self.COLUMNS)
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(True)
        tree.setUniformRowHeights(True)
        tree.setSelectionBehavior(QTreeWidget.SelectionBehavior.SelectRows)
        tree.setSortingEnabled(False)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 76), (2, 72), (3, 88), (4, 72)):
            tree.setColumnWidth(column, width)
        return tree

    def _load_favorites(self) -> None:
        try:
            value = json.loads(self.favorites_path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                self.favorites = {
                    str(key): snapshot
                    for key, snapshot in value.items()
                    if isinstance(snapshot, dict)
                }
        except (OSError, json.JSONDecodeError):
            self.favorites = {}

    def _save_favorites(self) -> None:
        self.favorites_path.write_text(
            json.dumps(self.favorites, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _load_cache(self) -> None:
        try:
            value = json.loads(self.cache_path.read_text(encoding="utf-8"))
            raw_servers = value.get("servers", [])
            self.fetched_at = value.get("fetched_at")
            self.servers = {
                server.key: server
                for raw in raw_servers
                if isinstance(raw, dict) and (server := Server.from_dict(raw)) is not None
            }
        except (OSError, json.JSONDecodeError, AttributeError, TypeError):
            self.servers = {}
            self.fetched_at = None

        self._refresh_favorite_snapshots()

    def _write_cache(self) -> None:
        payload = {
            "fetched_at": self.fetched_at,
            "servers": [asdict(server) for server in self.servers.values()],
        }
        self.cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def refresh_catalog(self) -> None:
        if self.fetch_thread is not None and self.fetch_thread.isRunning():
            return
        self._append_log("Refreshing VPN Gate server list.")
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Refreshing…")
        self.catalog_status.setText("Fetching the VPN Gate server catalog…")
        self.fetch_thread = CatalogFetchThread(self.catalog_url, self)
        self.fetch_thread.succeeded.connect(self._on_catalog_loaded)
        self.fetch_thread.failed.connect(self._on_catalog_failed)
        self.fetch_thread.finished.connect(self._on_fetch_finished)
        self.fetch_thread.start()

    def _on_fetch_finished(self) -> None:
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("Refresh list")
        thread = self.fetch_thread
        self.fetch_thread = None
        if thread is not None:
            thread.deleteLater()

    def _on_sort_changed(self, *_args: object) -> None:
        self.settings.setValue("view/sort_order", self.sort_combo.currentData())
        self.settings.sync()
        self._populate_trees()

    def _on_catalog_loaded(self, servers: list[Server], fetched_at: str) -> None:
        self.servers = {server.key: server for server in servers}
        self.fetched_at = fetched_at
        self._refresh_favorite_snapshots()
        try:
            self._write_cache()
            self._save_favorites()
        except OSError as error:
            self.catalog_status.setText(f"List loaded, but local cache could not be saved: {error}")
        self._populate_trees()
        self._update_catalog_status()
        self._append_log(f"Server list refreshed: {len(servers):,} servers received.")

    def _on_catalog_failed(self, message: str) -> None:
        self._append_log(f"Server list refresh failed: {message}", "ERROR")
        last_update = format_timestamp(self.fetched_at)
        if self.servers:
            self.catalog_status.setText(
                f"Refresh failed; showing the last saved list from {last_update}. {message}"
            )
        else:
            self.catalog_status.setText(f"Could not load the server list. {message}")

    def _update_catalog_status(self) -> None:
        if not self.servers:
            self.catalog_status.setText("No saved server list. Choose Refresh list to fetch VPN Gate's catalog.")
            return
        self.catalog_status.setText(
            f"{len(self.servers):,} servers in the last valid catalog · updated {format_timestamp(self.fetched_at)}"
        )

    def _refresh_favorite_snapshots(self) -> None:
        for key, server in self.servers.items():
            if key in self.favorites:
                self.favorites[key] = asdict(server)

    def _sort_servers(self, servers: list[Server]) -> list[Server]:
        choice = self.sort_combo.currentData() if hasattr(self, "sort_combo") else "speed"
        if choice == "ping":
            return sorted(servers, key=lambda server: (server.ping_ms <= 0, server.ping_ms, -server.speed_bps))
        if choice == "score":
            return sorted(servers, key=lambda server: server.score, reverse=True)
        if choice == "sessions":
            return sorted(servers, key=lambda server: server.sessions)
        return sorted(servers, key=lambda server: server.speed_bps, reverse=True)

    def _matches_filter(self, server: Server, query: str) -> bool:
        if not query:
            return True
        content = " ".join(
            (
                server.hostname,
                server.ip,
                server.country,
                server.country_code,
                server.operator,
                server.message,
            )
        )
        return query.casefold() in content.casefold()

    def _populate_trees(self, *_args: object) -> None:
        if not hasattr(self, "country_tree"):
            return
        selected_key = None
        selected_items = self._current_tree().selectedItems()
        if selected_items:
            selected_key = selected_items[0].data(0, ROLE_SERVER_KEY)
        query = self.search_box.text().strip() if hasattr(self, "search_box") else ""
        self._populate_tree(self.country_tree, list(self.servers.values()), query, favorites_view=False)
        favorite_servers = []
        for key, snapshot in self.favorites.items():
            current = self.servers.get(key)
            saved = current or Server.from_dict(snapshot)
            if saved is not None:
                favorite_servers.append(saved)
        self._populate_tree(self.favorite_tree, favorite_servers, query, favorites_view=True)
        self.tabs.setTabText(1, f"Favorites ({len(self.favorites)})")
        if selected_key:
            tree = self._current_tree()
            for index in range(tree.topLevelItemCount()):
                country_item = tree.topLevelItem(index)
                for child_index in range(country_item.childCount()):
                    item = country_item.child(child_index)
                    if item.data(0, ROLE_SERVER_KEY) == selected_key:
                        tree.setCurrentItem(item)
                        item.setSelected(True)
                        break
        self._update_details()

    def _populate_tree(
        self, tree: QTreeWidget, servers: list[Server], query: str, favorites_view: bool
    ) -> None:
        tree.clear()
        countries: dict[str, list[Server]] = {}
        for server in servers:
            country_key = server.country_code or server.country
            if not query or self._matches_filter(server, query) or query.casefold() in server.country.casefold():
                countries.setdefault(country_key, []).append(server)

        def country_sort(key: str) -> tuple[int, str]:
            country = countries[key][0].country
            return (0 if country.casefold() == "japan" else 1, country.casefold())

        for country_key in sorted(countries, key=country_sort):
            country_servers = self._sort_servers(countries[country_key])
            country_name = country_servers[0].country
            code = country_servers[0].country_code
            label = f"{country_name} ({code})" if code else country_name
            label += f" · {len(country_servers)} server{'s' if len(country_servers) != 1 else ''}"
            country_item = QTreeWidgetItem([label, "", "", "", ""])
            country_item.setData(0, ROLE_COUNTRY, country_key)
            country_item.setToolTip(0, f"{country_name}: {len(country_servers)} server entries")
            font = country_item.font(0)
            font.setBold(True)
            country_item.setFont(0, font)
            tree.addTopLevelItem(country_item)

            for server in country_servers:
                row = QTreeWidgetItem(
                    [
                        server.hostname,
                        format_number(server.sessions),
                        format_uptime(server.uptime_ms),
                        format_speed(server.speed_bps),
                        f"{server.ping_ms} ms" if server.ping_ms > 0 else "—",
                    ]
                )
                row.setData(0, ROLE_SERVER_KEY, server.key)
                row.setToolTip(0, f"{server.hostname} · {server.country}")
                for column in (1, 2, 3, 4):
                    row.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                country_item.addChild(row)

            if query or (country_name.casefold() == "japan" and not favorites_view):
                country_item.setExpanded(True)

        if tree.topLevelItemCount() == 0:
            empty = QTreeWidgetItem(["No servers match this filter."])
            empty.setDisabled(True)
            tree.addTopLevelItem(empty)

    def _current_tree(self) -> QTreeWidget:
        return self.favorite_tree if self.tabs.currentIndex() == 1 else self.country_tree

    def _selected_server(self) -> Server | None:
        tree = self._current_tree()
        selected = tree.selectedItems()
        if not selected:
            return None
        key = selected[0].data(0, ROLE_SERVER_KEY)
        if not key:
            return None
        if key in self.servers:
            return self.servers[key]
        snapshot = self.favorites.get(str(key))
        return Server.from_dict(snapshot) if snapshot else None

    def _update_details(self, *_args: object) -> None:
        if not hasattr(self, "detail_values"):
            return
        selected = self._current_tree().selectedItems()
        if selected and selected[0].data(0, ROLE_COUNTRY):
            self._clear_server_details("Select a server")
            self.favorite_button.setEnabled(False)
            self.connect_button.setEnabled(False)
            self.disconnect_button.setEnabled(False)
            return

        server = self._selected_server()
        if server is None:
            self._clear_server_details("Select a server")
            self.favorite_button.setEnabled(False)
            self.connect_button.setEnabled(False)
            self.disconnect_button.setEnabled(False)
            return

        listed = server.key in self.servers
        values = {
            "country": f"{server.country} ({server.country_code or '—'})",
            "server": server.hostname,
            "ip": server.ip or "—",
            "sessions": format_number(server.sessions),
            "uptime": format_uptime(server.uptime_ms),
            "speed": format_speed(server.speed_bps),
            "ping": f"{server.ping_ms} ms" if server.ping_ms > 0 else "—",
            "score": format_number(server.score),
            "catalog": "Listed · not connection tested" if listed else "Not in latest list",
            "logging": server.log_type or "Not reported",
            "operator": server.operator or "Not reported",
        }
        for key, value in values.items():
            self.detail_values[key].setText(value)
        self.favorite_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.disconnect_button.setEnabled(True)
        self.favorite_button.setText(
            "Remove from favorites" if server.key in self.favorites else "Add to favorites"
        )

    def _clear_server_details(self, prompt: str) -> None:
        for value in self.detail_values.values():
            value.setText("—")
        self.detail_values["server"].setText(prompt)

    def _toggle_favorite(self) -> None:
        server = self._selected_server()
        if server is None:
            return
        if server.key in self.favorites:
            del self.favorites[server.key]
            self._append_log(f"Removed {server.hostname} from favorites.")
        else:
            self.favorites[server.key] = asdict(server)
            self._append_log(f"Added {server.hostname} to favorites.")
        try:
            self._save_favorites()
        except OSError as error:
            QMessageBox.warning(self, "Could not save favorites", str(error))
        self._populate_trees()

    def closeEvent(self, event: object) -> None:
        if self.fetch_thread is not None and self.fetch_thread.isRunning():
            event.ignore()
            if not self._close_after_fetch:
                self._close_after_fetch = True
                self.setEnabled(False)
                self.catalog_status.setText("Finishing the server-list refresh before closing…")
                self.fetch_thread.finished.connect(self.close)
            return
        if self.sentry_thread is not None and self.sentry_thread.isRunning():
            self.sentry_thread.requestInterruption()
            self.sentry_thread.wait(2500)
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORGANIZATION)
    app.setApplicationName(APP_NAME)
    window = ServerBrowser()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
