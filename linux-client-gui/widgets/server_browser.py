"""VPN Gate catalog browser controls and country/server trees."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QComboBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from catalog import Server
from catalog_view import matches_filter, sort_servers
from formatters import format_number, format_speed, format_uptime

ROLE_SERVER_KEY = int(Qt.ItemDataRole.UserRole) + 1
ROLE_COUNTRY = int(Qt.ItemDataRole.UserRole) + 2


class SortOrderComboBox(QComboBox):
    """Remember the active sort when the user opens the options menu."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.choice_at_popup_open: object = None

    def showPopup(self) -> None:
        self.choice_at_popup_open = self.currentData()
        super().showPopup()


class ServerBrowserPanel(QWidget):
    refresh_requested = Signal()
    search_changed = Signal(str)
    sort_changed = Signal(int, bool)
    tab_changed = Signal(int)
    selection_changed = Signal()

    def __init__(
        self,
        search_text: str = "",
        sort_order: str = "speed",
        sort_descending: bool | None = None,
        selected_tab: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        heading = QLabel(self.tr("VPN Gate servers"))
        heading.setFont(QFont(heading.font().family(), 12, QFont.Weight.Bold))
        heading_row = QHBoxLayout()
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        self.refresh_button = QPushButton(self.tr("Refresh list"))
        self.refresh_button.setToolTip(self.tr("Download the latest VPN Gate server catalog and update server details."))
        self.refresh_button.clicked.connect(self.refresh_requested)
        heading_row.addWidget(self.refresh_button)
        layout.addLayout(heading_row)

        controls = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(
            self.tr("Filter by country, server name, IP, or operator")
        )
        self.search_box.setToolTip(self.tr("Show servers whose country, name, address, or operator matches this text."))
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setText(search_text)
        self.search_box.textChanged.connect(self.search_changed)
        controls.addWidget(self.search_box, 1)
        self.sort_combo = SortOrderComboBox()
        self.sort_combo.setToolTip(self.tr("Choose which reported server measurement to sort by."))
        self.sort_combo.addItem(self.tr("Fastest reported speed"), "speed")
        self.sort_combo.addItem(self.tr("Lowest reported ping"), "ping")
        self.sort_combo.addItem(self.tr("Highest reported score"), "score")
        self.sort_combo.addItem(self.tr("Fewest active sessions"), "sessions")
        sort_index = self.sort_combo.findData(sort_order)
        if sort_index >= 0:
            self.sort_combo.setCurrentIndex(sort_index)
        self._sort_descending = (
            sort_order in {"speed", "score"}
            if sort_descending is None
            else sort_descending
        )
        self.sort_combo.currentIndexChanged.connect(self._on_sort_index_changed)
        self.sort_combo.activated.connect(self._on_sort_activated)
        controls.addWidget(self.sort_combo)
        self.sort_direction_button = QToolButton()
        self.sort_direction_button.setObjectName("sortDirectionButton")
        self.sort_direction_button.clicked.connect(self._toggle_sort_direction)
        controls.addWidget(self.sort_direction_button)
        self._update_sort_direction_button()
        layout.addLayout(controls)

        self.catalog_status = QLabel(self.tr("Loading saved catalog…"))
        self.catalog_status.setObjectName("catalogStatus")
        self.catalog_status.setWordWrap(True)
        layout.addWidget(self.catalog_status)

        self.tabs = QTabWidget()
        self.country_tree = self._new_tree()
        self.favorite_tree = self._new_tree()
        self.country_tree.itemSelectionChanged.connect(self.selection_changed)
        self.favorite_tree.itemSelectionChanged.connect(self.selection_changed)
        self.tabs.addTab(self.country_tree, self.tr("Countries"))
        self.tabs.addTab(self.favorite_tree, self.tr("Favorites"))
        self.tabs.setTabToolTip(0, self.tr("Browse all servers in the latest VPN Gate catalog, grouped by country."))
        self.tabs.setTabToolTip(1, self.tr("Browse servers saved to your favorites."))
        self.tabs.setCurrentIndex(max(0, min(1, selected_tab)))
        self.tabs.currentChanged.connect(self.tab_changed)
        layout.addWidget(self.tabs, 1)

    @property
    def sort_descending(self) -> bool:
        return self._sort_descending

    def _on_sort_index_changed(self, index: int) -> None:
        choice = str(self.sort_combo.itemData(index))
        self._sort_descending = choice in {"speed", "score"}
        self._update_sort_direction_button()
        self.sort_changed.emit(index, self._sort_descending)

    def _on_sort_activated(self, index: int) -> None:
        if (
            self.sort_combo.itemData(index) == self.sort_combo.choice_at_popup_open
            and self.sort_combo.currentIndex() == index
        ):
            self._toggle_sort_direction()

    def _toggle_sort_direction(self) -> None:
        self._sort_descending = not self._sort_descending
        self._update_sort_direction_button()
        self.sort_changed.emit(self.sort_combo.currentIndex(), self._sort_descending)

    def _update_sort_direction_button(self) -> None:
        label = self.tr("Descending ↓") if self._sort_descending else self.tr("Ascending ↑")
        self.sort_direction_button.setText(label)
        self.sort_direction_button.setToolTip(
            self.tr("Reverse the current server order. Selecting the active sort option again also reverses it.")
        )

    @classmethod
    def _new_tree(cls) -> QTreeWidget:
        tree = QTreeWidget()
        columns = (
            QCoreApplication.translate("ServerBrowserPanel", "Country / server"),
            QCoreApplication.translate("ServerBrowserPanel", "IP address"),
            QCoreApplication.translate("ServerBrowserPanel", "Your label"),
            QCoreApplication.translate("ServerBrowserPanel", "Sessions"),
            QCoreApplication.translate("ServerBrowserPanel", "Uptime"),
            QCoreApplication.translate("ServerBrowserPanel", "Speed"),
            QCoreApplication.translate("ServerBrowserPanel", "Ping"),
        )
        tree.setColumnCount(len(columns))
        tree.setHeaderLabels(columns)
        header_help = (
            QCoreApplication.translate("ServerBrowserPanel", "Country or server name"),
            QCoreApplication.translate("ServerBrowserPanel", "Server's reported IP address"),
            QCoreApplication.translate("ServerBrowserPanel", "Your saved label for a favorite"),
            QCoreApplication.translate("ServerBrowserPanel", "Reported active sessions"),
            QCoreApplication.translate("ServerBrowserPanel", "Reported server uptime"),
            QCoreApplication.translate("ServerBrowserPanel", "Reported server speed"),
            QCoreApplication.translate("ServerBrowserPanel", "Reported latency from the catalog source"),
        )
        for index, description in enumerate(header_help):
            tree.headerItem().setToolTip(index, description)
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(True)
        tree.setUniformRowHeights(True)
        tree.setSelectionBehavior(QTreeWidget.SelectionBehavior.SelectRows)
        tree.setSortingEnabled(False)
        tree.setStyleSheet(
            "QTreeWidget {"
            " background-color: #172638;"
            " alternate-background-color: #213247;"
            " color: #e2eaf3;"
            " border: 1px solid #40556d;"
            " selection-background-color: #34536b;"
            " selection-color: #ffffff;"
            "}"
            "QTreeWidget::item { padding: 1px 2px; }"
            "QHeaderView::section {"
            " background-color: #263a50;"
            " color: #e2eaf3;"
            " border: 1px solid #40556d;"
            " padding: 3px;"
            "}"
        )
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 112), (2, 118), (3, 76), (4, 72), (5, 88), (6, 72)):
            tree.setColumnWidth(column, width)
        return tree

    def current_tree(self) -> QTreeWidget:
        return self.favorite_tree if self.tabs.currentIndex() == 1 else self.country_tree

    def populate_tree(
        self,
        tree: QTreeWidget,
        servers: list[Server],
        query: str,
        favorites_view: bool,
        listed_server_keys: set[str] | None = None,
        active_server_ip: str | None = None,
        favorite_labels: dict[str, str] | None = None,
    ) -> None:
        tree.clear()
        countries: dict[str, list[Server]] = {}
        sort_choice = self.sort_combo.currentData()
        for server in servers:
            country_key = server.country_code or server.country
            if not query or matches_filter(server, query) or query.casefold() in server.country.casefold():
                countries.setdefault(country_key, []).append(server)

        def country_sort(key: str) -> tuple[int, str]:
            country = countries[key][0].country
            return (0 if country.casefold() == "japan" else 1, country.casefold())

        for country_key in sorted(countries, key=country_sort):
            country_servers = sort_servers(
                countries[country_key], sort_choice, descending=self.sort_descending
            )
            country_name = country_servers[0].country
            code = country_servers[0].country_code
            label = f"{country_name} ({code})" if code else country_name
            label += f" · {len(country_servers)} server{'s' if len(country_servers) != 1 else ''}"
            country_item = QTreeWidgetItem([label, "", "", "", "", "", ""])
            country_item.setData(0, ROLE_COUNTRY, country_key)
            country_item.setToolTip(
                0,
                self.tr("{country}: {count} server entries").format(
                    country=country_name, count=len(country_servers)
                ),
            )
            font = country_item.font(0)
            font.setBold(True)
            country_item.setFont(0, font)
            tree.addTopLevelItem(country_item)

            for server in country_servers:
                listed = listed_server_keys is None or server.key in listed_server_keys
                active = favorites_view and bool(active_server_ip) and server.ip == active_server_ip
                name = server.hostname
                tooltip = self.tr("{server} · {country}").format(
                    server=server.hostname, country=server.country
                )
                if favorites_view:
                    if listed:
                        presence = "✓"
                        tooltip += " · " + self.tr("Found in the latest server list")
                    else:
                        presence = "○"
                        tooltip += " · " + self.tr("Not in the latest server list; saved favorite retained")
                    if active:
                        name = f"● CONNECTED · {presence}  {name}"
                        tooltip = self.tr("Currently connected to this server") + " · " + tooltip
                    else:
                        name = f"{presence}  {name}"
                favorite_label = (favorite_labels or {}).get(server.key, "") if favorites_view else ""
                row = QTreeWidgetItem(
                    [
                        name,
                        server.ip,
                        favorite_label,
                        format_number(server.sessions),
                        format_uptime(server.uptime_ms),
                        format_speed(server.speed_bps),
                        f"{server.ping_ms} ms" if server.ping_ms > 0 else "—",
                    ]
                )
                row.setData(0, ROLE_SERVER_KEY, server.key)
                row.setToolTip(0, tooltip)
                if favorite_label:
                    row.setToolTip(
                        2,
                        self.tr("Favorite label or first note line: {label}").format(
                            label=favorite_label
                        ),
                    )
                if favorites_view:
                    color = "#7cc7ff" if active else "#62d98c" if listed else "#aab4c3"
                    row.setForeground(0, QColor(color))
                for column in (3, 4, 5, 6):
                    row.setTextAlignment(
                        column,
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    )
                country_item.addChild(row)

            if query or (country_name.casefold() == "japan" and not favorites_view):
                country_item.setExpanded(True)

        if tree.topLevelItemCount() == 0:
            empty = QTreeWidgetItem(["No servers match this filter.", "", "", "", "", "", ""])
            empty.setDisabled(True)
            tree.addTopLevelItem(empty)


__all__ = ["ROLE_COUNTRY", "ROLE_SERVER_KEY", "ServerBrowserPanel"]
