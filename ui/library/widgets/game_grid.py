"""Viewport-bounded game cards for the Library and the standalone five-column view."""
from math import ceil

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtWidgets import QGridLayout, QScrollArea, QVBoxLayout, QWidget

from ui.library.widgets.game_card import CARD_SIZES, GameCard


class GameGrid(QWidget):
    COLUMNS = 5
    BUFFER_ROWS = 2
    inspect_requested = pyqtSignal()

    def __init__(self, games, details=None, card_size='default', *, responsive=False):
        super().__init__()
        self.details = details
        self.card_size = card_size
        self.responsive = responsive
        self.columns = self.COLUMNS
        self.games = []
        self._range = None
        self._cards = {}
        self._sizing = False
        self._selection = -1
        self.setObjectName('LibraryGrid')
        self.setAccessibleName('Game covers')
        self.setAccessibleDescription('Use the arrow keys to choose a game. Enter opens Game info.')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.container = QWidget()
        self.container.setObjectName('LibraryGridContainer')
        self.canvas = QWidget(self.container)
        self.layout = QGridLayout(self.canvas)
        self.layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.layout.setContentsMargins(5, 5, 5, 5)
        self.layout.setSpacing(12)
        self.scroll = QScrollArea()
        self.scroll.setObjectName('LibraryGridScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.container)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if responsive:
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.addWidget(self.scroll)
        self.scroll.verticalScrollBar().valueChanged.connect(self._render)
        self.scroll.viewport().installEventFilter(self)
        self.update_games(games)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize and hasattr(self, '_row_height'):
            self._reflow()
        return super().eventFilter(obj, event)

    @staticmethod
    def _retire(card):
        card.hide()
        card.setParent(None)
        card.deleteLater()

    def _clear(self):
        while self.layout.count():
            item = self.layout.takeAt(0)
            if item.widget():
                self._retire(item.widget())
        self._cards = {}

    def update_games(self, games):
        self._clear()
        self.games = list(games)
        self._rows = {id(game): index for index, game in enumerate(self.games)}
        self._selection = self._rows.get(id(getattr(self.details, 'current_game', None)), -1)
        self._range = None
        # A single probe captures font metrics, reserving room for the largest
        # badge row. Rendering is bounded even when the last game has editions.
        if self.games:
            sample = next((g for g in self.games if len(getattr(g, 'variants', []) or []) > 1), self.games[0])
            probe = self._new_card(sample)
            probe.ensurePolished()
            self._row_height = probe.sizeHint().height() + self.layout.verticalSpacing()
            self._cards[id(sample)] = probe
        else:
            self._row_height = 1
        self._reflow()

    def _new_card(self, game):
        card = GameCard(game, card_size=self.card_size)
        card.clicked.connect(lambda g=game: self._pick(g, mouse=True))
        return card

    def _reflow(self):
        if self._sizing:
            return
        self._sizing = True
        try:
            width = CARD_SIZES[self.card_size][0]
            margins = self.layout.contentsMargins()
            available = self.scroll.viewport().width() - margins.left() - margins.right()
            columns = self.COLUMNS
            if self.responsive and self.isVisible():
                columns = max(1, (available + 12) // (width + 12))
            used = min(columns, len(self.games))
            gap = 12
            if self.responsive and columns > 1 and used == columns:
                gap = min(30, max(12, (available - width * columns) // (columns - 1)))
            self.layout.setHorizontalSpacing(gap)
            bar = self.scroll.verticalScrollBar()
            anchor = bar.value() // self._row_height * self.columns
            rows = 1 + self.scroll.viewport().height() // self._row_height
            was_in_view = anchor <= self._selection < anchor + rows * self.columns
            changed = columns != self.columns
            self.columns = columns
            self.container.setMinimumSize(
                used * width + max(0, used - 1)*gap + margins.left() + margins.right(),
                ceil(len(self.games)/columns)*self._row_height + margins.top() + margins.bottom())
            if changed:
                bar.setValue(anchor // columns * self._row_height)
                if was_in_view:
                    self.reveal()
        finally:
            self._sizing = False
        self._render()

    def _render(self, *_):
        if self._sizing or not hasattr(self, '_row_height'):
            return
        rows = ceil(len(self.games) / self.columns)
        viewport = self.scroll.viewport()
        top = min(max(0, rows-1), self.scroll.verticalScrollBar().value() // self._row_height)
        first = max(0, top - self.BUFFER_ROWS)
        last = min(rows, top + ceil(viewport.height() / self._row_height) + 1 + self.BUFFER_ROWS)
        width = self.container.minimumWidth()
        inset = max(0, (viewport.width() - width)//2) if self.responsive and len(self.games) >= self.columns else 0
        key = (first, last, self.columns, width, inset)
        if key == self._range:
            return
        self._range = key
        previous, self._cards = self._cards, {}
        while self.layout.count():
            self.layout.takeAt(0)
        for row in range(self.layout.rowCount()):
            self.layout.setRowMinimumHeight(row, 0)
        for row in range(last - first):
            self.layout.setRowMinimumHeight(row, self._row_height - self.layout.verticalSpacing())
        start = first * self.columns
        for offset, game in enumerate(self.games[start:last*self.columns]):
            card = previous.pop(id(game), None) or self._new_card(game)
            self._cards[id(game)] = card
            self.layout.addWidget(card, offset // self.columns, offset % self.columns)
            card.set_selected(start + offset == self._selection)
            card.show()
        for card in previous.values():
            self._retire(card)
        margins = self.layout.contentsMargins()
        self.canvas.setGeometry(inset, first * self._row_height, width,
                                max(1, (last-first)*self._row_height + margins.top() + margins.bottom()))
        self.layout.activate()

    def set_card_size(self, card_size):
        if self.card_size != card_size:
            delta = CARD_SIZES[card_size][2] - CARD_SIZES[self.card_size][2]
            self.card_size = card_size
            for card in self._cards.values():
                card.set_card_size(card_size)
            if self.games:
                self._row_height += delta
            self._range = None
            self._reflow()

    def select_game(self, game):
        self._selection = self._rows.get(id(game), -1)
        for card in self._cards.values():
            card.set_selected(card.game is game)

    def reveal(self):
        if self._selection < 0:
            return
        bar = self.scroll.verticalScrollBar()
        row = self._selection // self.columns * self._row_height
        if row < bar.value() or self._row_height >= self.scroll.viewport().height():
            bar.setValue(row)
        elif row + self._row_height + 5 > bar.value() + self.scroll.viewport().height():
            bar.setValue(row + self._row_height + 5 - self.scroll.viewport().height())

    def _pick(self, game, *, mouse=False):
        if mouse:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.select_game(game)
        if self.details:
            self.details.show_game(game)
        if not mouse:
            self.reveal()

    def keyPressEvent(self, event):
        if not self.games or event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return super().keyPressEvent(event)
        key = event.key()
        page = max(1, self.scroll.viewport().height() // self._row_height) * self.columns
        delta = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -self.columns,
                 Qt.Key.Key_Down: self.columns, Qt.Key.Key_PageUp: -page, Qt.Key.Key_PageDown: page}
        if key in delta:
            index = 0 if self._selection < 0 else self._selection + delta[key]
        elif key == Qt.Key.Key_Home:
            index = 0
        elif key == Qt.Key.Key_End:
            index = len(self.games)-1
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self._selection < 0:
                self._pick(self.games[0])
            self.inspect_requested.emit()
            return
        else:
            return super().keyPressEvent(event)
        self._pick(self.games[min(len(self.games)-1, max(0, index))])
