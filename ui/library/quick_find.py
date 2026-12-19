"""Find a local game from any page without triggering launch, import or download."""
from PyQt6.QtCore import QEvent, QSignalBlocker, QTimer, Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QSizePolicy, QVBoxLayout,
)

from services.emulators.play_setup import target
from services.library.query import find_games, search_entry
from ui.library.views.game_list import GameListView


class QuickFind(QDialog):
    """Index in short batches. An old result can never open a replacement edition."""

    def __init__(self, window, library):
        super().__init__(window)
        self.library = library
        self.pages = window.pages
        self.setup = window.play_setup
        self.setWindowTitle('Quick Find')
        self.setObjectName('QuickFind')
        self.resize(710, 539)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 18)
        box.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel('Quick Find')
        title.setObjectName('LibraryTitle')
        header.addWidget(title)
        header.addStretch()
        self.scope = QComboBox()
        self.scope.setAccessibleName('Search within')
        self.scope.addItem('All games', 'all')
        self.scope.addItem('Favorites', 'favorites')
        self.scope.addItem('Multiple editions', 'editions')
        self.scope.addItem('No cover linked', 'artwork')
        self.scope.addItem('Needs setup', 'setup')
        header.addWidget(self.scope)
        box.addLayout(header)
        self.query = QLineEdit()
        self.query.setObjectName('FindQuery')
        self.query.setAccessibleName('Find in the whole Library')
        self.query.setPlaceholderText('Search by game, system, year, genre, developer or publisher…')
        self.query.setClearButtonEnabled(True)
        self.query.installEventFilter(self)
        box.addWidget(self.query)
        self.summary = QLabel()
        self.summary.setObjectName('LibrarySubtitle')
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        box.addWidget(self.summary)
        self.results = GameListView(detailed=True)
        self.results.setAccessibleName('Quick Find results')
        box.addWidget(self.results, 1)
        footer = QHBoxLayout()
        self.hint = QLabel('↑ ↓   Choose a game     ·     Esc   Cancel')
        self.hint.setObjectName('LibrarySubtitle')
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.hint, 1)
        close = QPushButton('Cancel')
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        self.inspect = QPushButton('Show in Library')
        self.inspect.setAutoDefault(False)
        self.inspect.setObjectName('PakAction')
        self.inspect.setToolTip('Select the game and open Game info. This does not launch it.')
        footer.addWidget(self.inspect)
        box.addLayout(footer)
        self._entries = []
        self._indexer = QTimer(self)
        self._indexer.timeout.connect(self._extend)
        self._indexer.setInterval(1)
        self._require_choice = False
        self.query.textChanged.connect(self._filter)
        self.scope.currentIndexChanged.connect(self._filter)
        self.results.currentRowChanged.connect(self._select)
        self.results.activated.connect(self.choose)
        self.query.returnPressed.connect(self.choose)
        self.inspect.clicked.connect(self.choose)
        self.library.catalog_changed.connect(self._invalidate)
        self.setup.updated.connect(self._setup_changed)
        self.setup.list_requested.connect(lambda: self.begin(scope='setup'))

    def begin(self, *, scope='all'):
        if self.isVisible():
            return
        with QSignalBlocker(self.query), QSignalBlocker(self.scope):
            self.query.clear()
            self.scope.setCurrentIndex(self.scope.findData(scope))
        self._require_choice = False
        self._filter()
        self.open()
        self.query.setFocus()

    def hideEvent(self, event):
        self._indexer.stop()
        self.results.set_games([])
        super().hideEvent(event)

    def _invalidate(self):
        self._entries.clear()
        if self.isVisible():
            self._filter(changed=True)

    def _setup_changed(self):
        if self.isVisible() and self.scope.currentData() == 'setup':
            self._filter(changed=True)

    def artwork_updated(self):
        if self.isVisible() and self.scope.currentData() == 'artwork':
            self._filter(changed=True)

    def _extend(self):
        games = self.library.all_games
        offset = len(self._entries)
        self._entries.extend(search_entry(g) for g in games[offset:offset + 1000])
        if len(self._entries) == len(games):
            self._indexer.stop()
            self._filter(changed=self._require_choice)

    def _filter(self, *_, changed=False):
        self._require_choice = changed
        self.hint.setText('↑ ↓   Choose a game     ·     Esc   Cancel')
        text = self.query.text().strip()
        games = self.library.all_games
        self._indexer.stop()
        if text and len(self._entries) < len(games):
            if len(games) <= 1000:
                self._entries = [search_entry(game) for game in games]
            else:
                self.results.set_games([])
                self.inspect.setEnabled(False)
                self.summary.setText('Searching the local Library…')
                self._indexer.start()
                return
        if text:
            games = find_games(self._entries, text)
        scope = self.scope.currentData()
        if scope == 'favorites':
            games = [g for g in games if getattr(g, 'favorite', False)]
        elif scope == 'editions':
            games = [g for g in games if len(getattr(g, 'variants', ()) or ()) > 1]
        elif scope == 'artwork':
            games = [g for g in games if not getattr(g, 'artwork', '')]
        elif scope == 'setup':
            games = [g for g in games if target(g) in self.setup.issues]
        self.results.set_games(games)
        self.results.scrollToTop()
        self.results.setCurrentRow(0 if games and not changed else -1)
        self._select()
        if not self.library.all_games:
            self.summary.setText('Your Library is empty. Choose Add games in the Library and pick a folder.')
        elif not games:
            self.summary.setText('No matches. Try a shorter search or choose All games.')
        elif changed:
            self.summary.setText('The Library changed. Choose a game again.')
        else:
            count = '1 game' if len(games) == 1 else f'{len(games):,} games'
            self.summary.setText(count + '   ·   Enter opens Game info without launching.')

    def _select(self):
        row = self.results.currentRow()
        self.inspect.setEnabled(row >= 0)
        if row >= 0:
            if self._require_choice:
                self.summary.setText('Enter opens Game info without launching.')
            self._require_choice = False
            game = self.results.model().games[row]
            hidden = id(game) not in self.library.grid._rows
            self.hint.setText('Showing this game will clear Library filters.' if hidden else
                              '↑ ↓   Choose a game     ·     Esc   Cancel')

    def eventFilter(self, watched, event):
        if watched is self.query and event.type() == QEvent.Type.KeyPress:
            direction = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
            if direction and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                count = self.results.model().rowCount()
                if count:
                    row = max(0, min(count - 1, self.results.currentRow() + direction))
                    self.results.setCurrentRow(row)
                return True
        return super().eventFilter(watched, event)

    def choose(self):
        row = self.results.currentRow()
        if (self._require_choice or not self.isVisible() or self._indexer.isActive()
                or not 0 <= row < self.results.model().rowCount()):
            return
        game = self.results.model().games[row]
        if not any(current is game for current in self.library.all_games):
            self._invalidate()
            return
        self.accept()
        self.pages.show_page('Library')
        self.library.inspect_game(game)
