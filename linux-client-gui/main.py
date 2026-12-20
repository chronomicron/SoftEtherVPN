#!/usr/bin/env python3
"""UI-only VPN Gate server browser prototype for Linux."""

from __future__ import annotations

import csv
import ipaddress
import io
import json
import re
import subprocess
import sys
import urllib.request
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from html.parser import HTMLParser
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

from sentry.client import SentryActionThread, SentryHeartbeatThread, exchange
from sentry.protocol import socket_path as sentry_socket_path


CSV_URL = "https://www.vpngate.net/api/iphone/"
VPNGATE_PAGE_URL = "https://www.vpngate.net/en/"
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
    softether_tcp_port: int = 0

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
            softether_tcp_port=_integer(row.get("SETcpPort")),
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
                softether_tcp_port=int(value.get("softether_tcp_port", 0)),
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


class _VPNGateTableParser(HTMLParser):
    """Collect table rows/cells from VPN Gate's public HTML server list."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag == "tr" and self._row is None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None and self._cell is None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._cell is not None:
                self._row.append(" ".join(" ".join(self._cell).split()))
                self._cell = None
            if self._row:
                self.rows.append(self._row)
            self._row = None


def parse_vpngate_softether_ports(html: str) -> dict[str, int]:
    """Map relay IPv4 addresses to the SoftEther TCP port shown on VPN Gate."""
    parser = _VPNGateTableParser()
    parser.feed(html)
    port_by_ip: dict[str, int] = {}
    ip_pattern = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
    port_pattern = re.compile(r"\bTCP\s*:\s*(\d{1,5})\b", re.IGNORECASE)
    for cells in parser.rows:
        # VPN Gate has changed table markup over time. Find the address in any
        # cell instead of depending on one fixed column number.
        ip_cell_index = next(
            (index for index, cell in enumerate(cells) if ip_pattern.search(cell)),
            None,
        )
        if ip_cell_index is None:
            continue
        ip_match = ip_pattern.search(cells[ip_cell_index])
        if ip_match is None:
            continue
        ip = ip_match.group(0)
        try:
            # Reject malformed addresses before using any scraped value for a connection.
            ip = str(ipaddress.IPv4Address(ip))
        except ValueError:
            continue
        # The SSL-VPN column is the SoftEther listener. Usually its TCP port is
        # in the same cell as the label; some page variants split it into the
        # next cell. If the label was removed from the row markup, use the
        # first TCP endpoint after the IP, which is also the SoftEther listener
        # on VPN Gate's current table format.
        ssl_index = next(
            (
                index
                for index, cell in enumerate(cells)
                if "ssl-vpn" in cell.casefold() or "ssl vpn" in cell.casefold()
            ),
            None,
        )
        start_index = ssl_index if ssl_index is not None else ip_cell_index + 1
        searchable_cells = cells[start_index : min(len(cells), start_index + 3)]
        port_match = next(
            (match for cell in searchable_cells if (match := port_pattern.search(cell))),
            None,
        )
        if port_match is None and ssl_index is not None:
            # Some variants put the column label in the header only.
            port_match = next(
                (
                    match
                    for cell in cells[ip_cell_index + 1 :]
                    if (match := port_pattern.search(cell))
                ),
                None,
            )
        if port_match is None:
            continue
        port = int(port_match.group(1))
        if 1 <= port <= 65535:
            port_by_ip[ip] = port
    return port_by_ip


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


def fetch_softether_ports(url: str = VPNGATE_PAGE_URL) -> dict[str, int]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "SoftEther-Linux-Client-GUI-Preview/0.1", "Accept": "text/html,*/*"},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        raw = response.read()
    return parse_vpngate_softether_ports(raw.decode("utf-8", errors="replace"))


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
    succeeded = Signal(object, str, str)
    failed = Signal(str)

    def __init__(self, catalog_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.catalog_url = catalog_url

    def run(self) -> None:
        try:
            servers = fetch_catalog(self.catalog_url)
            try:
                ports = fetch_softether_ports()
                servers = [
                    replace(server, softether_tcp_port=ports.get(server.ip, server.softether_tcp_port))
                    for server in servers
                ]
                found_ports = sum(server.softether_tcp_port > 0 for server in servers)
                if found_ports:
                    port_summary = (
                        f"VPN Gate webpage provided SoftEther TCP ports for "
                        f"{found_ports:,} of {len(servers):,} catalog servers."
                    )
                else:
                    port_summary = (
                        "VPN Gate webpage returned no usable SoftEther TCP ports; "
                        "connections will check common ports (443, 5555, 992)."
                    )
            except Exception as port_error:
                port_summary = f"SoftEther port lookup failed; using default ports where available ({port_error})."
            fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.succeeded.emit(servers, fetched_at, port_summary)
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
        self.debug_mode = bool(self._setting("logging/debug_enabled", False))
        self._layout_save_timer = QTimer(self)
        self._layout_save_timer.setSingleShot(True)
        self._layout_save_timer.timeout.connect(self._save_ui_state)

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
        self.log_path = self.data_dir / "activity.log"
        self._save_settings()

        self.servers: dict[str, Server] = {}
        self.favorites: dict[str, dict[str, Any]] = {}
        self.fetched_at: str | None = None
        self.fetch_thread: CatalogFetchThread | None = None
        self._close_after_fetch = False
        self.sentry_socket = sentry_socket_path()
        self.sentry_process: subprocess.Popen[bytes] | None = None
        self.sentry_thread: SentryHeartbeatThread | None = None
        self.sentry_action_thread: SentryActionThread | None = None
        self._pending_service_action: str | None = None
        self._pending_connection_action: str | None = None
        self._pending_connection_server: Server | None = None
        self._queued_connect_server: Server | None = None
        self._connected_vpngate = False
        self._last_sentry_state: str | None = None
        self._last_softether_client_state: str | None = None
        self._last_vpn_connection_state: str | None = None
        self._seen_sentry_event_ids: set[str] = set()

        self._load_favorites()
        self._load_cache()
        self._build_ui()
        saved_geometry = self.settings.value("window/geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        self._start_sentry_monitor()
        self._populate_trees()
        self._restore_saved_selection()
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

    def _splitter_sizes(self, key: str, default: list[int]) -> list[int]:
        try:
            values = self.settings.value(key, default, type=list)
            sizes = [int(value) for value in values]
            if len(sizes) == len(default) and all(size > 0 for size in sizes):
                return sizes
        except (TypeError, ValueError):
            pass
        return default

    def _schedule_ui_save(self, *_args: object) -> None:
        self._layout_save_timer.start(300)

    def _save_ui_state(self) -> None:
        if not hasattr(self, "workspace_splitter"):
            return
        selected = self._current_tree().selectedItems()
        selected_key = selected[0].data(0, ROLE_SERVER_KEY) if selected else ""
        self.settings.setValue("view/search_filter", self.search_box.text())
        self.settings.setValue("view/selected_tab", self.tabs.currentIndex())
        self.settings.setValue("view/selected_server", selected_key or "")
        self.settings.setValue("layout/content_splitter_sizes", self.content_splitter.sizes())
        self.settings.setValue("layout/workspace_splitter_sizes", self.workspace_splitter.sizes())
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.sync()

    def _restore_saved_selection(self) -> None:
        key = str(self.settings.value("view/selected_server", ""))
        if not key:
            return
        tree = self._current_tree()
        for index in range(tree.topLevelItemCount()):
            country_item = tree.topLevelItem(index)
            for child_index in range(country_item.childCount()):
                item = country_item.child(child_index)
                if item.data(0, ROLE_SERVER_KEY) == key:
                    country_item.setExpanded(True)
                    tree.setCurrentItem(item)
                    item.setSelected(True)
                    return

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
            "VPN Gate connection is available. System-wide traffic routing and firewall protection "
            "are not verified or managed in this preview."
        )
        explanation.setObjectName("safetyExplanation")
        explanation.setWordWrap(True)
        safety_layout.addWidget(heading)
        safety_layout.addWidget(explanation)

        status_cards = QHBoxLayout()
        status_cards.setSpacing(10)
        self.protection_value, self.protection_detail, self.protection_dot, _ = self._add_safety_card(
            status_cards,
            "VPN PROTECTION",
            "Unavailable",
            "No VPN connection is monitored.",
            "#ffd166",
        )
        self.sentry_value, self.sentry_detail, self.sentry_dot, _ = self._add_safety_card(
            status_cards,
            "SENTRY SERVICE",
            "Starting…",
            "Waiting for the GUI heartbeat.",
            "#b2c2d1",
        )
        self.vpn_value, self.vpn_detail, self.vpn_dot, vpn_card_layout = self._add_safety_card(
            status_cards,
            "SOFTETHER VPN CLIENT",
            "Service state unknown",
            "Starting or stopping the service does not connect a VPN account.",
            "#b2c2d1",
        )
        service_actions = QHBoxLayout()
        service_actions.setSpacing(6)
        self.start_service_button = QPushButton("Start")
        self.start_service_button.setObjectName("serviceControlButton")
        self.start_service_button.clicked.connect(
            lambda _checked=False: self._request_client_service("start_client")
        )
        self.stop_service_button = QPushButton("Stop")
        self.stop_service_button.setObjectName("serviceControlButton")
        self.stop_service_button.clicked.connect(
            lambda _checked=False: self._confirm_stop_softether_service()
        )
        service_actions.addWidget(self.start_service_button)
        service_actions.addWidget(self.stop_service_button)
        vpn_card_layout.addLayout(service_actions)

        self.firewall_value, self.firewall_detail, self.firewall_dot, _ = self._add_safety_card(
            status_cards,
            "FIREWALL",
            "Not managed",
            "No firewall rules are changed.",
            "#b2c2d1",
        )
        safety_layout.addLayout(status_cards)
        layout.addWidget(safety)

        self.content_splitter = QSplitter(Qt.Orientation.Horizontal)

        server_panel = QWidget()
        server_layout = QVBoxLayout(server_panel)
        server_layout.setContentsMargins(0, 0, 4, 0)
        server_heading = QLabel("VPN Gate servers")
        server_heading.setFont(QFont(server_heading.font().family(), 12, QFont.Weight.Bold))
        heading_row = QHBoxLayout()
        heading_row.addWidget(server_heading)
        heading_row.addStretch(1)
        self.refresh_button = QPushButton("Refresh list")
        self.refresh_button.clicked.connect(self.refresh_catalog)
        heading_row.addWidget(self.refresh_button)
        server_layout.addLayout(heading_row)

        controls = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter by country, server name, IP, or operator")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setText(str(self.settings.value("view/search_filter", "")))
        self.search_box.textChanged.connect(self._on_search_changed)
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
        try:
            selected_tab = int(self.settings.value("view/selected_tab", 0))
        except (TypeError, ValueError):
            selected_tab = 0
        selected_tab = max(0, min(1, selected_tab))
        self.tabs.setCurrentIndex(selected_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        server_layout.addWidget(self.tabs, 1)
        self.content_splitter.addWidget(server_panel)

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
        self.favorite_button = QPushButton("Add to favorites")
        self.favorite_button.setEnabled(False)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        action_grid.addWidget(self.favorite_button, 0, 1)
        self.connect_button = QPushButton("Connect")
        self.connect_button.setObjectName("connectButton")
        self.connect_button.setEnabled(False)
        self.connect_button.setToolTip("Connect to the selected VPN Gate server using anonymous authentication.")
        self.connect_button.clicked.connect(lambda _checked=False: self._connect_selected_server())
        action_grid.addWidget(self.connect_button, 1, 0)
        self.disconnect_button = QPushButton("Disconnect")
        self.disconnect_button.setEnabled(False)
        self.disconnect_button.setToolTip("Disconnect the VPN Gate connection managed by this app.")
        self.disconnect_button.clicked.connect(lambda _checked=False: self._disconnect_vpngate())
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
        self.content_splitter.addWidget(details_frame)
        self.content_splitter.setStretchFactor(0, 3)
        self.content_splitter.setStretchFactor(1, 2)
        self.content_splitter.setSizes(
            self._splitter_sizes("layout/content_splitter_sizes", [720, 430])
        )
        self.content_splitter.splitterMoved.connect(self._schedule_ui_save)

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
        clear_log_button.clicked.connect(self._clear_log)
        log_heading_row.addWidget(clear_log_button)
        self.debug_button = QPushButton()
        self.debug_button.setObjectName("debugToggle")
        self.debug_button.setCheckable(True)
        self.debug_button.setChecked(self.debug_mode)
        self._update_debug_button_text()
        self.debug_button.toggled.connect(self._set_debug_mode)
        log_heading_row.addWidget(self.debug_button)
        log_layout.addLayout(log_heading_row)
        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("activityLog")
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(500)
        self.log_output.setPlaceholderText("Application and connection messages will appear here.")
        self._load_activity_log()
        log_layout.addWidget(self.log_output)
        log_panel.setMinimumHeight(125)

        self.workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter.addWidget(self.content_splitter)
        self.workspace_splitter.addWidget(log_panel)
        self.workspace_splitter.setStretchFactor(0, 4)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.setSizes(
            self._splitter_sizes("layout/workspace_splitter_sizes", [500, 180])
        )
        self.workspace_splitter.splitterMoved.connect(self._schedule_ui_save)
        layout.addWidget(self.workspace_splitter, 1)

        self.setCentralWidget(root)
        self._append_log("Ready. VPN Gate Connect uses anonymous authentication; firewall protection is not implemented.")
        self.setStyleSheet(
            "QFrame#previewSafety { background-color: #172638; border: 1px solid #40556d; border-radius: 10px; }"
            "QLabel#safetyHeading { color: #ffffff; }"
            "QLabel#safetyExplanation { color: #e2eaf3; }"
            "QFrame#safetyCard { background-color: #263a50; border: 1px solid #4a627c; border-radius: 7px; }"
            "QFrame#safetyCard QPushButton#serviceControlButton { background-color: #39536e; color: #ffffff; border: 1px solid #7790aa; padding: 4px 10px; font-weight: bold; }"
            "QFrame#safetyCard QPushButton#serviceControlButton:disabled { background-color: #4b5b6b; color: #d8e0e8; }"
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
            "QPushButton#debugToggle:checked { background-color: #8a5a00; color: #ffffff; font-weight: bold; }"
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
    ) -> tuple[QLabel, QLabel, QLabel, QVBoxLayout]:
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
        return value_label, detail_label, dot, card_layout

    def _start_sentry_monitor(self) -> None:
        """Ensure the per-user monitor is present, then begin heartbeats."""
        try:
            exchange(self.sentry_socket, "get_status")
        except (OSError, ValueError):
            monitor = Path(__file__).resolve().parent / "sentry" / "monitor.py"
            try:
                with (self.data_dir / "sentry-process.log").open("ab") as monitor_log:
                    self.sentry_process = subprocess.Popen(
                        [sys.executable, str(monitor), "--socket", str(self.sentry_socket)],
                        stdin=subprocess.DEVNULL,
                        stdout=monitor_log,
                        stderr=subprocess.STDOUT,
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
        client_state = str(status.get("softether_client", "unknown"))
        vpn_state = str(status.get("vpn_connection", "unknown"))
        vpn_detail = str(status.get("vpn_detail", "SoftEther status is not available."))
        if client_state == "running":
            self.vpn_value.setText(
                "Running · VPN connected"
                if vpn_state == "connected"
                else "Running · VPN connecting"
                if vpn_state == "connecting"
                else "Running · VPN disconnected"
                if vpn_state == "disconnected"
                else "Running · VPN status unknown"
            )
            self.vpn_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
        elif client_state == "stopped":
            self.vpn_value.setText("Stopped")
            self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        else:
            self.vpn_value.setText("Service state unknown")
            self.vpn_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
        self.vpn_detail.setText(vpn_detail)
        self._debug_log(
            f"Sentry heartbeat reply: gui={gui_status}, client={client_state}, vpn={vpn_state}, "
            f"uptime={uptime}s, heartbeat_count={count}."
        )

        if self._pending_connection_action is None:
            self._connected_vpngate = vpn_state == "connected"
            self.disconnect_button.setEnabled(self._connected_vpngate)
            if self._connected_vpngate:
                self.protection_value.setText("Unverified")
                self.protection_detail.setText(
                    "The app-managed VPN Gate profile is connected; system routing and firewall protection are not verified."
                )
                self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
            elif vpn_state == "connecting":
                self.protection_value.setText("Connecting")
                self.protection_detail.setText(
                    "SoftEther has not reported an established VPN session yet."
                )
                self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
            elif vpn_state == "disconnected" or client_state == "stopped":
                self.protection_value.setText("Unavailable")
                self.protection_detail.setText(
                    "The app-managed VPN Gate profile is not connected. System routes and firewall are not managed."
                )
                self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")

        if client_state in {"running", "stopped"} and client_state != self._last_softether_client_state:
            self._append_log(f"Sentry detected SoftEther VPN Client service {client_state}.")
        if vpn_state in {"connected", "connecting", "disconnected"} and vpn_state != self._last_vpn_connection_state:
            self._append_log(f"Sentry detected app-managed VPN Gate profile {vpn_state}.")
        self._last_softether_client_state = client_state
        self._last_vpn_connection_state = vpn_state

        events = status.get("sentry_events", [])
        if isinstance(events, list):
            for event in events:
                if not isinstance(event, dict):
                    continue
                event_id = str(event.get("id", ""))
                message = str(event.get("message", "")).strip()
                level = str(event.get("level", "INFO")).upper()
                if not event_id or not message or event_id in self._seen_sentry_event_ids:
                    continue
                if level == "DEBUG" and not self.debug_mode:
                    continue
                self._seen_sentry_event_ids.add(event_id)
                self._append_log(f"Sentry: {message}", level)
            if len(self._seen_sentry_event_ids) > 300:
                self._seen_sentry_event_ids = set(list(self._seen_sentry_event_ids)[-150:])
        if self._last_sentry_state != "online":
            self._append_log("Sentry monitor is running; GUI heartbeat detected.")
            self._last_sentry_state = "online"

    def _on_sentry_unavailable(self, reason: str) -> None:
        self.sentry_value.setText("Not responding")
        self.sentry_detail.setText(f"GUI heartbeat not detected. {reason}")
        self.sentry_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        self._debug_log(f"Sentry heartbeat failure: {reason}")
        if self._last_sentry_state != "offline":
            self._append_log(f"Sentry monitor unavailable: {reason}", "WARN")
            self._last_sentry_state = "offline"

    def _append_log(self, message: str, level: str = "INFO") -> None:
        if not hasattr(self, "log_output"):
            return
        timestamp = datetime.now().astimezone().strftime("%H:%M:%S")
        entry = f"[{timestamp}] {level}: {message}"
        self.log_output.appendPlainText(entry)
        try:
            with self.log_path.open("a", encoding="utf-8") as log_file:
                log_file.write(entry + "\n")
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
            if len(lines) > 500:
                self.log_path.write_text("\n".join(lines[-500:]) + "\n", encoding="utf-8")
        except OSError:
            pass

    def _debug_log(self, message: str) -> None:
        if self.debug_mode:
            self._append_log(message, "DEBUG")

    def _update_debug_button_text(self) -> None:
        if hasattr(self, "debug_button"):
            self.debug_button.setText(f"Debug: {'On' if self.debug_mode else 'Off'}")
            self.debug_button.setToolTip(
                "Show detailed GUI, Sentry, and SoftEther diagnostics in the activity log."
            )

    def _set_debug_mode(self, enabled: bool) -> None:
        self.debug_mode = bool(enabled)
        self.settings.setValue("logging/debug_enabled", self.debug_mode)
        self.settings.sync()
        self._update_debug_button_text()
        self._append_log(f"Debug mode {'enabled' if self.debug_mode else 'disabled'}.")

    def _load_activity_log(self) -> None:
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()[-500:]
        except OSError:
            return
        if lines:
            self.log_output.appendPlainText("\n".join(lines))

    def _clear_log(self) -> None:
        self.log_output.clear()
        try:
            self.log_path.write_text("", encoding="utf-8")
        except OSError:
            pass
        self._debug_log("GUI button click: Clear activity log.")

    def _connect_selected_server(self) -> None:
        server = self._selected_server()
        if server is None:
            return
        self._debug_log(f"GUI button click: Connect selected server {server.hostname} ({server.ip}).")
        if server.key not in self.servers:
            prompt = QMessageBox(self)
            prompt.setIcon(QMessageBox.Icon.Warning)
            prompt.setWindowTitle("Favorite is not in the latest list")
            prompt.setText(f"{server.hostname} is not listed in the latest VPN Gate catalog.")
            prompt.setInformativeText("Refresh the list before trying this server.")
            refresh = prompt.addButton("Refresh list", QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() is refresh:
                self.refresh_catalog()
            return
        if not server.ip:
            QMessageBox.warning(self, "Server address unavailable", "This catalog entry has no IP address.")
            return
        self._request_vpngate_connection(
            server,
            port=server.softether_tcp_port or None,
        )

    def _request_vpngate_connection(
        self,
        server: Server,
        approved_fingerprint: str | None = None,
        port: int | None = None,
    ) -> None:
        if self.sentry_action_thread is not None and self.sentry_action_thread.isRunning():
            return
        self._pending_connection_action = "connect_vpngate"
        self._pending_connection_server = server
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.connect_button.setText("Connecting…")
        selected_port = (
            f" on listed SoftEther TCP port {port}"
            if port is not None
            else " (checking common SoftEther ports)"
        )
        self._append_log(
            f"Asking Sentry to connect to {server.hostname} ({server.ip}) using VPN Gate anonymous defaults{selected_port}."
        )
        if approved_fingerprint is None:
            saved_fingerprint = str(
                self.settings.value(f"trust/vpngate/{server.ip}", "")
            ).strip()
            if saved_fingerprint:
                approved_fingerprint = saved_fingerprint
        payload: dict[str, object] = {"server_ip": server.ip}
        if approved_fingerprint:
            payload["approved_fingerprint"] = approved_fingerprint
        if port is not None:
            payload["port"] = port
        self._debug_log(f"GUI -> Sentry connect_vpngate request: {payload!r}")
        self.sentry_action_thread = SentryActionThread(
            self.sentry_socket,
            "connect_vpngate",
            payload=payload,
            timeout_seconds=130.0,
        )
        self.sentry_action_thread.succeeded.connect(self._on_sentry_action_result)
        self.sentry_action_thread.failed.connect(self._on_sentry_action_failed)
        self.sentry_action_thread.start()

    def _disconnect_vpngate(self) -> None:
        if not self._connected_vpngate or (
            self.sentry_action_thread is not None and self.sentry_action_thread.isRunning()
        ):
            return
        self._debug_log("GUI button click: Disconnect app-managed VPN Gate profile.")
        self._pending_connection_action = "disconnect_vpngate"
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.disconnect_button.setText("Disconnecting…")
        self._append_log("Asking Sentry to disconnect the VPN Gate connection.")
        self.sentry_action_thread = SentryActionThread(
            self.sentry_socket, "disconnect_vpngate", timeout_seconds=30.0
        )
        self.sentry_action_thread.succeeded.connect(self._on_sentry_action_result)
        self.sentry_action_thread.failed.connect(self._on_sentry_action_failed)
        self.sentry_action_thread.start()

    def _confirm_stop_softether_service(self) -> None:
        self._debug_log("GUI button click: Stop SoftEther VPN Client; showing confirmation.")
        answer = QMessageBox.warning(
            self,
            "Stop SoftEther VPN Client?",
            "Stopping the client service will disconnect any active VPN connection.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._request_client_service("stop_client")
        else:
            self._debug_log("User cancelled stopping the SoftEther VPN Client.")

    def _request_client_service(self, action: str) -> None:
        if self.sentry_action_thread is not None and self.sentry_action_thread.isRunning():
            return
        is_start = action == "start_client"
        self._debug_log(f"GUI -> Sentry service request: {action}.")
        self._pending_service_action = action
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setText("Starting…" if is_start else "Start")
        self.stop_service_button.setText("Stop")
        if not is_start:
            self.stop_service_button.setText("Stopping…")
        self._append_log(
            f"Requesting Sentry to {'start' if is_start else 'stop'} the SoftEther VPN Client service. "
            "A system authorization prompt may appear."
        )
        self.sentry_action_thread = SentryActionThread(self.sentry_socket, action)
        self.sentry_action_thread.succeeded.connect(self._on_sentry_action_result)
        self.sentry_action_thread.failed.connect(self._on_sentry_action_failed)
        self.sentry_action_thread.start()

    def _finish_sentry_action(self) -> None:
        self.start_service_button.setEnabled(True)
        self.stop_service_button.setEnabled(True)
        self.start_service_button.setText("Start")
        self.stop_service_button.setText("Stop")
        server = self._selected_server()
        self.connect_button.setEnabled(server is not None and bool(server.ip))
        self.connect_button.setText("Connect")
        self.disconnect_button.setEnabled(self._connected_vpngate)
        self.disconnect_button.setText("Disconnect")
        thread = self.sentry_action_thread
        self.sentry_action_thread = None
        self._pending_service_action = None
        self._pending_connection_action = None
        self._pending_connection_server = None
        if thread is not None:
            thread.deleteLater()

    def _on_sentry_action_result(self, response: dict[str, object]) -> None:
        result = response.get("action_result")
        if not isinstance(result, dict):
            self._on_sentry_action_failed("Sentry returned no action result.")
            return
        self._debug_log(f"GUI <- Sentry action result: {result!r}")
        action = str(result.get("action", self._pending_service_action or "start_client"))
        if action in {"connect_vpngate", "disconnect_vpngate"}:
            self._on_vpngate_action_result(result)
            return
        is_start = action == "start_client"
        message = str(result.get("message", "No details returned."))
        if result.get("ok") is True:
            self.vpn_value.setText("Running" if is_start else "Stopped")
            self.vpn_detail.setText(message)
            self.vpn_dot.setStyleSheet(
                "color: #62d98c; font-size: 13pt;" if is_start else "color: #b2c2d1; font-size: 13pt;"
            )
            self._append_log(
                f"Sentry {'started' if is_start else 'stopped'} the SoftEther VPN Client: {message}"
            )
            if not is_start:
                self._connected_vpngate = False
                self.protection_value.setText("Unavailable")
                self.protection_detail.setText("No VPN connection is monitored.")
                self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
            self._finish_sentry_action()
            queued_server = self._queued_connect_server if is_start else None
            self._queued_connect_server = None
            if queued_server is not None:
                self._request_vpngate_connection(
                    queued_server,
                    port=queued_server.softether_tcp_port or None,
                )
        else:
            self.vpn_value.setText("Start failed" if is_start else "Stop failed")
            self.vpn_detail.setText(message)
            self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
            if is_start:
                self._queued_connect_server = None
            self._append_log(
                f"Sentry could not {'start' if is_start else 'stop'} SoftEther: {message}", "ERROR"
            )
            self._finish_sentry_action()

    def _on_vpngate_action_result(self, result: dict[str, object]) -> None:
        action = str(result.get("action", self._pending_connection_action or "connect_vpngate"))
        message = str(result.get("message", "No details returned."))
        code = str(result.get("code", ""))
        if result.get("ok") is True and action == "connect_vpngate":
            server = self._pending_connection_server
            endpoint = f"{result.get('server_ip', server.ip if server else '')}:{result.get('port', '')}"
            self._connected_vpngate = True
            certificate_fingerprint = str(result.get("certificate_sha256", ""))
            if server is not None and certificate_fingerprint:
                self.settings.setValue(
                    f"trust/vpngate/{server.ip}", certificate_fingerprint
                )
                self.settings.sync()
            self.vpn_value.setText("Running")
            self.vpn_detail.setText(f"VPN Gate session connected: {endpoint}")
            self.vpn_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
            self.protection_value.setText("Unverified")
            self.protection_detail.setText(
                "VPN session connected; traffic routing and firewall protection are not verified."
            )
            self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
            self._append_log(f"Sentry connected to VPN Gate: {message}")
            self._finish_sentry_action()
            return
        if result.get("ok") is True and action == "disconnect_vpngate":
            self._connected_vpngate = False
            self.protection_value.setText("Unavailable")
            self.protection_detail.setText("No VPN connection is monitored.")
            self.protection_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
            self._append_log(f"Sentry disconnected VPN Gate: {message}")
            self._finish_sentry_action()
            return

        server = self._pending_connection_server
        details = str(result.get("details", ""))
        self._append_log(f"VPN Gate connection failed: {message} {details}".strip(), "ERROR")
        self._finish_sentry_action()
        if code in {
            "server_certificate_confirmation_required",
            "server_certificate_changed",
        } and server is not None:
            fingerprint = str(result.get("certificate_sha256", ""))
            port = int(result.get("port", 0))
            pretty_fingerprint = ":".join(
                fingerprint[index:index + 2].upper()
                for index in range(0, len(fingerprint), 2)
            )
            prompt = QMessageBox(self)
            prompt.setIcon(QMessageBox.Icon.Warning)
            if code == "server_certificate_changed":
                prompt.setWindowTitle("VPN Gate certificate changed")
                prompt.setText(
                    f"{server.hostname} is presenting a different certificate than the one you previously trusted."
                )
                old_fingerprint = str(result.get("previous_certificate_sha256", ""))
                old_pretty = ":".join(
                    old_fingerprint[index:index + 2].upper()
                    for index in range(0, len(old_fingerprint), 2)
                )
                prompt.setInformativeText(
                    "A change may be legitimate after a server update, or may indicate impersonation. "
                    f"Previously pinned: {old_pretty or 'unknown'}\nNew SHA-256: {pretty_fingerprint}\n\n"
                    "Assume this relay can observe or log your destinations and traffic that is not "
                    "protected end-to-end (such as by HTTPS). Trusting this certificate does not change that."
                )
            else:
                prompt.setWindowTitle("Trust this VPN Gate server certificate?")
                prompt.setText(
                    f"This is the first connection to {server.hostname}. VPN Gate did not publish a certificate fingerprint to verify against."
                )
                prompt.setInformativeText(
                    f"Server: {server.ip}:{port}\nSHA-256: {pretty_fingerprint}\n\n"
                    "This first-use check cannot independently prove the server's identity. "
                    "Treat this free relay as untrusted: assume its operator can observe or log your destinations "
                    "and traffic that is not protected end-to-end (such as by HTTPS). The certificate will be "
                    "pinned for later connections."
                )
            trust = prompt.addButton("Trust and connect", QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() is trust and fingerprint and 1 <= port <= 65535:
                self._append_log(
                    f"User approved first-use VPN Gate certificate for {server.ip}:{port} (SHA-256 {fingerprint}).",
                    "WARN",
                )
                self._request_vpngate_connection(
                    server,
                    approved_fingerprint=fingerprint,
                    port=port,
                )
            else:
                self._append_log(
                    f"Cancelled connection to {server.hostname}; its certificate was not trusted.",
                    "WARN",
                )
        elif code == "service_not_running" and server is not None:
            prompt = QMessageBox(self)
            prompt.setIcon(QMessageBox.Icon.Warning)
            prompt.setWindowTitle("SoftEther Client is stopped")
            prompt.setText("Start the SoftEther VPN Client service before connecting.")
            prompt.setInformativeText("Start the service now and continue connecting to the selected server?")
            start = prompt.addButton("Start service and connect", QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() is start:
                self._queued_connect_server = server
                self._request_client_service("start_client")
        elif code == "server_unreachable":
            prompt = QMessageBox(self)
            prompt.setIcon(QMessageBox.Icon.Warning)
            prompt.setWindowTitle("VPN Gate connection did not start")
            prompt.setText(message)
            prompt.setInformativeText(
                "Refreshing may update the server's address or SoftEther port. If it still fails, "
                "choose another listed server; the VPN connection was not established."
            )
            refresh = prompt.addButton("Refresh list", QMessageBox.ButtonRole.AcceptRole)
            prompt.addButton("Close", QMessageBox.ButtonRole.RejectRole)
            prompt.exec()
            if prompt.clickedButton() is refresh:
                self.refresh_catalog()
        elif code == "server_certificate_untrusted":
            QMessageBox.warning(
                self,
                "Could not verify VPN Gate server",
                "SoftEther rejected the server certificate, so no VPN connection was established. "
                "This app does not bypass certificate verification.",
            )
        else:
            QMessageBox.warning(self, "VPN connection failed", f"{message}\n\n{details}".strip())

    def _on_sentry_action_failed(self, message: str) -> None:
        self._debug_log(f"GUI <- Sentry transport error: {message}")
        if self._pending_connection_action:
            self._append_log(f"Sentry connection request failed: {message}", "ERROR")
            self._finish_sentry_action()
            QMessageBox.warning(self, "Could not contact Sentry", message)
            return
        action = self._pending_service_action or "start_client"
        is_start = action == "start_client"
        self.vpn_value.setText("Start failed" if is_start else "Stop failed")
        self.vpn_detail.setText(message)
        self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        self._append_log(
            f"Could not reach Sentry to {'start' if is_start else 'stop'} SoftEther: {message}",
            "ERROR",
        )
        self._finish_sentry_action()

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
        self._debug_log("GUI button click: Refresh list.")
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
        self._debug_log(f"GUI changed server sort order to {self.sort_combo.currentData()}.")
        self.settings.setValue("view/sort_order", self.sort_combo.currentData())
        self.settings.sync()
        self._populate_trees()

    def _on_search_changed(self, *_args: object) -> None:
        self._debug_log(f"GUI search filter changed to {self.search_box.text()!r}.")
        self._populate_trees()
        self._schedule_ui_save()

    def _on_tab_changed(self, *_args: object) -> None:
        self._debug_log(f"GUI selected server browser tab: {self.tabs.tabText(self.tabs.currentIndex())}.")
        self._update_details()
        self._schedule_ui_save()

    def _on_catalog_loaded(self, servers: list[Server], fetched_at: str, port_summary: str) -> None:
        self.servers = {server.key: server for server in servers}
        self.fetched_at = fetched_at
        self._refresh_favorite_snapshots()
        try:
            self._write_cache()
            self._save_favorites()
        except OSError as error:
            self.catalog_status.setText(f"List loaded, but local cache could not be saved: {error}")
        self._populate_trees()
        self._restore_saved_selection()
        self._update_catalog_status()
        self._append_log(f"Server list refreshed: {len(servers):,} servers received.")
        if "lookup failed" in port_summary.casefold():
            self._append_log(port_summary, "WARN")
        else:
            self._append_log(port_summary)
        self._debug_log(f"VPN Gate metadata enrichment result: {port_summary}")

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
        self._schedule_ui_save()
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
            "softether_port": str(server.softether_tcp_port) if server.softether_tcp_port else "Not listed",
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
        self.disconnect_button.setEnabled(self._connected_vpngate)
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
        self._debug_log(f"GUI button click: Toggle favorite for {server.hostname} ({server.ip}).")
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
        self._save_ui_state()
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
