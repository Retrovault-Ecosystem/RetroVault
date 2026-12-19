"""On-demand text rows shared by the two Library list presentations."""
from PyQt6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QApplication, QListView, QStyle, QStyledItemDelegate

from ui.library.widgets.game_card import short_system
from ui.themes import PALETTES


class GameListModel(QAbstractListModel):
    def __init__(self, detailed, parent=None):
        super().__init__(parent)
        self.games = []
        self.detailed = detailed

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.games)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.games):
            return None
        game = self.games[index.row()]
        if role in (Qt.ItemDataRole.AccessibleTextRole, Qt.ItemDataRole.ToolTipRole):
            return ' · '.join(str(value) for value in (
                game.name, game.platform, game.year, getattr(game, 'genre', ''),
                getattr(game, 'developer', ''), getattr(game, 'publisher', ''),
                getattr(game, 'core', ''), 'Favorite' if getattr(game, 'favorite', False) else ''
            ) if value)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if self.detailed:
            return f'{game.name}\nSystem: {game.platform}\nYear: {game.year}\nCore: {game.core}'
        return '  •  '.join([game.name, game.platform] + ([str(game.year)] if game.year else []))

    def replace(self, games):
        self.beginResetModel()
        self.games = games
        self.endResetModel()


class _GameRow(QStyledItemDelegate):
    """Paint just the visible titles. Never read artwork while searching."""

    def sizeHint(self, option, index):
        lines = 2 if index.model().detailed else 1
        return QSize(1, lines * (option.fontMetrics.lineSpacing() + 10) + 10)

    def paint(self, painter, option, index):
        model = index.model()
        if not index.isValid() or not 0 <= index.row() < len(model.games):
            return
        game = model.games[index.row()]
        detailed = model.detailed
        theme = option.widget.window().property('vaultTheme') or QApplication.instance().property('vaultTheme')
        palette = PALETTES.get(theme, PALETTES['midnight'])
        selected = option.state & QStyle.StateFlag.State_Selected
        hovered = option.state & QStyle.StateFlag.State_MouseOver
        area = option.rect.adjusted(4, 2, -5, -2)
        painter.save()
        try:
            painter.setClipRect(option.rect)
            painter.setRenderHint(painter.RenderHint.Antialiasing)
            bg = palette.selection if selected else palette.panel if hovered or index.row() % 2 else palette.ground
            painter.setBrush(QColor(bg))
            painter.setPen(QColor(palette.accent) if selected else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(area, 6, 6)
            body = area.adjusted(12, 0, -12, 0)
            system = short_system(game)
            year = str(game.year or '—')

            def line(rect, text, ink, *, bold=False, right=False, small=False):
                font = QFont(option.font)
                if small:
                    font.setPixelSize(12)
                font.setBold(bold)
                painter.setFont(font)
                painter.setPen(QColor(ink))
                align = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
                painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | align,
                                 painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))

            if getattr(game, 'favorite', False):
                line(body, '★', '#ffda87', right=True)
                body.adjust(0, 0, -22, 0)
            if detailed:
                mid = body.center().y()
                heading = QRect(body.left(), mid - 21, body.width(), 22)
                data = QRect(body.left(), mid + 1, body.width(), 20)
                who = getattr(game, 'developer', '') or getattr(game, 'publisher', '')
                details = '   ·   '.join(str(x) for x in (system, getattr(game, 'genre', ''), who) if x)
                line(heading.adjusted(0, 0, -56, 0), str(game.name), '#f6faff', bold=True)
                line(heading, year, palette.accent, right=True, small=True)
                line(data, details, '#b9cde0', small=True)
            else:
                reserved = min(210, body.width() // 3)
                line(body.adjusted(0, 0, -reserved - 10, 0), str(game.name), '#edf6ff', bold=bool(selected))
                line(body.adjusted(body.width()-reserved, 0, 0, 0), system + '   ·   ' + year,
                     palette.accent if selected else '#b9cde0', right=True, small=True)
        finally:
            painter.restore()


class GameListView(QListView):
    currentRowChanged = pyqtSignal(int)

    def __init__(self, detailed=False):
        super().__init__()
        self.setModel(GameListModel(detailed, self))
        self.setItemDelegate(_GameRow(self))
        self.setMouseTracking(True)
        self.setAccessibleName('Game details' if detailed else 'Compact game list')
        self.setUniformItemSizes(True)
        self.setAlternatingRowColors(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.selectionModel().currentChanged.connect(lambda current, previous: self.currentRowChanged.emit(current.row()))

    def set_games(self, games):
        self.model().replace(games)

    def currentRow(self):
        return self.currentIndex().row()

    def setCurrentRow(self, row):
        self.setCurrentIndex(self.model().index(row, 0))
