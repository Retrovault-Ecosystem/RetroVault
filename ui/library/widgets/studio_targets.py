"""Choose a Library card or the exact file it represents without changing the Library selection."""
from collections import Counter
from copy import copy
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import Qt, QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import QFrame, QGridLayout, QLabel, QLineEdit, QSizePolicy

from services.library.identity import game_identity
from services.media_paks import MOVIE_SYSTEMS
from ui.pages.artwork import _combo
from .game_edition_launcher import GameEditionLauncher


def _field(row, key):
    return str((row.get(key) if isinstance(row, dict) else getattr(row, key, '')) or '')


def file_key(variant):
    return _field(variant, 'local_file_id'), _field(variant, 'rom')


def card_key(game):
    return _field(game, 'rvdb_platform_id'), *file_key(game)


def _label(text):
    label = QLabel(text)
    label.setObjectName('LibrarySubtitle')
    return label


def current_card(games, requested):
    """Playlist entries may be separate objects. A title match alone is never enough."""
    if requested is None:
        return None
    key = card_key(requested)
    matches = [g for g in games if card_key(g) == key]
    if not any(key[1:]) or len(matches) != 1:
        raise ValueError('This game changed. Choose it again in the Library.')
    return matches[0]


def edition_for(card, variant):
    key = file_key(variant)
    rows = GameEditionLauncher.variants_for_game(card)
    if (not any(key) or sum(file_key(row) == key for row in rows) != 1
            or (key[0] and sum(file_key(row)[0] == key[0] for row in rows) != 1)):
        raise ValueError('This file is missing or has a duplicate ID. Scan your games again.')
    selected = copy(card)
    selected.local_file_id, selected.rom = key
    if isinstance(variant, dict) and 'rvdb_game_id' in variant:
        selected.rvdb_game_id = variant['rvdb_game_id']
    selected.variants = []
    game_identity(selected)
    return selected


class TargetPicker(QFrame):
    """All row data are indices into fixed snapshots. Free text only filters the list."""

    changed = pyqtSignal()

    def __init__(self, games, game=None, platform='', playing=None):
        super().__init__()
        self.setObjectName('PakPanel')
        self.playing = playing is not None
        self.catalog = tuple(games)
        game = current_card(self.catalog, game)
        self.pinned = (card_key(game), file_key(playing)) if self.playing else None
        if game is not None:
            platform = game.rvdb_platform_id
            if not platform and self.playing:
                raise ValueError('RetroVault couldn’t identify the system for this game. '
                                 'Check the game filename and refresh the Library.')
        if platform and platform not in MOVIE_SYSTEMS:
            raise ValueError('Choose a system connected to the Library first.')
        self.scope = _combo('Apply changes to')
        self.scope.addItem('One game', 'game')
        self.scope.addItem('One system', 'system')
        self.scope.addItem('All systems', 'default')
        self.scope.setCurrentIndex(0 if game is not None else 1 if platform else 2)
        self.system = _combo('System to customize')
        counts = Counter(_field(g, 'rvdb_platform_id') for g in self.catalog)
        for key, name in sorted(MOVIE_SYSTEMS.items(), key=lambda kv: (not counts[kv[0]], kv[1].casefold())):
            self.system.addItem(f'{name}  ·  {counts[key]:,}' if counts[key] else name, key)
        if platform:
            self.system.setCurrentIndex(self.system.findData(platform))
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a game…')
        self.search.setAccessibleName('Search this system by game or filename')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(80)
        self.games = _combo('Game to customize')
        self.files = _combo('Game file for the frame, overlay or filter')
        self.file_label = _label('Game file')
        self.game_label = _label('Game')
        self.system_label = _label('System')
        layout = QGridLayout(self)
        layout.setContentsMargins(13, 9, 13, 9)
        layout.setHorizontalSpacing(11)
        layout.setVerticalSpacing(6)
        layout.addWidget(_label('Change'), 0, 0)
        layout.addWidget(self.scope, 0, 1)
        layout.addWidget(self.system_label, 0, 2)
        layout.addWidget(self.system, 0, 3)
        layout.addWidget(self.game_label, 1, 0)
        layout.addWidget(self.search, 1, 1)
        layout.addWidget(self.games, 1, 2, 1, 2)
        layout.addWidget(self.file_label, 2, 0)
        layout.addWidget(self.files, 2, 1, 1, 3)
        layout.setColumnStretch(1, 2)
        layout.setColumnStretch(3, 5)
        for widget in (self.system, self.games, self.files):
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            widget.setEnabled(not self.playing)
        for combo in (self.games, self.files, self.system):
            combo.setMaxVisibleItems(14)
        self._system(game, playing)
        self.system.currentIndexChanged.connect(lambda: self._system())
        self.games.currentIndexChanged.connect(lambda: self._game())
        self.games.activated.connect(self._pick_match)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._first)
        self.files.currentIndexChanged.connect(self._update)
        self.scope.currentIndexChanged.connect(self._update)

    @property
    def key(self):
        return self.scope.currentData()

    @property
    def platform(self):
        return self.system.currentData() if self.key != 'default' else ''

    @property
    def game(self):
        index = self.games.currentData()
        return self.rows[index] if index is not None and self.key == 'game' else None

    def binding(self):
        """Snapshot the file separately from the mutable model during modal file pickers."""
        if self.game is None:
            return self.key, self.platform
        index = self.files.currentIndex()
        edition = file_key(self.variants[index]) if index >= 0 else ()
        return self.key, self.platform, card_key(self.game), edition

    def target(self):
        if self.key == 'default':
            return None
        if self.key == 'system' and self.platform:
            return SimpleNamespace(rvdb_platform_id=self.platform)
        if self.game is None or self.files.currentIndex() == -1:
            raise ValueError('Pick a game first.')
        return edition_for(self.game, self.variants[self.files.currentIndex()])

    def matches_launch(self, game, variant):
        if self.pinned != (card_key(game), file_key(variant)):
            return False
        edition_for(game, variant)
        return True

    def _system(self, game=None, playing=None):
        with QSignalBlocker(self.search):
            self.search.clear()
        key = self.system.currentData()
        self.rows = sorted((g for g in self.catalog if _field(g, 'rvdb_platform_id') == key),
                           key=lambda g: (g.name.casefold(), file_key(g)))
        names = Counter(g.name.casefold() for g in self.rows)
        self.labels, self.search_terms = [], []
        for n, item in enumerate(self.rows):
            label = item.name
            if names[label.casefold()] > 1:
                label += f'  ·  {Path(file_key(item)[1]).name}  ·  #{n+1}'
            self.labels.append(label)
            names_in_box = [Path(file_key(v)[1]).name for v in getattr(item, 'variants', ()) or ()]
            self.search_terms.append('\n'.join((label, Path(file_key(item)[1]).name, *names_in_box)).casefold())
        self._populate(game)
        self._game(playing)

    def _populate(self, game):
        text = self.search.text().strip().casefold()
        with QSignalBlocker(self.games):
            self.games.clear()
            self.games.addItem('Choose a game…' if self.rows else 'No games on this system')
            for n, item in enumerate(self.rows):
                name = self.labels[n]
                filename = file_key(item)[1]
                if text and text not in self.search_terms[n]:
                    continue
                self.games.addItem(name, n)
                self.games.setItemData(self.games.count()-1, filename, Qt.ItemDataRole.ToolTipRole)
                if item is game:
                    self.games.setCurrentIndex(self.games.count()-1)
            if text and self.games.count() == 1:
                self.games.setItemText(0, 'No matching games')

    def _filter(self):
        old = self.variants[self.files.currentIndex()] if self.files.currentIndex() >= 0 else None
        self._populate(self.game)
        self._game(old if self.game is not None else None)

    def _first(self):
        if self.games.count() == 2:
            self.games.setCurrentIndex(1)
            # Only an explicit selection may switch to an alternate file.
            self._pick_match()
        elif self.games.count() > 2:
            self.games.showPopup()

    def _pick_match(self):
        text = self.search.text().strip().casefold()
        if self.playing or not text or self.game is None or text in self.game.name.casefold():
            return
        matches = [n for n, variant in enumerate(self.variants) if text in Path(file_key(variant)[1]).name.casefold()]
        if len(matches) == 1:
            self.files.setCurrentIndex(matches[0])

    def _game(self, playing=None):
        index = self.games.currentData()
        item = self.rows[index] if index is not None else None
        self.variants = tuple(GameEditionLauncher.variants_for_game(item)) if item else ()
        chosen = file_key(playing if playing is not None else item)
        with QSignalBlocker(self.files):
            self.files.clear()
            for n, row in enumerate(self.variants):
                _, filename = file_key(row)
                label = Path(filename).name or _field(row, 'name') or 'Game'
                self.files.addItem(f'{n+1}  ·  {label}' if len(self.variants) > 1 else label)
                self.files.setItemData(n, filename, Qt.ItemDataRole.ToolTipRole)
                if file_key(row) == chosen:
                    self.files.setCurrentIndex(n)
        if playing is not None and (not self.variants or file_key(self.variants[self.files.currentIndex()]) != chosen):
            raise ValueError('The edition changed. Choose the game again.')
        self._update()

    def _update(self):
        self.system_label.setVisible(self.key != 'default')
        self.system.setVisible(self.key != 'default')
        show = self.key == 'game'
        self.game_label.setVisible(show)
        self.search.setVisible(show and not self.playing)
        self.search.setEnabled(bool(self.rows))
        self.games.setVisible(show)
        self.files.setToolTip(self.files.currentData(Qt.ItemDataRole.ToolTipRole) or '')
        self.games.setToolTip(self.games.currentData(Qt.ItemDataRole.ToolTipRole) or '')
        self.changed.emit()

    def show_file_choice(self, enabled):
        visible = enabled and self.key == 'game' and len(self.variants) > 1
        self.files.setVisible(visible)
        self.file_label.setVisible(visible)
