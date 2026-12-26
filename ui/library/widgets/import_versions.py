"""Choose exact versions from a detached Library scan. No I/O or writes here."""
from collections import Counter
from functools import partial
from html import escape
from pathlib import Path

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QSignalBlocker, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
    QPlainTextEdit, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QTableView, QVBoxLayout,
)

from services.library.rom_tags import GOOD_DUMP, LANGUAGES, STANDARD, UNKNOWN


_Role = Qt.ItemDataRole
_CHECK = Qt.CheckState
_HEADERS = ('Add', 'Game / file', 'Region', 'Language', 'Dump quality', 'Release', 'Required files')
_NAMES = ('Region', 'Language', 'Dump quality', 'Release type', 'System')
_ANY = ('All regions', 'All languages', 'Any quality', 'All releases', 'All systems')
_TIPS = {
    'Region': 'Where the game was released. A region alone does not tell you the language.',
    'Language': 'Languages named on the file. A translation can change the language.',
    'Dump quality': 'How the file is labeled. A good dump tag is not an independent check of the game.',
    'Release type': 'Choose Standard to see games without a revision, mod or other release tag.',
    'System': 'The system RetroVault identified for the file.',
}
_QUALITY_NOTE = ('[!] means “Verified Good Dump” in the filename. RetroVault has not verified the dump.')


def _values(row):
    tags = row.tags
    # A search for English should also find a specifically labelled EN-US
    # release. Keep the exact code in the table and count a file only once.
    languages = tags.languages
    if any('-' in code for code in languages):
        languages = tuple(dict.fromkeys((*languages, *(code.split('-', 1)[0] for code in languages))))
    return (tags.regions or (UNKNOWN,), languages or (UNKNOWN,),
            (tags.quality,), tags.kinds, (row.platform,))


def _text(value, facet):
    if facet == 1:
        name = LANGUAGES.get(value) or LANGUAGES.get(value.split('-', 1)[0])
        if name:
            return f'{value} · {name}'
    return value


def _detail(row):
    tags = row.tags
    return '\n'.join((row.filename, row.platform,
                      'Region  ·  ' + (', '.join(tags.regions) or UNKNOWN),
                      'Language  ·  ' + (', '.join(_text(x, 1) for x in tags.languages) or UNKNOWN),
                      'Dump quality  ·  ' + tags.quality,
                      'Release  ·  ' + ', '.join(tags.details),
                      *(f'{item.status}  ·  {item.name}  ·  {item.purpose}' for item in row.files)))


def _file_caption(row):
    if not row.files:
        return '—'
    first = row.files[0]
    more = f' +{len(row.files) - 1}' if len(row.files) > 1 else ''
    return f'{first.status}  ·  {first.name}{more}'


class _RequiredFiles(QDialog):
    """One selectable list, even for a long audio track list or disc set."""

    def __init__(self, row, parent):
        super().__init__(parent)
        self.setWindowTitle('Required files · RetroVault')
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        size = self.screen().availableGeometry()
        self.resize(min(735, size.width() - 60), min(502, size.height() - 80))
        body = QVBoxLayout(self)
        body.setContentsMargins(20, 18, 20, 18)
        title = ImportVersions._label(row.tags.title, 'LibraryEditionTitle')
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        body.addWidget(title)
        note = ImportVersions._label(
            'You can import now. Found means the file is on disk. Included means it’s listed in the archive. '
            'Check means the player or game version may need it. Names alone don’t prove a file works.', 'GuideTip')
        note.setWordWrap(True)
        body.addWidget(note)
        self.details = QPlainTextEdit()
        self.details.setAccessibleName('Required filenames, locations and status')
        self.details.setReadOnly(True)
        self.details.setPlainText('\n\n'.join((row.filename, *(item.description() for item in row.files))))
        body.addWidget(self.details)
        footer = QHBoxLayout()
        footer.addWidget(ImportVersions._label('No files are downloaded or changed.', 'GuideTip'))
        footer.addStretch()
        footer.addWidget(ImportVersions._button('Close', self.accept))
        body.addLayout(footer)


class _Versions(QAbstractTableModel):
    """Keep checks on immutable inventory positions, including through filter changes."""

    totals_changed = pyqtSignal()

    def __init__(self, rows, parent):
        super().__init__(parent)
        self.rows = rows
        self.has_files = any(row.files for row in rows)
        self.visible = list(range(len(rows)))
        self.checked = {i for i, row in enumerate(rows) if row.checked}
        self.counts = [Counter() for _ in _NAMES]
        self.values, self.terms = [], []
        for row in rows:
            values = _values(row)
            self.values.append(values)
            for counts, group in zip(self.counts, values):
                counts.update(group)
            self.terms.append(' '.join((row.tags.title, _detail(row), *row.tags.kinds)).casefold())

    def filter(self, query, filters, attention=False):
        words = query.casefold().split()
        active = [(i, values) for i, values in enumerate(filters) if values]
        visible = [i for i, text in enumerate(self.terms)
                   if (not attention or any(f.status in ('Missing', 'Check') for f in self.rows[i].files))
                   and all(word in text for word in words)
                   and all(not selected.isdisjoint(self.values[i][facet]) for facet, selected in active)]
        self.beginResetModel()
        self.visible = visible
        self.endResetModel()
        self.totals_changed.emit()

    def selected(self):
        return frozenset(self.checked.intersection(self.visible))

    def select_visible(self, include):
        if not self.visible:
            return
        if include:
            self.checked.update(self.visible)
        else:
            self.checked.difference_update(self.visible)
        self.dataChanged.emit(self.index(0, 0), self.index(len(self.visible) - 1, 0),
                              [_Role.CheckStateRole])
        self.totals_changed.emit()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else (len(_HEADERS) if self.has_files else len(_HEADERS) - 1)

    def headerData(self, section, orientation, role=_Role.DisplayRole):
        if role == _Role.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return _HEADERS[section]

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index, role=_Role.DisplayRole):
        if not index.isValid():
            return None
        pos, column = self.visible[index.row()], index.column()
        row = self.rows[pos]
        if role == _Role.CheckStateRole and column == 0:
            return _CHECK.Checked if pos in self.checked else _CHECK.Unchecked
        if role == _Role.DisplayRole:
            if column == 6:
                return _file_caption(row)
            tags = row.tags
            return ('', tags.title, ', '.join(tags.regions) or UNKNOWN,
                    ', '.join(tags.languages) or UNKNOWN, tags.quality, ' · '.join(tags.details))[column]
        if role == _Role.UserRole:
            return row
        if role == _Role.AccessibleTextRole and column == 0:
            return 'Include ' + row.filename
        if role == _Role.ToolTipRole:
            return '<pre>' + escape(_detail(row)[:1400]) + '</pre>'
        if role == _Role.ForegroundRole and column >= 2:
            if column == 6:
                status = row.files[0].status if row.files else ''
                return QColor({'Missing': '#ffad96', 'Check': '#ffd08a',
                               'Found': '#82e4bd'}.get(status, '#99afc6'))
            if self.values[pos][column - 2] == (UNKNOWN,):
                return QColor('#99afc6')
            if column == 4:
                return QColor('#82e4bd' if row.tags.quality == GOOD_DUMP else '#ffd08a')
        return None

    def setData(self, index, value, role=_Role.EditRole):
        if not index.isValid() or index.column() != 0 or role != _Role.CheckStateRole:
            return False
        pos = self.visible[index.row()]
        if value in (_CHECK.Checked, _CHECK.Checked.value):
            self.checked.add(pos)
        else:
            self.checked.discard(pos)
        self.dataChanged.emit(index, index, [_Role.CheckStateRole])
        self.totals_changed.emit()
        return True


class _GameColumn(QStyledItemDelegate):
    """Two lines without creating widgets for thousands of rows."""

    def paint(self, painter, option, index):
        opts = QStyleOptionViewItem(option)
        self.initStyleOption(opts, index)
        opts.text = ''
        opts.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opts, painter, opts.widget)
        row = index.data(_Role.UserRole)
        rect = opts.rect.adjusted(6, 3, -8, -3)
        rect.setHeight(rect.height() // 2)
        painter.save()
        painter.setClipRect(opts.rect)
        font = opts.font
        font.setBold(True)
        align = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for value, ink, elide in ((row.tags.title, '#f3f8ff', Qt.TextElideMode.ElideRight),
                                  (row.filename, '#a0b9d2', Qt.TextElideMode.ElideMiddle)):
            painter.setPen(QColor(ink))
            painter.setFont(font)
            text = painter.fontMetrics().elidedText(value, elide, rect.width())
            painter.drawText(rect, align, text)
            rect.translate(0, rect.height())
            font.setBold(False)
            font.setPixelSize(12)
        painter.restore()


class _Filter(QPushButton):
    changed = pyqtSignal()

    def __init__(self, facet, counts):
        super().__init__()
        self.facet = facet
        self.setObjectName('ImportFilter')
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(84)
        self.setMenu(QMenu(self))
        self.menu().addAction(_ANY[facet], self.reset)
        self.menu().addSeparator()
        self.options = {}
        for value in sorted(counts, key=lambda s: (s == UNKNOWN, s != STANDARD, s.casefold())):
            label = _text(value, facet).replace('&', '&&')
            action = self.menu().addAction(f'{label}   ({counts[value]:,})')
            action.setCheckable(True)
            action.toggled.connect(self._update)
            self.options[value] = action
        self._update()

    def selected(self):
        return {name for name, option in self.options.items() if option.isChecked()}

    def reset(self):
        for option in self.options.values():
            with QSignalBlocker(option):
                option.setChecked(False)
        self._update()

    def _update(self):
        values = sorted(self.selected())
        label = (values[0] if len(values) == 1 else
                 f'{len(values)} selected' if values else _ANY[self.facet])
        self._label = label
        self.setAccessibleName(f'{_NAMES[self.facet]} · {label}')
        self.setToolTip(escape(_TIPS[_NAMES[self.facet]]) + '\nChoose one or more. ' +
                        escape(', '.join(values) or label))
        self.setProperty('active', bool(values))
        self.style().unpolish(self)
        self.style().polish(self)
        self._caption()
        self.changed.emit()

    def _caption(self):
        label = 'Any' if self.width() < 136 and self._label == _ANY[self.facet] else self._label
        self.setText('  ' + self.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideRight, max(50, self.width() - 36)).replace('&', '&&'))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._caption()


class ImportVersions(QDialog):
    def __init__(self, review, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Choose game versions · RetroVault')
        self.setObjectName('ImportVersions')
        self.review = review
        self.model = _Versions(review.rows, self)
        self.filters = []
        area = self.screen().availableGeometry()
        self.setMinimumSize(690, 438)
        self.resize(min(1300 if self.model.has_files else 1130, area.width() - 52), min(731, area.height() - 78))

        body = QVBoxLayout(self)
        body.setContentsMargins(20, 17, 20, 17)
        body.setSpacing(11)
        heading = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(2)
        folder = Path(review.directory).name or review.directory
        heading_label = self._label('ADD GAMES   /   ' + folder, 'LibraryEditionEyebrow')
        heading_label.setToolTip(escape(review.directory))
        heading_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.addWidget(heading_label)
        title.addWidget(self._label('Choose game versions', 'LibraryEditionTitle'))
        heading.addLayout(title)
        heading.addStretch()
        self.search = QLineEdit()
        self.search.setObjectName('ImportSearch')
        self.search.setPlaceholderText('Search titles, filenames or tags')
        self.search.setAccessibleName('Search versions')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(240)
        self.search.setMaximumWidth(350)
        self.search.textChanged.connect(self._filter)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.search.setFocus)
        heading.addWidget(self.search, 1)
        body.addLayout(heading)

        filters = QHBoxLayout()
        filters.setSpacing(9)
        for facet, counts in enumerate(self.model.counts):
            if facet == 4 and len(counts) <= 1:
                continue
            column = QVBoxLayout()
            column.setSpacing(5)
            name = self._label(_NAMES[facet], 'ImportField')
            choice = _Filter(facet, counts)
            choice.changed.connect(self._filter)
            name.setBuddy(choice)
            name.setToolTip(_TIPS[_NAMES[facet]])
            self.filters.append(choice)
            column.addWidget(name)
            column.addWidget(choice)
            filters.addLayout(column, 12 if facet == 2 else 10)
        self.clear = self._button('Clear filters', self.reset_filters)
        filters.addWidget(self.clear, 0, Qt.AlignmentFlag.AlignBottom)
        body.addLayout(filters)

        actions = QHBoxLayout()
        self.shown = self._label('', 'ImportField')
        self.shown.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        actions.addWidget(self.shown, 1)
        self.attention = None
        if self.model.has_files:
            self.attention = QPushButton('Files to check')
            self.attention.setAutoDefault(False)
            self.attention.setCheckable(True)
            self.attention.setToolTip('Show only games with missing files or files to check.')
            self.attention.toggled.connect(self._filter)
            actions.addWidget(self.attention)
        self.check_all = self._button('Check shown', partial(self.model.select_visible, True))
        self.uncheck_all = self._button('Uncheck shown', partial(self.model.select_visible, False))
        actions.addWidget(self.check_all)
        actions.addWidget(self.uncheck_all)
        body.addLayout(actions)
        self.table = QTableView()
        self.table.setObjectName('ImportTable')
        self.table.setAccessibleName('Versions to import')
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(1, _GameColumn(self.table))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(51)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(40)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self._toggle)
        body.addWidget(self.table, 1)
        self.empty = self._label('No matching versions. Try clearing a filter or the search.', 'GuideTip')
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(self.empty, 1)
        self.file_info = self._label('', 'ImportPath')
        self.file_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.file_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.table.selectionModel().currentChanged.connect(self._details)
        body.addWidget(self.file_info)
        if self.model.has_files:
            info = QHBoxLayout()
            self.caption = self._label('', 'ImportField')
            self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            info.addWidget(self.caption, 1)
            self.files_button = self._button('View required files…', self._files)
            info.addWidget(self.files_button)
            body.addLayout(info)
        body.addWidget(self._label(_QUALITY_NOTE, 'GuideTip'))

        footer = QHBoxLayout()
        self.total = self._label('Only checked results shown here will be added.', 'ImportCount')
        footer.addWidget(self.total)
        footer.addStretch()
        self.cancel = self._button('Cancel', self.reject)
        footer.addWidget(self.cancel)
        self.confirm = self._button('Import', self.accept)
        self.confirm.setObjectName('ImportAccept')
        footer.addWidget(self.confirm)
        body.addLayout(footer)
        self.model.totals_changed.connect(self._counts)
        self._filter()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Leave room for long titles even on the compact desktop layout.
        widths = ((44, 84, 86, 144, 120) if self.width() < 900 else
                  (48, 130, 120, 169, 184))
        if self.model.has_files:
            widths = (44, 90, 89, 147, 121) if self.width() < 1140 else (46, 114, 112, 162, 145)
            compact = self.width() < 962
            self.table.horizontalHeader().setSectionResizeMode(
                1, QHeaderView.ResizeMode.Interactive if compact else QHeaderView.ResizeMode.Stretch)
            if compact:
                self.table.setColumnWidth(1, 208)
            self.table.setColumnWidth(6, 222 if self.width() < 1140 else 263)
        for column, width in zip((0, 2, 3, 4, 5), widths):
            self.table.setColumnWidth(column, width)

    @staticmethod
    def _label(text, name):
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        return label

    @staticmethod
    def _button(text, action):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def _details(self, current):
        if self.model.has_files:
            row = current.data(_Role.UserRole) if current.isValid() else None
            self.files_button.setEnabled(bool(row and row.files))
            self.caption.setText(_file_caption(row) if row and row.files else 'No extra files identified.')
            self.caption.setToolTip(escape(self.caption.text()))
        if current.isValid():
            row = current.data(_Role.UserRole)
            self.file_info.setText(f'{row.platform}   /   {row.filename}')
            self.file_info.setToolTip(self.model.data(current, _Role.ToolTipRole))
        else:
            self.file_info.clear()

    def _files(self):
        row = self.table.currentIndex().data(_Role.UserRole)
        if row and row.files:
            _RequiredFiles(row, self).open()

    def selected_indices(self):
        return self.model.selected()

    def _counts(self):
        visible, checked = len(self.model.visible), len(self.selected_indices())
        summary = f'{visible:,} of {len(self.review.rows):,} shown'
        if self.review.existing:
            summary += f'   ·   {self.review.existing:,} already in Library'
        self.shown.setText(summary)
        self.shown.setToolTip(summary)
        self.table.setVisible(bool(visible))
        self.empty.setVisible(not visible)
        self.file_info.setVisible(bool(visible))
        self.check_all.setEnabled(checked < visible)
        self.uncheck_all.setEnabled(checked > 0)
        self.confirm.setEnabled(checked > 0)
        self.confirm.setText(f'Import {checked:,} ' + ('version' if checked == 1 else 'versions'))
        self.clear.setEnabled(bool(self.search.text()) or any(f.selected() for f in self.filters)
                              or bool(self.attention and self.attention.isChecked()))

    def _filter(self):
        self.model.filter(self.search.text(), [f.selected() for f in self.filters],
                          bool(self.attention and self.attention.isChecked()))
        if self.model.visible:
            self.table.setCurrentIndex(self.model.index(0, 0))

    def reset_filters(self):
        if self.attention:
            with QSignalBlocker(self.attention):
                self.attention.setChecked(False)
        with QSignalBlocker(self.search):
            self.search.clear()
        for choice in self.filters:
            with QSignalBlocker(choice):
                choice.reset()
        self._filter()

    def _toggle(self, index):
        if index.column() == 6:
            self._files()
        elif index.column() != 0:
            check = self.model.index(index.row(), 0)
            state = check.data(_Role.CheckStateRole)
            self.model.setData(check, _CHECK.Unchecked if state == _CHECK.Checked else _CHECK.Checked,
                               _Role.CheckStateRole)
