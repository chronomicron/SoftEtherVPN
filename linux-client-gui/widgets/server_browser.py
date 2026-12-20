"""VPN Gate catalog browser controls and country/server trees."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)


class ServerBrowserPanel(QWidget):
    refresh_requested = Signal()
    search_changed = Signal(str)
    sort_changed = Signal(int)
    tab_changed = Signal(int)
    selection_changed = Signal()

    COLUMNS = ("Country / server", "Sessions", "Uptime", "Speed", "Ping")

    def __init__(
        self,
        search_text: str = "",
        sort_order: str = "speed",
        selected_tab: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 4, 0)
        heading = QLabel("VPN Gate servers")
        heading.setFont(QFont(heading.font().family(), 12, QFont.Weight.Bold))
        heading_row = QHBoxLayout()
        heading_row.addWidget(heading)
        heading_row.addStretch(1)
        self.refresh_button = QPushButton("Refresh list")
        self.refresh_button.clicked.connect(self.refresh_requested)
        heading_row.addWidget(self.refresh_button)
        layout.addLayout(heading_row)

        controls = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter by country, server name, IP, or operator")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setText(search_text)
        self.search_box.textChanged.connect(self.search_changed)
        controls.addWidget(self.search_box, 1)
        self.sort_combo = QComboBox()
        self.sort_combo.addItem("Fastest reported speed", "speed")
        self.sort_combo.addItem("Lowest reported ping", "ping")
        self.sort_combo.addItem("Highest reported score", "score")
        self.sort_combo.addItem("Fewest active sessions", "sessions")
        sort_index = self.sort_combo.findData(sort_order)
        if sort_index >= 0:
            self.sort_combo.setCurrentIndex(sort_index)
        self.sort_combo.currentIndexChanged.connect(self.sort_changed)
        controls.addWidget(self.sort_combo)
        layout.addLayout(controls)

        self.catalog_status = QLabel("Loading saved catalog…")
        self.catalog_status.setObjectName("catalogStatus")
        self.catalog_status.setWordWrap(True)
        layout.addWidget(self.catalog_status)

        self.tabs = QTabWidget()
        self.country_tree = self._new_tree()
        self.favorite_tree = self._new_tree()
        self.country_tree.itemSelectionChanged.connect(self.selection_changed)
        self.favorite_tree.itemSelectionChanged.connect(self.selection_changed)
        self.tabs.addTab(self.country_tree, "Countries")
        self.tabs.addTab(self.favorite_tree, "Favorites")
        self.tabs.setCurrentIndex(max(0, min(1, selected_tab)))
        self.tabs.currentChanged.connect(self.tab_changed)
        layout.addWidget(self.tabs, 1)

    @classmethod
    def _new_tree(cls) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setColumnCount(len(cls.COLUMNS))
        tree.setHeaderLabels(cls.COLUMNS)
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


__all__ = ["ServerBrowserPanel"]
