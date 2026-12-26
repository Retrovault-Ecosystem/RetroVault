from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLineEdit,
    QPushButton,
    QComboBox,
    QLabel,
    QSizePolicy,
    QSpacerItem,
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

        # Standalone the controls occupy two rows. The desktop shell has
        # room for Library actions next to its tabs and only needs one.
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
            "Find a game…"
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

        self.favorites_only.setToolTip("Show only games marked with a star. Click again to see all games.")
        self.favorites_only.setCheckable(
            True
        )

        self.favorites_only.toggled.connect(
            self._favorites_toggled
        )

        self.recent_only = QPushButton(
            "○ Recently Played"
        )

        self.recent_only.setToolTip("Show games you’ve played recently, most recent first.")
        self.recent_only.setCheckable(
            True
        )

        self.recent_only.toggled.connect(
            self._recent_toggled
        )

        self.random_button = QPushButton(
            "Pick for me"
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
            "Add games…"
        )

        self.bulk_import_button.clicked.connect(
            self.bulk_import_requested.emit
        )

        self.artwork_button = QPushButton('Artwork…')
        self.artwork_button.setAccessibleName('Library artwork')
        self.artwork_button.setToolTip('Find missing artwork, refresh pictures or change the Library card style.')
        self.artwork_button.hide()
        self.cancel_discovery_button = QPushButton('Cancel scan')
        self.cancel_discovery_button.setEnabled(False)
        self.cancel_discovery_button.hide()
        self.bulk_import_button.setAccessibleName('Add games from a folder')
        self.bulk_import_button.setObjectName('AddGames')
        self.bulk_import_button.setToolTip(
            "Choose a folder. If it has different versions, choose which ones to add. Your files stay in place.")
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

        self._search_gap = QSpacerItem(12, 0)
        self.primary_row.addSpacerItem(self._search_gap)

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
        self.secondary_row.addWidget(self.artwork_button)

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

    def place_actions(self, row):
        """Dock the original buttons beside the Library tabs, without copying any action."""
        self.workspace_actions = row.parentWidget()
        for button in (self.random_button, self.refresh_button, self.bulk_import_button, self.artwork_button):
            row.addWidget(button)
        self.primary_row.addWidget(self.view_selector)
        self.primary_row.setStretch(0, 1)
        self.layout().removeItem(self.secondary_row)
        self.feedback.insertWidget(0, self.refresh_status, 1)
        self._fit_status()
        self.adapt(True)

    def show_controls(self, visible):
        self.setVisible(visible)
        if hasattr(self, 'workspace_actions'):
            self.workspace_actions.setVisible(visible)

    def adapt(self, compact):
        if getattr(self, '_compact', False) == compact:
            return
        self._compact = compact
        self.search.setMinimumWidth(135 if compact else 180)
        self.system_filter.setMinimumWidth(120 if compact else 0)
        self._search_gap.changeSize(0 if compact else 12, 0)
        self.primary_row.setSpacing(4 if compact else 6)
        self.primary_row.invalidate()
        self.recent_only.setAccessibleName("Recently Played")
        self._recent_label(self.recent_only.isChecked())
        self.random_button.setText('Random' if compact else 'Pick for me')
        self.refresh_button.setText('Refresh' if compact else 'Refresh Library')
        self.bulk_import_button.setText('Add…' if compact else 'Add games…')
        self._fit_status()

    def set_scanning(self, busy):
        self.cancel_discovery_button.setVisible(busy)
        self._fit_status()

    def _fit_status(self):
        # A scan or a long failure message gets a full row. Keep the controls
        # stable and never let the name of a file enlarge the main window.
        label = self.refresh_status
        text = label.text()
        if hasattr(self, 'workspace_actions'):
            label.setVisible(bool(text))
            label.setMaximumHeight(4 * label.fontMetrics().lineSpacing() + 8)
            return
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
        self._recent_label(checked)
        self.recent_changed.emit(
            checked
        )

    def _recent_label(self, checked):
        label = 'Recent' if getattr(self, '_compact', False) else 'Recently Played'
        self.recent_only.setText(('● ' if checked else '○ ') + label)
