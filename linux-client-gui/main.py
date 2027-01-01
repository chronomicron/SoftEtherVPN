#!/usr/bin/env python3
"""UI-only VPN Gate server browser prototype for Linux."""

from __future__ import annotations

import contextlib
import json
import sys
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QProcess, QThread, Qt, QStandardPaths, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSplitter,
    QSystemTrayIcon,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
    QMenu,
)

from catalog import CSV_URL, Server, fetch_catalog, fetch_softether_ports
from favorites import FavoritesModel
from i18n import LANGUAGES, install_translator, settings_path
from formatters import (
    format_number,
    format_speed,
    format_timestamp,
    format_tray_status,
    format_uptime,
    format_vpn_status_detail,
)
from sentry_controller import SentryController, VpnGateActionResult, VpnGateOutcome
from settings_store import SettingsStore
from state import ConnectionPhase, ConnectionStateMachine
from single_instance import SingleInstanceGuard
from storage import CatalogStorage
from widgets.activity_log import ActivityLogPanel
from widgets.connection_prompts import ConnectionPrompts
from widgets.details import ServerDetailsPanel
from widgets.server_browser import ROLE_COUNTRY, ROLE_SERVER_KEY, ServerBrowserPanel
from widgets.safety_dashboard import SafetyDashboard


APP_ORGANIZATION = "SoftEtherVPN"
APP_NAME = "LinuxClientGuiPreview"
SOFTETHER_PROJECT_URL = "https://www.softether.org/About_Us"
SOFTETHER_GITHUB_URL = "https://github.com/SoftEtherVPN/SoftEtherVPN/releases"
GUI_GITHUB_URL = "https://github.com/chronomicron/SoftEtherVPN/releases"
UPDATE_REPOSITORIES = (
    ("SoftEther VPN project", "SoftEtherVPN", "SoftEtherVPN"),
    ("Linux GUI development fork", "chronomicron", "SoftEtherVPN"),
)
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
            fetched_at = datetime.now(UTC).isoformat(timespec="seconds")
            self.succeeded.emit(servers, fetched_at, port_summary)
        except Exception as error:  # surfaced in the UI; last good cache is retained
            self.failed.emit(str(error))


class GithubUpdateCheckThread(QThread):
    completed = Signal(object)

    def run(self) -> None:
        results: list[dict[str, str]] = []
        for label, owner, repository in UPDATE_REPOSITORIES:
            url = f"https://api.github.com/repos/{owner}/{repository}/releases/latest"
            request = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "SoftEtherVPN-Linux-GUI",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=8.0) as response:
                    payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("GitHub returned an invalid release response.")
                tag = payload.get("tag_name")
                page = payload.get("html_url")
                published = payload.get("published_at")
                if not isinstance(tag, str) or not isinstance(page, str):
                    raise ValueError("GitHub release metadata was incomplete.")
                results.append({
                    "label": label,
                    "tag": tag,
                    "url": page,
                    "published": published if isinstance(published, str) else "",
                })
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    results.append({"label": label, "error_kind": "not_found"})
                else:
                    results.append({
                        "label": label,
                        "error_kind": "http",
                        "error_code": str(error.code),
                    })
            except (OSError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
                results.append({"label": label, "error": str(error)})
        self.completed.emit(results)


class ServerBrowser(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.connection_prompts = ConnectionPrompts(self)
        self.setWindowTitle(self.tr("SoftEther VPN — Server Browser Preview"))
        self.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "softether-gui-icon.png")))
        self.resize(1180, 760)
        self.setMinimumSize(760, 520)
        self._setup_system_tray()

        self.settings_path = settings_path()
        self.config_dir = self.settings_path.parent
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.settings_store = SettingsStore(self.settings_path)
        self.debug_mode = bool(self._setting("logging/debug_enabled", False))
        self.auto_firewall_enabled = bool(
            self._setting("firewall/auto_enable_after_connect", False)
        )
        self._last_vpngate_server = self._load_last_vpngate_server()
        self._auto_firewall_attempt_key: str | None = None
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
        self.storage = CatalogStorage(self.data_dir)
        self.log_path = self.data_dir / "activity.log"
        self._save_settings()

        self.servers: dict[str, Server] = {}
        self.favorites = FavoritesModel(self.storage)
        self._pending_favorite_notes: dict[str, str] = {}
        self._pending_favorite_labels: dict[str, str] = {}
        self._favorite_note_save_timer = QTimer(self)
        self._favorite_note_save_timer.setSingleShot(True)
        self._favorite_note_save_timer.timeout.connect(self._flush_pending_favorite_edits)
        self.fetched_at: str | None = None
        self.fetch_thread: CatalogFetchThread | None = None
        self._close_after_fetch = False
        self.connection_state = ConnectionStateMachine()
        self.sentry_controller = SentryController(self.data_dir, self.connection_state, self)
        self.sentry_controller.status_received.connect(self._on_sentry_status)
        self.sentry_controller.unavailable.connect(self._on_sentry_unavailable)
        self.sentry_controller.service_action_result.connect(self._on_service_action_result)
        self.sentry_controller.vpngate_action_result.connect(self._on_vpngate_action_result)
        self.sentry_controller.lab_action_result.connect(self._on_lab_action_result)
        self.sentry_controller.firewall_action_result.connect(self._on_firewall_action_result)
        self.sentry_controller.action_failed.connect(self._on_sentry_action_failed)
        self.sentry_controller.lifecycle_event.connect(self._on_sentry_lifecycle_event)
        self.sentry_controller.queued_connect_ready.connect(self._resume_queued_connection)
        self._last_sentry_state: str | None = None
        self._seen_sentry_event_ids: set[str] = set()
        self._last_logged_phase: ConnectionPhase | None = None
        self._last_sentry_status: dict[str, object] = {}
        self._firewall_action_pending = False
        self._lab_action_pending = False

        self._load_cache()
        self._build_ui()
        self._sync_connection_phase(log_transition=False)
        saved_geometry = self.settings_store.value("window/geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        self.sentry_controller.start()
        self._populate_trees()
        self._restore_saved_selection()
        self._update_catalog_status()
        self._update_details()

        if self.refresh_on_startup:
            QTimer.singleShot(250, self.refresh_catalog)

    def _setting(self, key: str, default: Any) -> Any:
        return self.settings_store.get_or_create(key, default)

    def _load_last_vpngate_server(self) -> Server | None:
        ip = str(self.settings_store.value("connection/last_server_ip", "")).strip()
        hostname = str(self.settings_store.value("connection/last_server_hostname", "")).strip()
        if not ip or not hostname:
            return None
        try:
            port = int(self.settings_store.value("connection/last_server_port", 0))
        except (TypeError, ValueError):
            port = 0
        return Server(
            hostname=hostname,
            ip=ip,
            country=str(self.settings_store.value("connection/last_server_country", "Unknown")),
            country_code=str(self.settings_store.value("connection/last_server_country_code", "")),
            softether_tcp_port=port,
        )

    def _remember_vpngate_server(self, server: Server) -> None:
        self._last_vpngate_server = server
        for key, value in (
            ("connection/last_server_ip", server.ip),
            ("connection/last_server_hostname", server.hostname),
            ("connection/last_server_port", server.softether_tcp_port),
            ("connection/last_server_country", server.country),
            ("connection/last_server_country_code", server.country_code),
        ):
            self.settings_store.set_value(key, value)
        self.settings_store.sync()

    def _setup_system_tray(self) -> None:
        self.tray_icon: QSystemTrayIcon | None = None
        self.tray_status_action: QAction | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self.windowIcon()
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip(self.tr("SoftEther VPN — Server Browser"))
        menu = QMenu(self)
        status_action = QAction(self.tr("VPN status: waiting for Sentry"), menu)
        status_action.setEnabled(False)
        menu.addAction(status_action)
        menu.addSeparator()
        show_action = QAction(self.tr("Show SoftEther VPN"), menu)
        show_action.setToolTip(self.tr("Bring the VPN server browser window to the front."))
        show_action.triggered.connect(self._restore_from_tray)
        menu.addAction(show_action)
        menu.addSeparator()
        quit_action = QAction(self.tr("Quit"), menu)
        quit_action.setToolTip(self.tr("Close the GUI. Managed Sentry shutdown cleanup will run."))
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray
        self.tray_status_action = status_action

    def _translated_status_label(self, value: object) -> str:
        raw = str(value).strip().lower()
        labels = {
            "active": "Active",
            "alive": "Alive",
            "connecting": "Connecting",
            "connected": "Connected",
            "disconnected": "Disconnected",
            "guarded": "Guarded",
            "idle": "Idle",
            "inactive": "Inactive",
            "not_managed": "Not managed",
            "not configured": "Not configured",
            "restored": "Restored",
            "running": "Running",
            "stopped": "Stopped",
            "unavailable": "Unavailable",
            "unknown": "Unknown",
        }
        return self.tr(labels.get(raw, "Unknown"))

    def _update_tray_status(self, status: dict[str, object] | None = None) -> None:
        if self.tray_status_action is None:
            return
        values = status or {}
        vpn_status = values.get("vpn_connection", self.connection_state.vpn_status)
        server_ip = values.get("vpn_server_ip") or self.connection_state.active_server_ip
        route_status = values.get("route_status", "not_managed")
        dns_status = values.get("dns_status", "not_managed")
        summary = format_tray_status(vpn_status, server_ip, route_status, dns_status)
        self.tray_status_action.setText(summary)
        if self.tray_icon is not None:
            short_server = f" · {server_ip}" if server_ip else ""
            self.tray_icon.setToolTip(
                self.tr('SoftEther VPN — {0}{1}').format(
                    self._translated_status_label(vpn_status), short_server
                )
            )

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        tray_icon = getattr(self, "tray_icon", None)
        if (
            event.type() == QEvent.Type.WindowStateChange
            and self.isMinimized()
            and tray_icon is not None
            and tray_icon.isVisible()
        ):
            self.hide()

    def _save_settings(self) -> None:
        self.settings_store.set_value("catalog/url", self.catalog_url)
        self.settings_store.set_value("catalog/refresh_on_startup", self.refresh_on_startup)
        self.settings_store.set_value("paths/data_directory", str(self.data_dir))
        self.settings_store.sync()

    def _splitter_sizes(self, key: str, default: list[int]) -> list[int]:
        try:
            values = self.settings_store.value(key, default, value_type=list)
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
        self.settings_store.set_value("view/search_filter", self.search_box.text())
        self.settings_store.set_value("view/selected_tab", self.tabs.currentIndex())
        self.settings_store.set_value("view/selected_server", selected_key or "")
        self.settings_store.set_value("layout/content_splitter_sizes", self.content_splitter.sizes())
        self.settings_store.set_value("layout/workspace_splitter_sizes_v2", self.workspace_splitter.sizes())
        self.settings_store.set_value("window/geometry", self.saveGeometry())
        self.settings_store.sync()

    def _restore_saved_selection(self) -> None:
        key = str(self.settings_store.value("view/selected_server", ""))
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

        layout.addWidget(self._build_safety_panel())

        self.content_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.content_splitter.setHandleWidth(8)
        self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.addWidget(
            self._make_scroll_area(self._build_server_browser_panel(), "serverBrowserScroll")
        )
        self.content_splitter.addWidget(
            self._make_scroll_area(self._build_details_panel(), "serverDetailsScroll")
        )
        self.content_splitter.setStretchFactor(0, 3)
        self.content_splitter.setStretchFactor(1, 2)
        self.content_splitter.setSizes(
            self._splitter_sizes("layout/content_splitter_sizes", [720, 430])
        )
        self.content_splitter.splitterMoved.connect(self._schedule_ui_save)

        self.workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter.setObjectName("workspaceSplitter")
        self.workspace_splitter.setHandleWidth(9)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.addWidget(self.content_splitter)
        self.workspace_splitter.addWidget(self._build_activity_log_panel())
        self.content_splitter.setMinimumHeight(120)
        self.activity_log_panel.setMinimumHeight(120)
        self.workspace_splitter.setStretchFactor(0, 3)
        self.workspace_splitter.setStretchFactor(1, 2)
        self.workspace_splitter.setSizes(
            self._splitter_sizes("layout/workspace_splitter_sizes_v2", [360, 260])
        )
        self.workspace_splitter.splitterMoved.connect(self._schedule_ui_save)
        layout.addWidget(self.workspace_splitter, 1)

        self.setCentralWidget(root)
        self.restart_requested = False
        self._shutdown_pending = False
        self._managed_shutdown_complete = False
        self._shutdown_process: QProcess | None = None
        self.update_check_thread: GithubUpdateCheckThread | None = None
        self.update_check_action: QAction | None = None
        self._close_after_update_check = False
        self._build_application_menu()
        self._build_language_menu()
        self._build_about_menu()
        self._build_lab_debug_menu()
        self._append_log(self.tr("Ready. VPN Gate Connect uses anonymous authentication. The managed Sentry service offers an opt-in connected-state firewall; boot-time lockdown is not implemented."))
        self.setStyleSheet(
            "QFrame#previewSafety { background-color: #172638; border: 1px solid #40556d; border-radius: 10px; }"
            "QLabel#safetyHeading { color: #ffffff; }"
            "QLabel#safetyExplanation { color: #e2eaf3; }"
            "QFrame#safetyCard { background-color: #263a50; border: 1px solid #4a627c; border-radius: 7px; }"
            "QFrame#safetyCard QPushButton#serviceControlButton { background-color: #39536e; color: #ffffff; border: 1px solid #7790aa; padding: 4px 10px; font-weight: bold; }"
            "QFrame#safetyCard QPushButton#serviceControlButton:disabled { background-color: #4b5b6b; color: #d8e0e8; }"
            "QLabel#safetyCardTitle { color: #bdcde0; font-size: 9pt; font-weight: bold; }"
            "QCheckBox#autoFirewallCheckbox { color: #e2eaf3; }"
            "QLabel#safetyCardValue { color: #ffffff; font-size: 11pt; font-weight: bold; }"
            "QLabel#safetyCardDetail { color: #e2eaf3; font-size: 9pt; }"
            "QPlainTextEdit#safetyCardDetail { background-color: #263a50; color: #e2eaf3; border: none; font-size: 9pt; padding: 0; }"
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
            "QSplitter::handle:vertical { background-color: #50657a; height: 9px; }"
            "QSplitter::handle:horizontal { background-color: #50657a; width: 8px; }"
            "QScrollArea#serverBrowserScroll, QScrollArea#serverDetailsScroll { border: none; background: transparent; }"
        )

    def _build_application_menu(self) -> None:
        menu = self.menuBar().addMenu(self.tr("Application"))
        menu.setToolTip(self.tr("Restart, shut down the managed VPN stack, or quit the GUI."))
        restart_action = QAction(self.tr("Restart GUI"), menu)
        restart_action.setToolTip(
            self.tr("Close the current GUI cleanly and launch one fresh instance.")
        )
        restart_action.triggered.connect(self._request_gui_restart)
        menu.addAction(restart_action)
        menu.addSeparator()
        shutdown_action = QAction(self.tr("Shutdown VPN & Sentry"), menu)
        shutdown_action.setToolTip(
            self.tr("Disconnect and clean up the managed VPN, firewall, network settings, and Sentry service.")
        )
        shutdown_action.triggered.connect(self._shutdown_managed_stack)
        menu.addAction(shutdown_action)
        quit_action = QAction(self.tr("Quit"), menu)
        quit_action.setToolTip(self.tr("Close the GUI. Managed Sentry shutdown cleanup will run."))
        quit_action.triggered.connect(self.close)
        menu.addAction(quit_action)

    def _build_about_menu(self) -> None:
        menu = self.menuBar().addMenu(self.tr("About"))
        menu.setToolTip(self.tr("Project background, development credit, license, and release information."))
        about_action = QAction(self.tr("About SoftEther VPN GUI"), menu)
        about_action.setToolTip(self.tr("Read what this GUI is and how it relates to the SoftEther VPN project."))
        about_action.triggered.connect(self._show_about)
        menu.addAction(about_action)
        project_action = QAction(self.tr("SoftEther VPN Project"), menu)
        project_action.setToolTip(self.tr("Open the official SoftEther VPN project information page."))
        project_action.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(SOFTETHER_PROJECT_URL))
        )
        menu.addAction(project_action)
        developer_action = QAction(self.tr("GUI Development"), menu)
        developer_action.setToolTip(self.tr("View the community development credit for this Linux GUI."))
        developer_action.triggered.connect(self._show_gui_development)
        menu.addAction(developer_action)
        license_action = QAction(self.tr("License"), menu)
        license_action.setToolTip(self.tr("View the Apache License 2.0 terms used by this repository."))
        license_action.triggered.connect(self._show_license)
        menu.addAction(license_action)
        menu.addSeparator()
        self.update_check_action = QAction(self.tr("Check for Updates"), menu)
        self.update_check_action.setToolTip(self.tr("Check published GitHub releases for SoftEther VPN and this GUI. This does not install updates."))
        self.update_check_action.triggered.connect(self._check_for_updates)
        menu.addAction(self.update_check_action)

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            self.tr("About SoftEther VPN GUI"),
            self.tr(
                "An independent Linux GUI prototype for the SoftEther VPN Client. "
                "SoftEther VPN began as Daiyuu Nobori's research work at the University of Tsukuba. "
                "This GUI is a community-developed companion and is not an official SoftEther VPN Project application."
            ),
        )

    def _show_gui_development(self) -> None:
        QMessageBox.information(
            self,
            self.tr("GUI Development"),
            self.tr(
                "Linux GUI development: chronomicron. This is an independent community project built around the existing SoftEther VPN Client."
            ),
        )

    def _show_license(self) -> None:
        candidates = (
            Path(__file__).resolve().parents[1] / "LICENSE",
            Path("/usr/share/doc/softether-gui/LICENSE"),
        )
        license_text = self.tr("The full Apache License 2.0 text is available from the project repository.")
        for candidate in candidates:
            try:
                if candidate.is_file():
                    license_text = candidate.read_text(encoding="utf-8")
                    break
            except OSError:
                continue
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr("Apache License 2.0"))
        dialog.resize(720, 560)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(dialog)
        text.setReadOnly(True)
        text.setPlainText(license_text)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=dialog)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec()

    def _check_for_updates(self) -> None:
        if self.update_check_thread is not None and self.update_check_thread.isRunning():
            return
        self._append_log(self.tr("Checking GitHub release information for SoftEther VPN and this GUI."))
        if self.update_check_action is not None:
            self.update_check_action.setEnabled(False)
        thread = GithubUpdateCheckThread(self)
        self.update_check_thread = thread
        thread.completed.connect(self._show_update_results)
        thread.finished.connect(self._update_check_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def _update_check_finished(self) -> None:
        if self.update_check_thread is not None and not self.update_check_thread.isRunning():
            self.update_check_thread = None

    def _show_update_results(self, value: object) -> None:
        if self.update_check_action is not None:
            self.update_check_action.setEnabled(True)
        entries = value if isinstance(value, list) else []
        message_lines: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_label = str(entry.get("label", ""))
            label = {
                "SoftEther VPN project": self.tr("SoftEther VPN project"),
                "Linux GUI development fork": self.tr("Linux GUI development fork"),
            }.get(raw_label, self.tr("Repository"))
            if isinstance(entry.get("error"), str):
                error_template = self.tr("Update check failed: {details}")
                message_lines.append(
                    f"{label}: {error_template.format(details=entry['error'])}"
                )
                continue
            if entry.get("error_kind") == "not_found":
                not_found_message = self.tr("No published release was found.")
                message_lines.append(f"{label}: {not_found_message}")
                continue
            if entry.get("error_kind") == "http":
                error_template = self.tr("GitHub returned HTTP {code}.")
                message_lines.append(
                    f"{label}: {error_template.format(code=entry.get('error_code', ''))}"
                )
                continue
            tag = str(entry.get("tag", self.tr("unknown")))
            published = str(entry.get("published", ""))
            url = str(entry.get("url", ""))
            message_lines.append(
                f'<b>{label}</b>: {tag}'
                + (f" · {published}" if published else "")
                + (f'<br><a href="{url}">{url}</a>' if url else "")
            )
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("GitHub Update Check"))
        box.setIcon(QMessageBox.Icon.Information)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText("<br><br>".join(message_lines) if message_lines else self.tr("No update information was returned."))
        box.setInformativeText(
            self.tr(
                "This check reports published releases. It does not install source code or replace SoftEther components."
            )
        )
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        box.setStandardButtons(QMessageBox.StandardButton.Close)
        box.exec()

    def _request_gui_restart(self) -> None:
        self.restart_requested = True
        if not self.close() and not self._close_after_fetch:
            self.restart_requested = False

    def _build_language_menu(self) -> None:
        menu = self.menuBar().addMenu(self.tr("Language"))
        menu.setToolTip(self.tr("Choose the language used for GUI controls and app messages."))
        group = QActionGroup(menu)
        group.setExclusive(True)
        selected = str(self.settings_store.value("ui/language", "system"))
        menu_labels = {
            "system": self.tr("Use system language"),
            "en": self.tr("English"),
            "fr": self.tr("French"),
            "ja": self.tr("Japanese"),
        }
        for code, label in menu_labels.items():
            action = QAction(label, menu)
            action.setCheckable(True)
            action.setChecked(code == selected)
            action.setData(code)
            action.setToolTip(self.tr("Select {language} and restart the GUI to apply it.").format(language=label))
            group.addAction(action)
            menu.addAction(action)
        group.triggered.connect(self._change_language)

    def _change_language(self, action: QAction) -> None:
        language = str(action.data())
        if language not in LANGUAGES:
            return
        self.settings_store.set_value("ui/language", language)
        self.settings_store.sync()
        prompt = QMessageBox(self)
        prompt.setWindowTitle(self.tr("Language setting saved"))
        prompt.setText(self.tr("Restart the GUI now to apply the selected language?"))
        restart_button = prompt.addButton(
            self.tr("Restart now"), QMessageBox.ButtonRole.AcceptRole
        )
        cancel_button = prompt.addButton(
            self.tr("Cancel"), QMessageBox.ButtonRole.RejectRole
        )
        prompt.setDefaultButton(cancel_button)
        prompt.exec()
        if prompt.clickedButton() is restart_button:
            self._request_gui_restart()

    def _build_lab_debug_menu(self) -> None:
        menu = self.menuBar().addMenu(self.tr("VM Lab Debug"))
        menu.setToolTip(self.tr("Development-only controls for the preconfigured isolated VM lab VPN account."))
        self.lab_debug_status_action = QAction(self.tr("VM lab profile: checking…"), menu)
        self.lab_debug_status_action.setEnabled(False)
        self.lab_debug_status_action.setToolTip(self.tr("Shows the observed state of the fixed VM lab account."))
        menu.addAction(self.lab_debug_status_action)
        menu.addSeparator()
        self.lab_connect_action = QAction(self.tr("Connect to lab server"), menu)
        self.lab_connect_action.setToolTip(
            self.tr("Development-only connection to the isolated VM lab using the existing lab-ipv6 account. Sentry will not change routes or DNS.")
        )
        self.lab_connect_action.triggered.connect(
            lambda: self._request_lab_debug_action("connect_lab")
        )
        menu.addAction(self.lab_connect_action)
        self.lab_disconnect_action = QAction(self.tr("Disconnect from lab server"), menu)
        self.lab_disconnect_action.setToolTip(
            self.tr("Disconnect only the pre-created lab-ipv6 profile. Manually added routes are not removed.")
        )
        self.lab_disconnect_action.setEnabled(False)
        self.lab_disconnect_action.triggered.connect(
            lambda: self._request_lab_debug_action("disconnect_lab")
        )
        menu.addAction(self.lab_disconnect_action)

    def _make_scroll_area(self, widget: QWidget, object_name: str) -> QScrollArea:
        area = QScrollArea(self)
        area.setObjectName(object_name)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setWidget(widget)
        return area

    def _build_server_browser_panel(self) -> QWidget:
        try:
            selected_tab = int(self.settings_store.value("view/selected_tab", 0))
        except (TypeError, ValueError):
            selected_tab = 0
        panel = ServerBrowserPanel(
            search_text=str(self.settings_store.value("view/search_filter", "")),
            sort_order=str(self._setting("view/sort_order", "speed")),
            sort_descending=bool(
                self._setting(
                    "view/sort_descending",
                    str(self._setting("view/sort_order", "speed")) in {"speed", "score"},
                )
            ),
            selected_tab=selected_tab,
            parent=self,
        )
        panel.refresh_requested.connect(self.refresh_catalog)
        panel.search_changed.connect(self._on_search_changed)
        panel.sort_changed.connect(self._on_sort_changed)
        panel.tab_changed.connect(self._on_tab_changed)
        panel.selection_changed.connect(self._update_details)
        self.server_browser_panel = panel
        self.refresh_button = panel.refresh_button
        self.search_box = panel.search_box
        self.sort_combo = panel.sort_combo
        self.sort_direction_button = panel.sort_direction_button
        self.catalog_status = panel.catalog_status
        self.tabs = panel.tabs
        self.country_tree = panel.country_tree
        self.favorite_tree = panel.favorite_tree
        return panel

    def _build_activity_log_panel(self) -> QFrame:
        panel = ActivityLogPanel(self.debug_mode, self)
        panel.clear_requested.connect(self._clear_log)
        panel.debug_toggled.connect(self._set_debug_mode)
        self.debug_button = panel.debug_button
        self.log_output = panel.log_output
        self.activity_log_panel = panel
        self._update_debug_button_text()
        self._load_activity_log()
        return panel

    def _build_details_panel(self) -> QFrame:
        panel = ServerDetailsPanel(self)
        panel.favorite_requested.connect(self._toggle_favorite)
        panel.connect_requested.connect(self._connect_selected_server)
        panel.disconnect_requested.connect(self._disconnect_vpngate)
        panel.reconnect_requested.connect(self._reconnect_last_server)
        panel.note_edited.connect(self._on_favorite_note_edited)
        panel.label_edited.connect(self._on_favorite_label_edited)
        self.favorite_button = panel.favorite_button
        self.connect_button = panel.connect_button
        self.disconnect_button = panel.disconnect_button
        self.detail_values = panel.detail_values
        self.details_panel = panel
        panel.reconnect_button.setVisible(self._last_vpngate_server is not None)
        return panel

    def _build_safety_panel(self) -> QFrame:
        panel = SafetyDashboard(self)
        panel.start_service_requested.connect(
            lambda: self._request_client_service("start_client")
        )
        panel.stop_service_requested.connect(self._confirm_stop_softether_service)
        panel.firewall_enable_requested.connect(self._enable_connected_firewall)
        panel.firewall_release_requested.connect(self._release_connected_firewall)
        panel.firewall_repair_requested.connect(self._repair_connected_firewall)
        panel.reset_managed_state_requested.connect(self._reset_managed_state)
        panel.auto_firewall_toggled.connect(self._set_auto_firewall_enabled)
        for name in (
            "sentry_value", "sentry_detail", "sentry_dot",
            "vpn_value", "vpn_detail", "vpn_dot",
            "firewall_value", "firewall_detail", "firewall_dot",
            "start_service_button", "stop_service_button",
        ):
            setattr(self, name, getattr(panel, name))
        self.safety_dashboard = panel
        panel.set_auto_firewall_checked(self.auto_firewall_enabled)
        return panel

    def _on_sentry_status(self, status: dict[str, object]) -> None:
        previous_firewall_status = self._last_sentry_status.get("firewall_status")
        previous_vpn_status = self._last_sentry_status.get("vpn_connection")
        current_firewall_status = status.get("firewall_status", "unknown")
        if previous_firewall_status == "active" and current_firewall_status != "active":
            level = "ERROR" if current_firewall_status == "inactive" else "WARN"
            detail = str(status.get("firewall_detail", "Firewall status changed."))
            self._append_log(
                self.tr('Sentry firewall status changed from Active to {0}. {1}').format(
                    self._translated_status_label(current_firewall_status), detail
                ),
                level,
            )
        elif previous_firewall_status == "unknown" and current_firewall_status == "active":
            self._append_log(self.tr("Sentry firewall status is Active again after recovery."))
        self._last_sentry_status = dict(status)
        self._update_lab_debug_status(
            str(status.get("lab_vpn_connection", "unknown")),
            str(status.get("lab_vpn_detail", "VM lab profile status is unknown.")),
        )
        gui_status = status.get("gui", "unknown")
        gui_instance_id = str(status.get("gui_instance_id", "unknown"))
        gui_pid = status.get("gui_pid", "unknown")
        gui_process_alive = status.get("gui_process_alive")
        gui_process_text = self.tr(
            "alive"
            if gui_process_alive is True
            else "not found"
            if gui_process_alive is False
            else "unknown"
        )
        count = status.get("heartbeat_count", 0)
        uptime = status.get("uptime_seconds", 0)
        self.sentry_value.setText(self.tr("Running · Connected"))
        self.sentry_detail.setText(
            self.tr('GUI heartbeat: {0} · process {1} · instance {2} · PID {3} · {4} received · {5}s uptime').format(
                self._translated_status_label(gui_status), gui_process_text,
                gui_instance_id[:8], gui_pid, count, uptime
            )
        )
        self.sentry_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
        client_state = str(status.get("softether_client", "unknown"))
        vpn_state = str(status.get("vpn_connection", "unknown"))
        vpn_detail = str(status.get("vpn_detail", "SoftEther status is not available."))
        if client_state == "running":
            self.vpn_value.setText(
                self.tr("Running · VPN connected")
                if vpn_state == "connected"
                else self.tr("Running · VPN connecting")
                if vpn_state == "connecting"
                else self.tr("Running · VPN disconnected")
                if vpn_state == "disconnected"
                else self.tr("Running · VPN status unknown")
            )
            self.vpn_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
        elif client_state == "stopped":
            self.vpn_value.setText(self.tr("Stopped"))
            self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        else:
            self.vpn_value.setText(self.tr("Service state unknown"))
            self.vpn_dot.setStyleSheet("color: #ffd166; font-size: 13pt;")
        self.vpn_detail.setPlainText(
            format_vpn_status_detail(
                vpn_detail,
                status.get("dhcp_status", "not_managed"),
                status.get("dhcp_interface"),
                status.get("dhcp_address"),
                status.get("dhcp_detail", ""),
                status.get("route_status", "not_managed"),
                status.get("dns_status", "not_managed"),
                status.get("firewall_status", "not_managed"),
            )
        )
        self.safety_dashboard.show_firewall_status(
            str(status.get("firewall_status", "unknown")),
            str(status.get("firewall_detail", "Firewall status is unknown.")),
            enable_available=status.get("firewall_enable_available") is True,
            release_available=status.get("firewall_release_available") is True,
            repair_available=status.get("firewall_repair_available") is True,
            pending=self._firewall_action_pending,
        )
        reconnect_available = (
            current_firewall_status == "active" and self._last_vpngate_server is not None
        )
        self.details_panel.reconnect_button.setVisible(reconnect_available)
        self.details_panel.reconnect_button.setEnabled(
            reconnect_available and not self.sentry_controller.busy
        )
        self._debug_log(
            self.tr('Sentry heartbeat reply: gui={0}, gui_instance={1}, gui_pid={2}, gui_process_alive={3}, client={4}, vpn={5}, uptime={6}s, heartbeat_count={7}.').format(gui_status, gui_instance_id[:8], gui_pid, gui_process_alive, client_state, vpn_state, uptime, count)
        )

        previous_active_server_ip = self.connection_state.active_server_ip
        reported_server_ip = str(status.get("vpn_server_ip", "")).strip() or None
        network_guarded = any(
            str(status.get(key, "")) == "guarded"
            for key in ("dhcp_status", "route_status", "dns_status")
        )
        client_changed, vpn_changed = self.connection_state.observe(
            client_state,
            vpn_state,
            reported_server_ip,
            network_guarded=network_guarded,
        )
        self._update_tray_status(status)
        if previous_active_server_ip != self.connection_state.active_server_ip:
            self._populate_trees()
        self._sync_connection_phase("Sentry heartbeat")
        if not self.connection_state.connection_action_pending:
            self.disconnect_button.setEnabled(self.connection_state.disconnect_available)
            self.disconnect_button.setText(
                self.tr("Clear Guard") if self.connection_state.network_guarded else self.tr("Disconnect")
            )

        if client_changed:
            self._append_log(
                self.tr('Sentry detected SoftEther VPN Client service {0}.').format(
                    self._translated_status_label(client_state)
                )
            )
        if vpn_changed:
            self._append_log(
                self.tr('Sentry detected app-managed VPN Gate profile {0}.').format(
                    self._translated_status_label(vpn_state)
                )
            )
            if vpn_state == "disconnected":
                self._auto_firewall_attempt_key = None
                if previous_vpn_status == "connected" and current_firewall_status == "active":
                    self._notify_user(
                        self.tr("VPN connection lost"),
                        self.tr("The Sentry firewall is still active and blocking direct traffic."),
                    )
                    choice = self.connection_prompts.choose_after_vpn_loss_with_firewall()
                    if choice == "reconnect":
                        self._reconnect_last_server()
                    elif choice == "release":
                        self._request_firewall_action("release_firewall", require_confirmation=False)

        self._maybe_auto_enable_firewall(status)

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
                self._append_log(self.tr('Sentry: {0}').format(message), level)
            if len(self._seen_sentry_event_ids) > 300:
                self._seen_sentry_event_ids = set(list(self._seen_sentry_event_ids)[-150:])
        if self._last_sentry_state != "online":
            self._append_log(self.tr("Sentry monitor is running; GUI heartbeat detected."))
            self._last_sentry_state = "online"

    def _on_sentry_unavailable(self, reason: str) -> None:
        self.sentry_value.setText(self.tr("Not responding"))
        self.sentry_detail.setText(self.tr('GUI heartbeat not detected. {0}').format(reason))
        self.sentry_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        self.safety_dashboard.show_firewall_status(
            "unknown",
            f"Firewall status is unknown because Sentry is unavailable: {reason}",
            pending=self._firewall_action_pending,
        )
        self._update_tray_status({"vpn_connection": "unknown"})
        self._update_lab_debug_status("unknown", f"Sentry is unavailable: {reason}")
        self._debug_log(self.tr('Sentry heartbeat failure: {0}').format(reason))
        if self._last_sentry_state != "offline":
            self._append_log(self.tr('Sentry monitor unavailable: {0}').format(reason), "WARN")
            self._last_sentry_state = "offline"

    def _notify_user(self, title: str, message: str) -> None:
        if self.tray_icon is not None and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                title,
                message,
                QSystemTrayIcon.MessageIcon.Warning,
                10000,
            )

    def _set_auto_firewall_enabled(self, enabled: bool) -> None:
        self.auto_firewall_enabled = enabled
        self.settings_store.set_value("firewall/auto_enable_after_connect", enabled)
        self.settings_store.sync()
        self._append_log(
            self.tr("Automatic connected-state firewall enable is on.")
            if enabled
            else self.tr("Automatic connected-state firewall enable is off.")
        )
        if enabled:
            self._maybe_auto_enable_firewall(self._last_sentry_status)

    def _maybe_auto_enable_firewall(self, status: dict[str, object]) -> None:
        if not self.auto_firewall_enabled:
            return
        if not all(
            (
                status.get("vpn_connection") == "connected",
                status.get("dhcp_status") == "active",
                status.get("route_status") == "active",
                status.get("dns_status") == "active",
                status.get("firewall_status") == "inactive",
                status.get("firewall_enable_available") is True,
            )
        ):
            return
        attempt_key = "|".join(
            str(status.get(key, ""))
            for key in ("vpn_server_ip", "dhcp_address", "dhcp_interface")
        )
        if attempt_key == self._auto_firewall_attempt_key:
            return
        if self._request_firewall_action("enable_firewall", require_confirmation=False):
            self._auto_firewall_attempt_key = attempt_key

    def _reconnect_last_server(self) -> None:
        server = self._last_vpngate_server
        if server is None:
            self.connection_prompts.show_action_in_progress(
                self.tr("Connect to a VPN Gate server once before using Reconnect.")
            )
            return
        if self.sentry_controller.busy or self._firewall_action_pending:
            self.connection_prompts.show_action_in_progress(
                self.tr("Wait for the current Sentry action to finish before reconnecting.")
            )
            return
        self._notify_user(
            self.tr("Reconnecting VPN"),
            self.tr("The Sentry firewall will remain active during reconnection."),
        )
        if self.connection_state.disconnect_available:
            self.connection_state.queue_connect(server)
            self._disconnect_vpngate()
        else:
            self._request_vpngate_connection(server, port=server.softether_tcp_port or None)

    def _on_sentry_lifecycle_event(self, level: str, message: str) -> None:
        self._append_log(self.tr('Sentry startup cleanup: {0}').format(message), level)

    def _update_lab_debug_status(self, state: str, detail: str) -> None:
        if not hasattr(self, "lab_debug_status_action"):
            return
        label = self._translated_status_label(state.replace("_", " "))
        self.lab_debug_status_action.setText(self.tr('VM lab profile: {0}').format(label))
        self.lab_debug_status_action.setToolTip(detail)
        busy = self._lab_action_pending or self.sentry_controller.busy
        self.lab_connect_action.setEnabled(state == "disconnected" and not busy)
        self.lab_disconnect_action.setEnabled(state in {"connected", "connecting"} and not busy)

    def _request_lab_debug_action(self, action: str) -> None:
        if self.sentry_controller.busy:
            return
        self._lab_action_pending = True
        self.lab_connect_action.setEnabled(False)
        self.lab_disconnect_action.setEnabled(False)
        self.lab_debug_status_action.setText(
            self.tr("VM lab profile: connecting…")
            if action == "connect_lab"
            else self.tr("VM lab profile: disconnecting…")
        )
        self._append_log(
            self.tr("Requesting Sentry to connect to the fixed VM lab profile. Routes and DNS will be left unchanged.")
            if action == "connect_lab"
            else self.tr("Requesting Sentry to disconnect the fixed VM lab profile. Manually added routes will be left unchanged.")
        )
        if not self.sentry_controller.request(action, timeout_seconds=40.0):
            self._lab_action_pending = False
            self._update_lab_debug_status(
                str(self._last_sentry_status.get("lab_vpn_connection", "unknown")),
                str(self._last_sentry_status.get("lab_vpn_detail", "VM lab profile status is unknown.")),
            )

    def _on_lab_action_result(self, result: dict[str, object]) -> None:
        self._lab_action_pending = False
        message = str(result.get("message", "No details returned."))
        if result.get("ok") is True:
            self._append_log(message)
        else:
            details = str(result.get("details", "")).strip()
            self._append_log(message + (f" {details}" if details else ""), "ERROR")
        self._update_lab_debug_status(
            str(self._last_sentry_status.get("lab_vpn_connection", "unknown")),
            str(self._last_sentry_status.get("lab_vpn_detail", "VM lab profile status is unknown.")),
        )

    def _sync_connection_phase(
        self,
        source: str = "",
        *,
        log_transition: bool = True,
    ) -> None:
        phase = self.connection_state.phase
        self.safety_dashboard.show_phase(phase)
        previous = self._last_logged_phase
        self._last_logged_phase = phase
        if not log_transition or previous == phase:
            return

        previous_label = previous.name.replace("_", " ").title() if previous else "Initial"
        current_label = {
            ConnectionPhase.UNKNOWN: self.tr("Unknown"),
            ConnectionPhase.SERVICE_STOPPED: self.tr("Service Stopped"),
            ConnectionPhase.IDLE: self.tr("Idle"),
            ConnectionPhase.STARTING_SERVICE: self.tr("Starting Service"),
            ConnectionPhase.STOPPING_SERVICE: self.tr("Stopping Service"),
            ConnectionPhase.CONNECTING: self.tr("Connecting"),
            ConnectionPhase.CONNECTED_UNVERIFIED: self.tr("Connected Unverified"),
            ConnectionPhase.DISCONNECTING: self.tr("Disconnecting"),
        }[phase]
        self._append_log(self.tr('Connection state changed: {0}.').format(current_label))
        self._debug_log(
            self.tr('Connection phase transition: {0} -> {1}; source={2}, client={3}, vpn={4}, pending={5}.').format(previous_label, current_label, source or 'state update', self.connection_state.client_status, self.connection_state.vpn_status, self.connection_state.pending_action or 'none')
        )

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
            self.debug_button.setText(self.tr('Debug: {0}').format(self.tr('On') if self.debug_mode else self.tr('Off')))
            self.debug_button.setToolTip(
                self.tr("Show detailed GUI, Sentry, and SoftEther diagnostics in the activity log.")
            )

    def _set_debug_mode(self, enabled: bool) -> None:
        self.debug_mode = bool(enabled)
        self.settings_store.set_value("logging/debug_enabled", self.debug_mode)
        self.settings_store.sync()
        self._update_debug_button_text()
        self._append_log(self.tr('Debug mode {0}.').format(self.tr('enabled') if self.debug_mode else self.tr('disabled')))

    def _load_activity_log(self) -> None:
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()[-500:]
        except OSError:
            return
        if lines:
            self.log_output.appendPlainText("\n".join(lines))

    def _clear_log(self) -> None:
        self.log_output.clear()
        with contextlib.suppress(OSError):
            self.log_path.write_text("", encoding="utf-8")
        self._debug_log(self.tr("GUI button click: Clear activity log."))

    def _connect_selected_server(self) -> None:
        server = self._selected_server()
        if server is None:
            return
        self._debug_log(self.tr('GUI button click: Connect selected server {0} ({1}).').format(server.hostname, server.ip))
        if server.key not in self.servers:
            if self.connection_prompts.confirm_refresh_unlisted(server):
                self.refresh_catalog()
            return
        if not server.ip:
            self.connection_prompts.show_missing_address()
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
        if self.sentry_controller.busy:
            return
        self.connection_state.begin("connect_vpngate", server)
        self._sync_connection_phase("connect request")
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.connect_button.setText(self.tr("Connecting…"))
        selected_port = (
            f" on listed SoftEther TCP port {port}"
            if port is not None
            else " (checking common SoftEther ports)"
        )
        self._append_log(
            self.tr('Asking Sentry to connect to {0} ({1}) using VPN Gate anonymous defaults{2}.').format(server.hostname, server.ip, selected_port)
        )
        if approved_fingerprint is None:
            saved_fingerprint = str(
                self.settings_store.value(f"trust/vpngate/{server.ip}", "")
            ).strip()
            if saved_fingerprint:
                approved_fingerprint = saved_fingerprint
        payload: dict[str, object] = {"server_ip": server.ip}
        if approved_fingerprint:
            payload["approved_fingerprint"] = approved_fingerprint
        if port is not None:
            payload["port"] = port
        self._debug_log(self.tr('GUI -> Sentry connect_vpngate request: {0!r}').format(payload))
        self.sentry_controller.request(
            "connect_vpngate",
            payload=payload,
            timeout_seconds=130.0,
        )

    def _disconnect_vpngate(self) -> None:
        if not self.connection_state.disconnect_available or self.sentry_controller.busy:
            return
        if self.connection_state.network_guarded:
            self._debug_log(self.tr("GUI button click: Clear the retained VPN route/DNS guard."))
        else:
            self._debug_log(self.tr("GUI button click: Disconnect app-managed VPN Gate profile."))
        self.connection_state.begin("disconnect_vpngate")
        self._sync_connection_phase("disconnect request")
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.disconnect_button.setText(self.tr("Disconnecting…"))
        self._append_log(self.tr("Asking Sentry to disconnect the VPN Gate connection."))
        self.sentry_controller.request("disconnect_vpngate", timeout_seconds=30.0)

    def _confirm_stop_softether_service(self) -> None:
        self._debug_log(self.tr("GUI button click: Stop SoftEther VPN Client; showing confirmation."))
        if self.connection_prompts.confirm_stop_service():
            self._request_client_service("stop_client")
        else:
            self._debug_log(self.tr("User cancelled stopping the SoftEther VPN Client."))

    def _request_client_service(self, action: str) -> None:
        if self.sentry_controller.busy:
            return
        is_start = action == "start_client"
        self._debug_log(self.tr('GUI -> Sentry service request: {0}.').format(action))
        self.connection_state.begin(action)
        self._sync_connection_phase(f"{action} request")
        self.start_service_button.setEnabled(False)
        self.stop_service_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.start_service_button.setText(self.tr("Starting…") if is_start else self.tr("Start"))
        self.stop_service_button.setText(self.tr("Stop"))
        if not is_start:
            self.stop_service_button.setText(self.tr("Stopping…"))
        self._append_log(
            self.tr('Requesting Sentry to {0} the SoftEther VPN Client service. A system authorization prompt may appear.').format(self.tr('start') if is_start else self.tr('stop'))
        )
        self.sentry_controller.request(action)

    def _enable_connected_firewall(self) -> None:
        if not self.connection_prompts.confirm_enable_firewall():
            return
        self._request_firewall_action("enable_firewall")

    def _release_connected_firewall(self) -> None:
        if not self.connection_prompts.confirm_release_firewall():
            return
        self._request_firewall_action("release_firewall")

    def _repair_connected_firewall(self) -> None:
        if not self.connection_prompts.confirm_repair_firewall():
            return
        self._request_firewall_action("repair_firewall")

    def _reset_managed_state(self) -> None:
        self._shutdown_managed_stack()

    def _shutdown_managed_stack(self) -> None:
        if self._shutdown_pending or self._managed_shutdown_complete:
            return
        if not self.connection_prompts.confirm_managed_shutdown():
            return
        self._shutdown_pending = True
        self._request_firewall_action("reset_managed_state", require_confirmation=False)

    def _request_firewall_action(
        self, action: str, require_confirmation: bool = True
    ) -> bool:
        if self.sentry_controller.busy or self._firewall_action_pending:
            if action == "reset_managed_state":
                self._shutdown_pending = False
            if require_confirmation:
                self.connection_prompts.show_action_in_progress(
                    self.tr("Wait for the current Sentry action to finish before changing firewall state.")
                )
            return False
        self._firewall_action_pending = True
        self.safety_dashboard.show_firewall_status(
            str(self._last_sentry_status.get("firewall_status", "unknown")),
            str(self._last_sentry_status.get("firewall_detail", "Checking firewall state.")),
            pending=True,
        )
        self._append_log(
            "Requesting Sentry to enable the connected-state firewall."
            if action == "enable_firewall"
            else "Requesting Sentry to reapply its saved firewall policy."
            if action == "repair_firewall"
            else "Requesting Sentry to reset the app-managed VPN, network state, and owned firewall tables."
            if action == "reset_managed_state"
            else "Requesting Sentry to release its owned firewall table."
        )
        timeout = 100.0 if action == "reset_managed_state" else 30.0
        if not self.sentry_controller.request(action, timeout_seconds=timeout):
            self._firewall_action_pending = False
            if action == "reset_managed_state":
                self._shutdown_pending = False
            self._append_log(self.tr("Sentry is busy. Firewall request was not sent."), "WARN")
            return False
        return True

    def _on_firewall_action_result(self, response: dict[str, object]) -> None:
        self._firewall_action_pending = False
        action_result = response.get("action_result")
        result = action_result if isinstance(action_result, dict) else response
        action = str(result.get("action", "firewall"))
        message = str(result.get("message", "No details returned."))
        details = str(result.get("details", "")).strip()
        ok = result.get("ok") is True
        status = str(response.get("firewall_status", "unknown"))
        detail = str(response.get("firewall_detail", message))
        self._last_sentry_status = dict(response)
        self.safety_dashboard.show_firewall_status(
            status,
            detail,
            enable_available=response.get("firewall_enable_available") is True,
            release_available=response.get("firewall_release_available") is True,
            repair_available=response.get("firewall_repair_available") is True,
        )
        verb = "completed" if ok else "failed"
        level = "INFO" if ok else "ERROR"
        logged_message = f"Sentry firewall action {action} {verb}: {message}"
        if details:
            logged_message = f"{logged_message} Details: {details}"
        self._append_log(logged_message, level)
        if not ok:
            if action == "reset_managed_state":
                self._shutdown_pending = False
            self._notify_user(
                self.tr("Firewall action failed"), message
            )
            QMessageBox.warning(
                self,
                self.tr("Firewall action failed"),
                f"{message}\n\n{details}".strip(),
            )
        elif action == "enable_firewall":
            self._notify_user(
                self.tr("Sentry firewall active"),
                self.tr("Direct traffic is restricted to the verified VPN path."),
            )
        elif action == "release_firewall":
            self._notify_user(
                self.tr("Sentry firewall released"),
                self.tr("Traffic now follows the system routes and firewall rules."),
            )
        elif action == "reset_managed_state" and ok:
            self._notify_user(
                self.tr("Sentry cleanup completed"),
                self.tr("The VPN and app-owned network/firewall state were cleaned up. Shutting down Sentry."),
            )
            if self._shutdown_pending:
                self._stop_sentry_and_close()

    def _stop_sentry_and_close(self) -> None:
        if self.sentry_controller.system_managed:
            self._shutdown_process = QProcess(self)
            self._shutdown_process.finished.connect(self._on_sentry_stop_finished)
            self._shutdown_process.errorOccurred.connect(self._on_sentry_stop_error)
            self._shutdown_process.start(
                "pkexec", ["/usr/bin/systemctl", "stop", "softether-sentry.service"]
            )
            return
        if not self.sentry_controller.stop_preview_monitor():
            self._shutdown_pending = False
            QMessageBox.warning(
                self,
                self.tr("Sentry shutdown incomplete"),
                self.tr("The VPN cleanup completed, but the Sentry monitor did not stop."),
            )
            return
        self._finish_managed_shutdown()

    def _on_sentry_stop_finished(self, exit_code: int, _exit_status: QProcess.ExitStatus) -> None:
        process = self._shutdown_process
        if exit_code != 0:
            detail = ""
            if process is not None:
                detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()
                if not detail:
                    detail = bytes(process.readAllStandardOutput()).decode(errors="replace").strip()
            self._on_sentry_stop_error(detail or f"systemctl exited with status {exit_code}.")
            return
        self._finish_managed_shutdown()

    def _on_sentry_stop_error(self, error: object) -> None:
        self._shutdown_pending = False
        detail = str(error)
        self._append_log(
            self.tr("VPN cleanup completed, but Sentry could not be stopped: {0}").format(detail),
            "ERROR",
        )
        QMessageBox.warning(
            self,
            self.tr("Sentry shutdown incomplete"),
            self.tr("VPN cleanup completed, but Sentry could not be stopped. {0}").format(detail),
        )

    def _finish_managed_shutdown(self) -> None:
        self._shutdown_pending = False
        self._managed_shutdown_complete = True
        self.close()

    def _finish_sentry_action(self) -> None:
        self._restore_sentry_action_controls()
        self.connection_state.finish()
        self._sync_connection_phase("Sentry action completed")

    def _finish_vpngate_action_ui(self) -> None:
        """Restore controls after the controller has already reconciled VPN state."""
        self._restore_sentry_action_controls()
        self._sync_connection_phase("Sentry VPN action completed")

    def _restore_sentry_action_controls(self) -> None:
        self.start_service_button.setEnabled(True)
        self.stop_service_button.setEnabled(True)
        self.start_service_button.setText(self.tr("Start"))
        self.stop_service_button.setText(self.tr("Stop"))
        server = self._selected_server()
        self.connect_button.setEnabled(server is not None and bool(server.ip))
        self.connect_button.setText(self.tr("Connect"))
        self.disconnect_button.setEnabled(self.connection_state.disconnect_available)
        self.disconnect_button.setText(
            self.tr("Clear Guard") if self.connection_state.network_guarded else self.tr("Disconnect")
        )

    def _on_service_action_result(self, result: dict[str, object]) -> None:
        self._debug_log(self.tr('GUI <- Sentry service action result: {0!r}').format(result))
        action = str(result.get("action", self.connection_state.pending_action or "start_client"))
        is_start = action == "start_client"
        message = str(result.get("message", "No details returned."))
        if result.get("code") == "action_in_progress":
            self._append_log(self.tr('Sentry is busy: {0}').format(message), "WARN")
            self._finish_sentry_action()
            self.connection_prompts.show_action_in_progress(message)
            return
        if result.get("ok") is True:
            self.vpn_value.setText(self.tr("Running") if is_start else self.tr("Stopped"))
            self.vpn_detail.setPlainText(message)
            self.vpn_dot.setStyleSheet(
                "color: #62d98c; font-size: 13pt;" if is_start else "color: #b2c2d1; font-size: 13pt;"
            )
            self._append_log(
                self.tr('Sentry {0} the SoftEther VPN Client: {1}').format(self.tr('started') if is_start else self.tr('stopped'), message)
            )
            if not is_start:
                self.connection_state.complete_service_stop()
            else:
                self.connection_state.complete_service_start()
            self._finish_sentry_action()
        else:
            self.vpn_value.setText(self.tr("Start failed") if is_start else self.tr("Stop failed"))
            self.vpn_detail.setPlainText(message)
            self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
            self._append_log(
                self.tr('Sentry could not {0} SoftEther: {1}').format(
                    self.tr('start') if is_start else self.tr('stop'), message
                ), "ERROR"
            )
            self._finish_sentry_action()

    def _resume_queued_connection(self, server: Server) -> None:
        self._request_vpngate_connection(
            server,
            port=server.softether_tcp_port or None,
        )

    def _on_vpngate_action_result(self, result: VpnGateActionResult) -> None:
        self._debug_log(self.tr('GUI <- Sentry VPN Gate action result: {0!r}').format(result.raw))
        server = result.server
        message = result.message
        details = result.details
        if result.outcome is VpnGateOutcome.BUSY:
            self._append_log(self.tr('Sentry is busy: {0}').format(message), "WARN")
            self._finish_vpngate_action_ui()
            self.connection_prompts.show_action_in_progress(message)
            return
        if result.outcome is VpnGateOutcome.CONNECTED:
            self._sync_connection_phase("VPN connection result")
            self._populate_trees()
            self._update_tray_status(result.raw)
            if server is not None and result.certificate_fingerprint:
                self.settings_store.set_value(
                    f"trust/vpngate/{server.ip}", result.certificate_fingerprint
                )
                self.settings_store.sync()
            if server is not None:
                self._remember_vpngate_server(server)
                self.details_panel.reconnect_button.setVisible(
                    self._last_sentry_status.get("firewall_status") == "active"
                )
            self._notify_user(
                self.tr("VPN connected"),
                self.tr("The VPN session is established. Sentry is checking network setup."),
            )
            self.vpn_value.setText(self.tr("Running"))
            self.vpn_detail.setPlainText(
                format_vpn_status_detail(
                    f"VPN Gate session connected: {result.endpoint}.",
                    result.raw.get("dhcp_status", "not_managed"),
                    result.raw.get("dhcp_interface"),
                    result.raw.get("dhcp_address"),
                    result.raw.get("dhcp_detail", ""),
                    result.raw.get("route_status", "not_managed"),
                    result.raw.get("dns_status", "not_managed"),
                )
            )
            self.vpn_dot.setStyleSheet("color: #62d98c; font-size: 13pt;")
            self._append_log(self.tr('Sentry connected to VPN Gate: {0}').format(message))
            if str(result.raw.get("dhcp_status", "not_managed")) in {
                "failed",
                "recovery_failed",
            }:
                self._append_log(
                    self.tr('VPN session is connected, but tunnel address setup failed: {0}').format(result.raw.get('dhcp_detail', 'No details returned.')),
                    "ERROR",
                )
            self._finish_vpngate_action_ui()
            return
        if result.outcome is VpnGateOutcome.DISCONNECTED:
            self._sync_connection_phase("VPN disconnection result")
            self._populate_trees()
            self._update_tray_status(result.raw)
            self._append_log(self.tr('Sentry disconnected VPN Gate: {0}').format(message))
            self._finish_vpngate_action_ui()
            queued_server = self.connection_state.take_queued_connect()
            if queued_server is not None:
                self._resume_queued_connection(queued_server)
            return

        self._append_log(f"VPN Gate connection failed: {message} {details}".strip(), "ERROR")
        self._finish_vpngate_action_ui()
        if result.outcome is VpnGateOutcome.CERTIFICATE_REVIEW and server is not None:
            accepted, fingerprint, port = self.connection_prompts.review_certificate(
                server, result.raw
            )
            if accepted:
                self._append_log(
                    self.tr('User approved first-use VPN Gate certificate for {0}:{1} (SHA-256 {2}).').format(server.ip, port, fingerprint),
                    "WARN",
                )
                self._request_vpngate_connection(
                    server,
                    approved_fingerprint=fingerprint,
                    port=port,
                )
            else:
                self._append_log(
                    self.tr('Cancelled connection to {0}; its certificate was not trusted.').format(server.hostname),
                    "WARN",
                )
        elif result.outcome is VpnGateOutcome.SERVICE_NOT_RUNNING and server is not None:
            if self.connection_prompts.confirm_start_service_and_connect(server):
                self.connection_state.queue_connect(server)
                self._request_client_service("start_client")
        elif result.outcome is VpnGateOutcome.SERVER_UNREACHABLE:
            if self.connection_prompts.offer_refresh(message):
                self.refresh_catalog()
        elif result.outcome is VpnGateOutcome.CERTIFICATE_UNTRUSTED:
            self.connection_prompts.show_untrusted_certificate()
        else:
            self.connection_prompts.show_connection_failed(message, details)

    def _on_sentry_action_failed(self, message: str) -> None:
        self._debug_log(self.tr('GUI <- Sentry transport error: {0}').format(message))
        if self.connection_state.connection_action_pending:
            self._append_log(self.tr('Sentry connection request failed: {0}').format(message), "ERROR")
            self._finish_sentry_action()
            if "permission denied" in message.casefold() or "errno 13" in message.casefold():
                if self.connection_prompts.confirm_restart_after_permission_error():
                    self._request_gui_restart()
            else:
                self.connection_prompts.show_sentry_unavailable(message)
            return
        action = self.connection_state.pending_action or "start_client"
        is_start = action == "start_client"
        self.vpn_value.setText(self.tr("Start failed") if is_start else self.tr("Stop failed"))
        self.vpn_detail.setPlainText(message)
        self.vpn_dot.setStyleSheet("color: #ff7474; font-size: 13pt;")
        self._append_log(
            self.tr('Could not reach Sentry to {0} SoftEther: {1}').format(
                self.tr('start') if is_start else self.tr('stop'), message
            ),
            "ERROR",
        )
        self._finish_sentry_action()
        self.connection_state.clear_queued_connect()
        if "permission denied" in message.casefold() or "errno 13" in message.casefold():
            if self.connection_prompts.confirm_restart_after_permission_error():
                self._request_gui_restart()
        else:
            self.connection_prompts.show_sentry_unavailable(message)

    def _save_favorites(self) -> None:
        self.favorites.save()

    def _load_cache(self) -> None:
        self.servers, self.fetched_at = self.storage.load_catalog()
        self._refresh_favorite_snapshots()

    def _write_cache(self) -> None:
        self.storage.save_catalog(self.servers.values(), self.fetched_at)

    def refresh_catalog(self) -> None:
        if self.fetch_thread is not None and self.fetch_thread.isRunning():
            return
        self._debug_log(self.tr("GUI button click: Refresh list."))
        self._append_log(self.tr("Refreshing VPN Gate server list."))
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText(self.tr("Refreshing…"))
        self.catalog_status.setText(self.tr("Fetching the VPN Gate server catalog…"))
        self.fetch_thread = CatalogFetchThread(self.catalog_url, self)
        self.fetch_thread.succeeded.connect(self._on_catalog_loaded)
        self.fetch_thread.failed.connect(self._on_catalog_failed)
        self.fetch_thread.finished.connect(self._on_fetch_finished)
        self.fetch_thread.start()

    def _on_fetch_finished(self) -> None:
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText(self.tr("Refresh list"))
        thread = self.fetch_thread
        self.fetch_thread = None
        if thread is not None:
            thread.deleteLater()

    def _on_sort_changed(self, _index: int, descending: bool) -> None:
        self._debug_log(
            self.tr('GUI changed server sort order to {0} ({1}).').format(self.sort_combo.currentText(), self.tr('descending') if descending else self.tr('ascending'))
        )
        self.settings_store.set_value("view/sort_order", self.sort_combo.currentData())
        self.settings_store.set_value("view/sort_descending", descending)
        self.settings_store.sync()
        self._populate_trees()

    def _on_search_changed(self, *_args: object) -> None:
        self._debug_log(self.tr('GUI search filter changed to {0!r}.').format(self.search_box.text()))
        self._populate_trees()
        self._schedule_ui_save()

    def _on_tab_changed(self, *_args: object) -> None:
        self._debug_log(self.tr('GUI selected server browser tab: {0}.').format(self.tabs.tabText(self.tabs.currentIndex())))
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
            self.catalog_status.setText(self.tr('List loaded, but local cache could not be saved: {0}').format(error))
        self._populate_trees()
        self._restore_saved_selection()
        self._update_catalog_status()
        self._append_log(self.tr('Server list refreshed: {0:,} servers received.').format(len(servers)))
        if "lookup failed" in port_summary.casefold():
            self._append_log(port_summary, "WARN")
        else:
            self._append_log(port_summary)
        self._debug_log(self.tr('VPN Gate metadata enrichment result: {0}').format(port_summary))

    def _on_catalog_failed(self, message: str) -> None:
        self._append_log(self.tr('Server list refresh failed: {0}').format(message), "ERROR")
        last_update = format_timestamp(self.fetched_at)
        if self.servers:
            self.catalog_status.setText(
                self.tr('Refresh failed; showing the last saved list from {0}. {1}').format(last_update, message)
            )
        else:
            self.catalog_status.setText(self.tr('Could not load the server list. {0}').format(message))

    def _update_catalog_status(self) -> None:
        if not self.servers:
            self.catalog_status.setText(self.tr("No saved server list. Choose Refresh list to fetch VPN Gate's catalog."))
            return
        self.catalog_status.setText(
            self.tr('{0:,} servers in the last valid catalog · updated {1}').format(len(self.servers), format_timestamp(self.fetched_at))
        )

    def _refresh_favorite_snapshots(self) -> None:
        self.favorites.refresh_snapshots(self.servers.values())

    def _populate_trees(self, *_args: object) -> None:
        if not hasattr(self, "country_tree"):
            return
        selected_key = None
        selected_items = self._current_tree().selectedItems()
        if selected_items:
            selected_key = selected_items[0].data(0, ROLE_SERVER_KEY)
        query = self.search_box.text().strip() if hasattr(self, "search_box") else ""
        self.server_browser_panel.populate_tree(
            self.country_tree, list(self.servers.values()), query, favorites_view=False
        )
        favorite_servers = self.favorites.servers(self.servers)
        self.server_browser_panel.populate_tree(
            self.favorite_tree,
            favorite_servers,
            query,
            favorites_view=True,
            listed_server_keys=set(self.servers),
            active_server_ip=self.connection_state.active_server_ip,
            favorite_labels={
                server.key: self.favorites.display_label(server.key)
                for server in favorite_servers
            },
        )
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

    def _current_tree(self) -> QTreeWidget:
        return self.server_browser_panel.current_tree()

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
        return self.favorites.resolve(str(key), self.servers)

    def _update_details(self, *_args: object) -> None:
        if not hasattr(self, "detail_values"):
            return
        self._flush_pending_favorite_edits()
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
        is_favorite = self.favorites.contains(server.key)
        self.details_panel.set_favorite_note(
            self.favorites.note(server.key) if is_favorite else "", is_favorite
        )
        self.details_panel.set_favorite_label(
            self.favorites.label(server.key) if is_favorite else "", is_favorite
        )
        self.favorite_button.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.disconnect_button.setEnabled(self.connection_state.connected)
        self.favorite_button.setText(
            self.tr("Remove from favorites") if is_favorite else self.tr("Add to favorites")
        )

    def _clear_server_details(self, prompt: str) -> None:
        for value in self.detail_values.values():
            value.setText(self.tr("—"))
        self.detail_values["server"].setText(prompt)
        self.details_panel.set_favorite_note("", False)
        self.details_panel.set_favorite_label("", False)

    def _on_favorite_note_edited(self, note: str) -> None:
        server = self._selected_server()
        if server is None or not self.favorites.contains(server.key):
            return
        self._pending_favorite_notes[server.key] = note
        self.details_panel.set_note_status("Saving note…")
        self._favorite_note_save_timer.start(450)

    def _on_favorite_label_edited(self, label: str) -> None:
        server = self._selected_server()
        if server is None or not self.favorites.contains(server.key):
            return
        self._pending_favorite_labels[server.key] = label
        self.details_panel.label_editor.setToolTip(self.tr("Saving label…"))
        self._favorite_note_save_timer.start(450)

    def _flush_pending_favorite_edits(self) -> None:
        if not self._pending_favorite_notes and not self._pending_favorite_labels:
            return
        self._favorite_note_save_timer.stop()
        notes = dict(self._pending_favorite_notes)
        labels = dict(self._pending_favorite_labels)
        for key, note in notes.items():
            self.favorites.set_note(key, note)
        for key, label in labels.items():
            self.favorites.set_label(key, label)
        try:
            self.favorites.save()
        except OSError as error:
            self._append_log(self.tr('Could not save favorite label or note: {0}').format(error), "ERROR")
            if notes:
                self.details_panel.set_note_status(f"Could not save note: {error}")
            if labels:
                self.details_panel.label_editor.setToolTip(self.tr('Could not save label: {0}').format(error))
            return
        self._pending_favorite_notes.clear()
        self._pending_favorite_labels.clear()
        if notes:
            self.details_panel.set_note_status("Note saved.")
        if labels:
            self.details_panel.label_editor.setToolTip(self.tr("Label saved."))
        if notes or labels:
            for index in range(self.favorite_tree.topLevelItemCount()):
                country_item = self.favorite_tree.topLevelItem(index)
                for child_index in range(country_item.childCount()):
                    item = country_item.child(child_index)
                    key = str(item.data(0, ROLE_SERVER_KEY) or "")
                    if key in notes or key in labels:
                        item.setText(2, self.favorites.display_label(key))

    def _toggle_favorite(self) -> None:
        self._flush_pending_favorite_edits()
        server = self._selected_server()
        if server is None:
            return
        self._debug_log(self.tr('GUI button click: Toggle favorite for {0} ({1}).').format(server.hostname, server.ip))
        is_favorite = self.favorites.toggle(server)
        if not is_favorite:
            self._append_log(self.tr('Removed {0} from favorites.').format(server.hostname))
        else:
            self._append_log(self.tr('Added {0} to favorites.').format(server.hostname))
        try:
            self._save_favorites()
        except OSError as error:
            QMessageBox.warning(self, self.tr("Could not save favorites"), str(error))
        self._populate_trees()

    def closeEvent(self, event: object) -> None:
        if (
            self.sentry_controller.system_managed
            and not self._managed_shutdown_complete
            and not self.restart_requested
        ):
            event.ignore()
            self._shutdown_managed_stack()
            return
        if self.update_check_thread is not None and self.update_check_thread.isRunning():
            event.ignore()
            if not self._close_after_update_check:
                self._close_after_update_check = True
                self.setEnabled(False)
                self.update_check_thread.finished.connect(self.close)
            return
        if self.fetch_thread is not None and self.fetch_thread.isRunning():
            event.ignore()
            if not self._close_after_fetch:
                self._close_after_fetch = True
                self.setEnabled(False)
                self.catalog_status.setText(self.tr("Finishing the server-list refresh before closing…"))
                self.fetch_thread.finished.connect(self.close)
            return
        if not self.sentry_controller.wait_for_action(timeout_ms=3000):
            event.ignore()
            self.restart_requested = False
            QMessageBox.information(
                self,
                self.tr("Sentry action still running"),
                self.tr("Wait for the current Sentry action to finish before closing the GUI."),
            )
            return
        self.sentry_controller.stop_heartbeat()
        self._flush_pending_favorite_edits()
        self._save_ui_state()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORGANIZATION)
    app.setApplicationName(APP_NAME)
    app._softether_translator = install_translator(app, settings_path())
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "softether-gui-icon.png")))
    instance_guard = SingleInstanceGuard(APP_NAME)
    try:
        if not instance_guard.start():
            return 0
    except RuntimeError as error:
        print(f"Could not focus the running SoftEther GUI: {error}", file=sys.stderr)
        return 1

    window = ServerBrowser()
    instance_guard.activate_requested.connect(window._restore_from_tray)
    window.show()
    exit_code = 0
    try:
        exit_code = app.exec()
    finally:
        instance_guard.close()
    if window.restart_requested:
        started, _process_id = QProcess.startDetached(
            sys.executable,
            [str(Path(__file__).resolve()), *sys.argv[1:]],
        )
        if not started:
            print("Could not restart the SoftEther GUI after changing language.", file=sys.stderr)
            return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
