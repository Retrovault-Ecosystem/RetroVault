from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLineEdit,
    QPushButton,
    QComboBox,
    QLabel,
    QSizePolicy,
)

from PyQt6.QtCore import Qt, pyqtSignal

from ui.library.widgets.view_selector import ViewSelector


class _ScanStatus(QLabel):
    changed = pyqtSignal()

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)
        self.changed.emit()

    def clear(self):
        self.setText("")


class LibraryToolbar(QWidget):

    search_changed = pyqtSignal(str)
    system_changed = pyqtSignal(str)
    sort_changed = pyqtSignal(str)
    random_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    bulk_import_requested = pyqtSignal()
    cancel_discovery_requested = pyqtSignal()
    favorites_changed = pyqtSignal(bool)
    recent_changed = pyqtSignal(bool)

    def __init__(self):

        super().__init__()

        self.setObjectName(
            "LibraryToolbar"
        )

        # The toolbar is deliberately split by responsibility.
        #
        # Discovery row:
        #   Search | System | Sort | Favorites | Recent
        #
        # Workspace row:
        #   Gallery | Details | Compact
        #   Random | Refresh | Bulk Import | status
        #
        # This is not a fallback caused by clipping. It is the
        # desktop Library composition. Neither row depends on the
        # full application width because the sidebar and details
        # pane reduce the Library client's usable width.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout()

        self.primary_row = QHBoxLayout()
        self.secondary_row = QHBoxLayout()

        layout.setContentsMargins(
            10,
            8,
            10,
            8,
        )

        layout.setSpacing(
            6
        )

        self.primary_row.setSpacing(
            6
        )

        self.secondary_row.setSpacing(
            6
        )

        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search games")
        self.search.setToolTip("Find games by title  ·  Ctrl+F")

        self.search.setPlaceholderText(
            "Search games..."
        )

        self.search.setObjectName(
            "LibrarySearch"
        )

        # The previous 300px hard minimum propagated excessive
        # minimum width through LibraryPage. Search remains
        # comfortably sized at normal widths but is allowed to
        # contract when the real Library client is narrower.
        self.search.setMinimumWidth(
            180
        )

        self.search.setMaximumWidth(
            300
        )

        self.search.setMinimumHeight(
            38
        )

        self.search.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Fixed,
        )

        self.search.textChanged.connect(
            self.search_changed.emit
        )

        self.system_filter = QComboBox()

        self.system_filter.addItems(
            [
                "All Systems",
                "NES",
                "SNES",
                "Genesis",
                "Arcade",
            ]
        )

        self.system_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.system_filter.setMinimumContentsLength(9)
        self.system_filter.setMaximumWidth(245)
        self.system_filter.setAccessibleName('Filter by system')
        self.system_filter.currentTextChanged.connect(self.system_filter.setToolTip)

        self.system_filter.currentTextChanged.connect(
            self.system_changed.emit
        )

        self.sort = QComboBox()
        self.sort.setAccessibleName("Sort games by")
        self.sort.setToolTip("Sort by title or release year. Recently Played uses your play history.")

        self.sort.addItems(
            [
                "Name",
                "Year",
            ]
        )

        self.sort.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )

        self.sort.currentTextChanged.connect(
            self.sort_changed.emit
        )

        self.view_selector = ViewSelector()

        self.favorites_only = QPushButton(
            "☆ Favorites"
        )

        self.favorites_only.setCheckable(
            True
        )

        self.favorites_only.toggled.connect(
            self._favorites_toggled
        )

        self.recent_only = QPushButton(
            "○ Recently Played"
        )

        self.recent_only.setCheckable(
            True
        )

        self.recent_only.toggled.connect(
            self._recent_toggled
        )

        self.random_button = QPushButton(
            "🎲 Random Game"
        )

        self.random_button.clicked.connect(
            self.random_requested.emit
        )

        self.refresh_button = QPushButton(
            "Refresh Library"
        )

        self.refresh_button.clicked.connect(
            self.refresh_requested.emit
        )

        self.bulk_import_button = QPushButton(
            "Bulk Import"
        )

        self.bulk_import_button.clicked.connect(
            self.bulk_import_requested.emit
        )

        self.cancel_discovery_button = QPushButton('Cancel scan')
        self.cancel_discovery_button.setEnabled(False)
        self.cancel_discovery_button.hide()
        self.bulk_import_button.setToolTip("Add games from a folder. Your game files stay where they are.")
        self.random_button.setToolTip("Pick a game from the current results without launching it.")
        self.refresh_button.setToolTip("Scan your saved game folders for changes.")
        self.cancel_discovery_button.clicked.connect(self.cancel_discovery_requested.emit)
        self.refresh_status = _ScanStatus()
        self.refresh_status.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_status.setWordWrap(True)

        self.refresh_status.setObjectName(
            "libraryRefreshStatus"
        )

        self.refresh_status.setMinimumWidth(
            0
        )

        self.refresh_status.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )

        # Discovery / filtering.
        self.primary_row.addWidget(
            self.search
        )

        self.primary_row.addSpacing(
            12
        )

        self.primary_row.addWidget(
            self.system_filter
        )

        self.primary_row.addWidget(
            self.sort
        )

        self.primary_row.addWidget(
            self.favorites_only
        )

        self.primary_row.addWidget(
            self.recent_only
        )

        self.primary_row.addStretch(
            1
        )

        # View selection and actions remain one continuous group.
        self.secondary_row.addWidget(
            self.view_selector
        )

        self.secondary_row.addSpacing(
            8
        )

        self.secondary_row.addWidget(
            self.random_button
        )

        self.secondary_row.addWidget(
            self.refresh_button
        )

        self.secondary_row.addWidget(
            self.bulk_import_button
        )

        layout.addLayout(
            self.primary_row
        )

        layout.addLayout(
            self.secondary_row
        )
        self.secondary_row.addWidget(self.refresh_status, 1)
        self.feedback = QHBoxLayout()
        self.feedback.addWidget(self.cancel_discovery_button)
        layout.addLayout(self.feedback)
        self.refresh_status.changed.connect(self._fit_status)

        self.setLayout(
            layout
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_status()

    def set_scanning(self, busy):
        self.cancel_discovery_button.setVisible(busy)
        self._fit_status()

    def _fit_status(self):
        # A scan or a long failure message gets a full row. Keep the controls
        # stable and never let the name of a file enlarge the main window.
        label = self.refresh_status
        text = label.text()
        available = self.width() - self.secondary_row.minimumSize().width() - 36
        separate = (not self.cancel_discovery_button.isHidden() or
                    (text and ('\n' in text or label.fontMetrics().horizontalAdvance(text) > available)))
        label.setMaximumHeight(4 * label.fontMetrics().lineSpacing() + 8)
        if separate and self.feedback.indexOf(label) < 0:
            self.secondary_row.removeWidget(label)
            self.secondary_row.addStretch(1)
            self.feedback.insertWidget(0, label, 1)
        elif not separate and self.feedback.indexOf(label) >= 0:
            self.feedback.removeWidget(label)
            self.secondary_row.takeAt(self.secondary_row.count() - 1)
            self.secondary_row.addWidget(label, 1)

    def _favorites_toggled(
        self,
        checked,
    ):

        self.favorites_only.setText(
            (
                "★ Favorites"
                if checked
                else "☆ Favorites"
            )
        )

        self.favorites_changed.emit(
            checked
        )

    def _recent_toggled(
        self,
        checked,
    ):

        self.recent_only.setText(
            (
                "● Recently Played"
                if checked
                else "○ Recently Played"
            )
        )

        self.recent_changed.emit(
            checked
        )
