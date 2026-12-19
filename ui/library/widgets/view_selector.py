from PyQt6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
)

from PyQt6.QtCore import pyqtSignal


class ViewSelector(QWidget):


    gallery_selected = pyqtSignal()

    details_selected = pyqtSignal()

    compact_selected = pyqtSignal()


    def __init__(self):

        super().__init__()

        self.setObjectName(
            "LibraryViewSelector"
        )


        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)


        self.gallery = QPushButton(
            "● 🎮 Gallery"
        )

        self.details = QPushButton(
            "○ 📋 Details"
        )

        self.compact = QPushButton(
            "○ 🧱 Compact"
        )


        for button in (
            self.gallery,
            self.details,
            self.compact,
        ):

            button.setCheckable(
                True
            )

            button.setAutoExclusive(
                True
            )

            # Preserve complete labels while avoiding a fixed
            # 343px selector minimum propagating through the
            # entire Library page. The stylesheet supplies the
            # button padding; the minimum reserves the rendered
            # label plus a small frame allowance.
            button.setMinimumWidth(
                button.fontMetrics().horizontalAdvance(
                    button.text()
                )
                + 20
            )

            button.setSizePolicy(
                QSizePolicy.Policy.Minimum,
                QSizePolicy.Policy.Preferred,
            )


        self.gallery.setChecked(
            True
        )


        self.compact.setEnabled(
            True
        )

        self.compact.setToolTip(
            "Show the compact Library view."
        )


        self.gallery.clicked.connect(
            self._select_gallery
        )

        self.details.clicked.connect(
            self._select_details
        )

        self.compact.clicked.connect(
            self._select_compact
        )


        layout.addWidget(
            self.gallery
        )

        layout.addWidget(
            self.details
        )

        layout.addWidget(
            self.compact
        )


        self.setLayout(
            layout
        )


    def showEvent(self, event):
        super().showEvent(event)
        self._size_labels()

    def fit_workspace(self, icons_only):
        """Use stable local drawings for the integrated switcher, including at small widths."""
        if getattr(self, '_icons_only', None) == icons_only:
            return
        from ui.sidebar import nav_icon
        self._icons_only = icons_only
        for n, (button, title, icon) in enumerate((
                (self.gallery, 'Gallery', 'Library'),
                (self.details, 'Details', 'Details'),
                (self.compact, 'Compact', 'Compact')), 1):
            button.setAccessibleName(title)
            button.setToolTip(f'{title} view  ·  Ctrl+{n}')
            button.setMinimumWidth(0)
            button.setIcon(nav_icon(icon))
            button.setText('' if icons_only else title)

    def _size_labels(self):
        if hasattr(self, '_icons_only'):
            return
        # Styles can change the final font on parenting, including at startup.
        for button in (self.gallery, self.details, self.compact):
            button.ensurePolished()
            widest = max(button.fontMetrics().horizontalAdvance(marker + button.text()[1:])
                         for marker in ('●', '○'))
            button.setMinimumWidth(widest + 24)

    def _refresh_labels(self):
        if hasattr(self, '_icons_only'):
            return

        self.gallery.setText(
            (
                "● 🎮 Gallery"
                if self.gallery.isChecked()
                else "○ 🎮 Gallery"
            )
        )

        self.details.setText(
            (
                "● 📋 Details"
                if self.details.isChecked()
                else "○ 📋 Details"
            )
        )

        self.compact.setText(
            (
                "● 🧱 Compact"
                if self.compact.isChecked()
                else "○ 🧱 Compact"
            )
        )


        self._size_labels()

    def _select_gallery(self):

        self.gallery.setChecked(
            True
        )

        self._refresh_labels()

        self.gallery_selected.emit()


    def _select_details(self):

        self.details.setChecked(
            True
        )

        self._refresh_labels()

        self.details_selected.emit()


    def _select_compact(self):

        self.compact.setChecked(
            True
        )

        self._refresh_labels()

        self.compact_selected.emit()

    def set_mode(self, mode):
        """Synchronize programmatic changes without emitting a browsing action."""
        button = {'gallery': self.gallery, 'details': self.details, 'compact': self.compact}[mode]
        button.setChecked(True)
        self._refresh_labels()
