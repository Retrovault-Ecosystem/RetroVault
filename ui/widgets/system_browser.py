"""Family navigation using the existing system list and Library selection roles."""
from dataclasses import dataclass
import re
import unicodedata

from PyQt6.QtCore import QSignalBlocker, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QAbstractItemView

from services.retroarch.system_index import CORE_NAMES

KEY = Qt.ItemDataRole.UserRole
FAMILY = KEY + 1
KINDS = {
    'console': 'Consoles', 'handheld': 'Handhelds', 'arcade': 'Arcade',
    'computer': 'Computers', 'virtual': 'Virtual consoles',
    'engine': 'Game engines', 'game': 'Game ports',
}


def words(value):
    text = unicodedata.normalize('NFKD', value).casefold()
    plain = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[a-z0-9]+', plain.replace('+', ' plus ')))


@dataclass(frozen=True)
class Entry:
    family: str
    name: str
    kind: str
    key: str
    aliases: str
    collections: tuple
    cores: tuple

    @property
    def core_names(self):
        return tuple(sorted({CORE_NAMES[k] for k in self.cores}, key=str.casefold))

    def index(self, platform):
        extra = ()
        if platform:
            aliases = platform.aliases or ()
            extra = (platform.name, *(aliases if not isinstance(aliases, str) else [aliases]))
        primary = (self.family, self.name, self.aliases, *extra, *self.collections)
        terms = tuple(words(str(s)) for s in (*primary, *self.cores, *self.core_names))
        return (' ' + ' '.join(terms), ' ' + ' '.join(t.replace(' ', '') for t in terms))


class SystemBrowser(QListWidget):
    """One open family when browsing. Searching reveals matching children directly."""

    selection_updated = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.headers = {}
        self.rows = {}
        self.entries = {}
        self.terms = {}
        self.members = {}
        self.names = {}
        self.open_family = None
        self.remembered = None
        self.filtered = False
        self.setAccessibleName('Systems by family')
        self.setAccessibleDescription(
            'Choose a family to show its systems. Right opens a family. Left closes it.')
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.itemClicked.connect(self.toggle)
        self.setUniformItemSizes(True)

    def populate(self, families, platforms):
        # Include additional Library platforms even if an older menu has no row yet.
        catalog = {group: [Entry(group, *r) for r in entries]
                   for group, entries in families.items()}
        seen = {entry.key for items in catalog.values() for entry in items}
        for key, platform in platforms.items():
            if key not in seen:
                kind = next((c for c in platform.categories or () if c in KINDS), '')
                catalog.setdefault('Other systems', []).append(
                    Entry('Other systems', platform.name, kind, key, '', (), ()))
        for family, entries in catalog.items():
            header = QListWidgetItem(family)
            header.setData(FAMILY, family)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            header.setForeground(QBrush(QColor('#dcecff')))
            header.setSizeHint(QSize(100, max(34, self.fontMetrics().height() + 12)))
            self.addItem(header)
            self.headers[family] = header
            for entry in entries:
                item = QListWidgetItem('      ' + entry.name)
                item.setData(KEY, entry.key)
                item.setData(FAMILY, family)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, entry.name)
                if entry.key not in platforms:
                    item.setToolTip(entry.name + ' · Information only')
                item.setSizeHint(header.sizeHint())
                self.addItem(item)
                self.rows[entry.key] = item
                self.entries[entry.key] = entry
                self.terms[entry.key] = entry.index(platforms.get(entry.key))
                for part in (entry.name, *entry.name.split(' · '), *entry.aliases.split()):
                    self.names.setdefault(words(part), set()).add(entry.key)

    def matches(self, key, query):
        if not query:
            return True
        if query in self.names and len(query) <= 4:
            return key in self.names[query]
        terms, compact = self.terms[key]
        # Match at word starts. "NES" should find the Nintendo console, not Genesis.
        return (' ' + query.replace(' ', '') in compact
                or all(' ' + word in terms for word in query.split()))

    def _reveal(self, family, expanded):
        keys = self.members[family]
        header = self.headers[family]
        count = len(keys)
        arrow = '▾' if expanded else '▸'
        header.setText(f'{arrow}   {family}   ·   {count}')
        state = 'expanded' if expanded else 'collapsed'
        header.setData(Qt.ItemDataRole.AccessibleTextRole, f'{family}, {count}, {state}')
        for key in keys:
            self.rows[key].setHidden(not expanded)

    def filter_rows(self, search, kind, local_ids):
        current = self.currentItem()
        previous = current.data(KEY) if current else None
        query = words(search)
        filtered = bool(search.strip() or kind)
        if not self.filtered and filtered:
            self.remembered = previous
        if self.filtered and not filtered:
            previous = self.remembered
        self.filtered = filtered
        self.members = {g: [] for g in self.headers}
        first = None
        with QSignalBlocker(self):
            for key, entry in self.entries.items():
                fits = (key in local_ids if kind == 'local' else not kind or entry.kind == kind)
                if fits and (not search.strip() or query and self.matches(key, query)):
                    self.members[entry.family].append(key)
                    first = first or key
                else:
                    self.rows[key].setHidden(True)
            for group, keys in self.members.items():
                self.headers[group].setHidden(not keys)
                self._reveal(group, bool(keys) and (filtered or group == self.open_family))
            selected = self.rows.get(previous)
            if not selected or selected.isHidden():
                selected = self.rows.get(first) if filtered else self.headers.get(self.open_family)
            self.setCurrentItem(selected)
            if selected:
                self.scrollToItem(selected, QAbstractItemView.ScrollHint.PositionAtCenter)
            else:
                self.scrollToTop()
        # The selected key may be unchanged while the result count or Library changed.
        self.selection_updated.emit()
        return sum(map(len, self.members.values()))

    def toggle(self, item):
        if item.data(KEY):
            return
        family = item.data(FAMILY)
        keys = self.members.get(family)
        if not keys:
            return
        first = self.rows[keys[0]]
        show = first.isHidden()
        if not self.filtered:
            if self.open_family and self.open_family != family:
                self._reveal(self.open_family, False)
            self.open_family = family if show else None
        self._reveal(family, show)
        self.setCurrentItem(first if show else item)
        if show:
            self.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item:
            key = event.key()
            family = item.data(FAMILY)
            if key == Qt.Key.Key_Left:
                header = self.headers[family]
                self.setCurrentItem(header)
                if not self.filtered:
                    self.open_family = None
                self._reveal(family, False)
                return
            if not item.data(KEY):
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                    self.toggle(item)
                    return
                if key == Qt.Key.Key_Right:
                    self._reveal(family, True)
                    if not self.filtered:
                        if self.open_family and self.open_family != family:
                            self._reveal(self.open_family, False)
                        self.open_family = family
                    self.setCurrentItem(self.rows[self.members[family][0]])
                    return
        super().keyPressEvent(event)
