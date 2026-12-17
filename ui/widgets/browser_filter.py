"""Narrow installed resources in place so assignments still use the original row."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget


class BrowserFilter(QWidget):
    def __init__(self, listing, name):
        super().__init__()
        self.listing = listing
        self.edit = QLineEdit()
        self.edit.setAccessibleName(name)
        self.edit.setPlaceholderText(name + '…')
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumWidth(85)
        self.edit.setMaximumWidth(500)
        self.result = QLabel()
        self.result.setObjectName('BrowserMatches')
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        row = QHBoxLayout(self)
        row.setSpacing(8)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(self.result)
        self.edit.textChanged.connect(self.refresh)
        self.edit.returnPressed.connect(self._show_first)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.listing.setVerticalScrollMode(self.listing.ScrollMode.ScrollPerPixel)

    def refresh(self):
        needle = self.edit.text().strip().casefold()
        count = 0
        selection = self.listing.currentRow()
        for index in range(self.listing.count()):
            item = self.listing.item(index)
            exclude = bool(needle and needle not in item.text().casefold())
            if item.isHidden() != exclude:
                item.setHidden(exclude)
            if not item.toolTip():
                item.setToolTip(item.text())
            if not exclude:
                count += 1
        if selection >= 0 and self.listing.isRowHidden(selection):
            self.listing.setCurrentRow(-1)
        self.result.setText((f'{count:,} shown' if count else 'No matches') if needle else '')
        self.result.setVisible(bool(needle))
        self.edit.setEnabled(self.listing.count() > 0 or bool(needle))

    def _show_first(self):
        for index in range(self.listing.count()):
            if not self.listing.isRowHidden(index):
                self.listing.setCurrentRow(index)
                self.listing.setFocus()
                break
