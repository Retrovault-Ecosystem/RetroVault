"""An offline Library view for discovery. Never starts an emulator or adds a ROM."""
from types import SimpleNamespace

from PyQt6.QtCore import Qt, QSize, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPixmap, QPen, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSizePolicy, QStackedWidget,
    QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from services.artwork.catalog import Stopped
from services.artwork.collection import key_for
from services.artwork.download import RUN_LIMIT
from services.game_catalog import browse, store
from services.game_catalog.library import LocalGame
from services.game_catalog.platforms import MCSOFTSERVE, OBERON, RVVM, extra_media
from services.game_catalog.sync import synchronize
from ui.library.widgets.box_art import picture
from ui.library.widgets.game_card import CoverLabel
from ui.widgets.media_download import MediaThread


_SPECIAL_SYSTEMS = {
    MCSOFTSERVE: 'McSoftServe is a standalone simulator. There are no separate games to add.',
    OBERON: 'This program runs inside an Oberon system disk.',
    RVVM: 'Debian games for a Linux guest. Compatibility with RVVM is untested.',
}


def _scope(card, selected_system):
    if card.owners:
        return ('In Games · Local artwork only.' if card.item.ident < 0
                else 'In Games · Open your copy to play.')
    if selected_system == RVVM or card.item.source == 'Debian RISC-V':
        return _SPECIAL_SYSTEMS[RVVM]
    if card.item.system in _SPECIAL_SYSTEMS:
        return _SPECIAL_SYSTEMS[card.item.system]
    if extra_media(card.item.title):
        return 'Catalog only · This entry is listed for reference.'
    if card.item.system.startswith('catalog.'):
        return 'Catalog only · This system is available for browsing.'
    return 'Catalog only · Add a game file and a compatible core to play.'


def _button(word, tip, slot, primary=False):
    button = QPushButton(word)
    button.setAccessibleName(word)
    button.setAccessibleDescription(tip)
    button.setToolTip(tip)
    button.setObjectName('CorePrimary' if primary else 'CoreAction')
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def _label(text='', name=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _combo(title):
    control = QComboBox()
    control.setAccessibleName(title)
    control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    control.setMinimumContentsLength(8)
    control.setMaxVisibleItems(16)
    control.setToolTip(title)
    return control


class _Tiles(QStyledItemDelegate):
    """A single draw for each visible row. No files, scaling jobs or network in paint()."""
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        row = self.parent().item(index.row())
        if row is None or not getattr(row, 'card', None):
            return
        card, cover = row.card, row.cover
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hot = bool(option.state & QStyle.StateFlag.State_MouseOver)
        tile = option.rect.adjusted(5, 5, -5, -5)
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            accent = QColor('#63dec0') if card.owners else QColor('#70c3ff')
            painter.setPen(QPen(accent if selected else QColor('#51718c' if hot else '#293f56'),
                                2 if selected else 1))
            painter.setBrush(QColor('#193450' if selected else '#172b40' if hot else '#122235'))
            painter.drawRoundedRect(tile, 11, 11)
            area = tile.adjusted(9, 9, -9, -58)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#0b1523'))
            painter.drawRoundedRect(area, 6, 6)
            fitted = cover.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(area.topLeft(), fitted)
            target.moveCenter(area.center())
            painter.drawPixmap(target, cover)
            font = QFont(option.font)
            font.setPixelSize(14)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor('#f3f7ff'))
            left = tile.x() + 11
            caption = QRect(left, area.bottom()+6, tile.width()-22, 22)
            title = painter.fontMetrics().elidedText(card.item.title, Qt.TextElideMode.ElideRight, caption.width())
            painter.drawText(caption, Qt.AlignmentFlag.AlignVCenter, title)
            font.setPixelSize(12)
            font.setWeight(QFont.Weight.Medium)
            painter.setFont(font)
            painter.setPen(accent if card.owners else QColor('#abc1d6'))
            meta = 'In Games' if card.owners else card.item.system_name
            if card.item.year:
                meta += '  ·  ' + str(card.item.year)
            painter.drawText(caption.translated(0, 20), Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, caption.width()))
        finally:
            painter.restore()


class Gallery(QListWidget):
    def __init__(self):
        super().__init__()
        self.setAccessibleName('Game catalog. Select a title to see its cover and availability.')
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setGridSize(QSize(168, 238))
        self.setItemDelegate(_Tiles(self))
        self.setMinimumSize(200, 130)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        width = max(self.viewport().width() - 2, 130)
        columns = max(1, width // 163)
        step = min(202, width // columns)
        size = QSize(step, min(260, int(step * .99) + 75))
        if size != self.gridSize():
            self.setGridSize(size)

    def display(self, cards, covers, selected):
        self.clear()
        chosen = 0
        label = CoverLabel()
        label.setFixedSize(224, 280)
        for i, card in enumerate(cards):
            item = card.item
            if item.ident == selected:
                chosen = i
            row = QListWidgetItem()
            row.card = card
            image = covers.get(item.ident)
            if image is not None and not image.isNull():
                row.cover = QPixmap.fromImage(image)
                row.real = True
            else:
                label.set_missing(SimpleNamespace(name=item.title, platform=item.system_name))
                row.cover = label.grab()
                row.real = False
            text = f'{item.title} · {item.system_name} · {card.status}'
            row.setText(text)
            row.setToolTip(text + ('' if row.real else '\nRetroVault title card'))
            self.addItem(row)
        if cards:
            self.setCurrentRow(chosen)
        if not chosen:
            self.scrollToTop()


class GameCatalogPage(QWidget):
    """One cancellable worker. Navigation remains usable during lookups."""
    idle = pyqtSignal()

    def __init__(self, pages, library, artwork, parent=None):
        super().__init__(parent)
        self.setObjectName('CatalogWorkspace')
        self.pages, self.library, self.artwork = pages, library, artwork
        self.worker = self.page = None
        self.closing = self.pending = False
        self.offset = 0
        self.selected = None
        self.intent = ''
        self._system_ids = ()
        self._tried = set()
        self._received = 0
        self._resume_scroll = None
        self._build()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._read)
        self.visible_timer = QTimer(self)
        self.visible_timer.setSingleShot(True)
        self.visible_timer.setInterval(450)
        self.visible_timer.timeout.connect(self._visible_covers)
        self.grid.verticalScrollBar().valueChanged.connect(self._schedule_visible)
        self.on_demand.toggled.connect(self._demand_changed)
        self.search.textChanged.connect(self._filter)
        self.system.currentIndexChanged.connect(self._filter)
        self.view.currentIndexChanged.connect(self._filter)
        self.grid.currentItemChanged.connect(self._selected)
        self.grid.itemActivated.connect(self._activated)
        artwork.idle.connect(self._changed)
        artwork.changed.connect(self._changed)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 12, 17, 14)
        layout.setSpacing(10)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setAccessibleName('Search catalog titles and alternate names')
        self.search.setPlaceholderText('Find a game…')
        self.search.setMaxLength(128)
        self.search.setClearButtonEnabled(True)
        self.system = _combo('Choose a system. Type its first few letters to jump to it.')
        self.system.addItem('All systems', '')
        self.view = _combo('Choose which games to show')
        for title, value in (('Highlights', 'highlights'), ('All titles', 'all'), ('In my Games', 'linked'),
                             ('Saved covers', 'saved'), ('Catalog only', 'unowned'),
                             ('Cover listed', 'covered'), ('No listed cover', 'missing')):
            self.view.addItem(title, value)
        filters.addWidget(self.search, 5)
        filters.addWidget(self.system, 5)
        filters.addWidget(self.view, 3)
        self.reset = _button('Reset', 'Return to highlights and clear catalog filters.', self._reset)
        filters.addWidget(self.reset)
        layout.addLayout(filters)
        self.body = QStackedWidget()
        layout.addWidget(self.body, 1)
        self.grid = Gallery()
        self.body.addWidget(self.grid)
        self.message = QWidget()
        self.body.addWidget(self.message)
        empty = QVBoxLayout(self.message)
        empty.addStretch()
        self.explain = _label('', 'SectionTitle')
        self.explain.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.explain.setWordWrap(True)
        empty.addWidget(self.explain)
        self.begin = _button('Get game catalog', 'Download a searchable list of titles and cover references.',
                             self._sync, True)
        empty.addWidget(self.begin, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch()
        self.selection = QFrame()
        self.selection.setObjectName('CorePanel')
        details = QHBoxLayout(self.selection)
        details.setContentsMargins(12, 9, 12, 9)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        self.title = _label('', 'SectionTitle')
        self.blurb = _label('')
        labels.addWidget(self.title)
        labels.addWidget(self.blurb)
        details.addLayout(labels, 1)
        self.action = _button('Get cover', 'Save one matching front cover for this title.', self._item_action, True)
        self.open_game = _button('Show in Games', 'Select your own game file in the Library.', self._jump)
        details.addWidget(self.action)
        details.addWidget(self.open_game)
        layout.addWidget(self.selection)
        self.selection.hide()
        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.prev = _button('‹', 'Previous page', lambda: self._change(-1))
        self.next = _button('›', 'Next page', lambda: self._change(1))
        for button in (self.prev, self.next):
            button.setFixedWidth(36)
            button.setEnabled(False)
        self.count = _label('Opening catalog…')
        self.on_demand = QPushButton('Auto covers · Off')
        self.on_demand.setCheckable(True)
        self.on_demand.setObjectName('CoreAction')
        self.on_demand.setCursor(Qt.CursorShape.PointingHandCursor)
        self.on_demand.setAccessibleName('Get covers as I browse')
        self.on_demand.setToolTip('Save one matching front cover per visible game on this tab. '
                                  'Skips saved pictures and uncertain matches. Uses up to 1 GB per '
                                  'session. Turns off when you leave this tab.')
        self.on_demand.setAccessibleDescription(self.on_demand.toolTip())
        self.pages_get = _button('Get page covers', 'Save one matching front per uncovered title on this page.',
                                 self._download_page)
        self.pages_get.setEnabled(False)
        self.update_list = _button('Update list', 'Check for a newer list of titles. No game files or images.',
                                   self._sync)
        self.cancel = _button('Cancel', 'Keep finished covers and stop after the current file.', self._cancel)
        self.cancel.hide()
        nav.addWidget(self.prev)
        nav.addWidget(self.next)
        nav.addWidget(self.count, 1)
        nav.addWidget(self.on_demand)
        nav.addWidget(self.pages_get)
        nav.addWidget(self.update_list)
        nav.addWidget(self.cancel)
        layout.addLayout(nav)
        self.note = _label('Browsing needs no emulator or game file. Playing requires your game and a compatible core.')
        layout.addWidget(self.note)

    def refresh_page(self):
        self.page = None
        self._request(0)

    def _changed(self, *_):
        self.page = None
        if self.isVisible():
            self._request(150)

    def _request(self, delay):
        if not self.closing:
            self.pending = True
            self.timer.start(delay)

    def _filter(self, *_):
        self._resume_scroll = None
        if self.view.currentData() == 'saved':
            self.on_demand.setChecked(False)
        if self.worker and self.intent == 'visible':
            self.worker.requestInterruption()
        if (self.search.text() or self.system.currentData()) and self.view.currentData() == 'highlights':
            self.view.blockSignals(True)
            self.view.setCurrentIndex(1)
            self.view.blockSignals(False)
        self.offset, self.selected = 0, None
        self._request(180 if self.sender() is self.search else 0)

    def _reset(self):
        self.search.clear()
        self.system.setCurrentIndex(0)
        self.view.setCurrentIndex(0)
        self._filter()

    def _change(self, delta):
        if self.worker or not self.page:
            return
        dest = self.offset + store.PAGE_SIZE * delta
        if 0 <= dest < self.page.count:
            self.offset, self.selected = dest, None
            self._request(0)

    def _say(self, text):
        self.note.setText(text)
        self.note.setToolTip(text)

    def _read(self):
        if self.worker or self.closing:
            return
        self.pending = False
        previous = self.page
        try:
            has_catalog = store.snapshot()
        except (OSError, ValueError) as exc:
            self._empty('Could not read the local catalog. ' + str(exc), setup=False)
            return
        if not has_catalog:
            self._empty('Browse titles from every system, even before you add your games.\n'
                        'Get the list once and browse it offline.', setup=True)
            return
        if previous and previous.note != has_catalog:
            previous = None
        inputs = (self.artwork.directory,
                  () if previous else tuple(LocalGame.from_game(g) for g in self.library.all_games),
                  self.search.text(), self.system.currentData(), self.view.currentData(), self.offset)

        def lookup(_, thread):
            result = browse.page(*inputs, check=lambda: _check(thread), previous=previous)
            images = {}
            for row in result.cards:
                _check(thread)
                if row.path:
                    images[row.item.ident] = picture(row.path, QSize(380, 430))
            return result, images
        self._start(lookup, 'lookup')

    def _empty(self, text, setup=False):
        self.grid.clear()
        self.on_demand.setVisible(not setup and self.view.currentData() != 'saved')
        self.pages_get.setVisible(not setup and self.view.currentData() != 'saved')
        self.body.setCurrentWidget(self.message)
        self.explain.setText(text)
        self.selection.hide()
        self.begin.setVisible(setup)
        self.pages_get.setEnabled(False)
        self.update_list.setVisible(not setup)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.count.setText('Offline game catalog' if setup else 'No matching titles')
        self._say('The list contains names and cover references only.' if setup else
                  'Search by title or choose Reset to start over.')

    def _display(self, result, images):
        self.page = result
        systems = tuple((v['key'], v['name'], v['games'], v['covers']) for v in result.systems)
        if self._system_ids != systems:
            self._system_ids = systems
            self.system.blockSignals(True)
            previous = self.system.currentData()
            self.system.clear()
            self.system.addItem(f'All systems ({len(systems):,})', '')
            for key, label, games, covers in systems:
                if key == RVVM and games:
                    label += ' · Linux guest'
                if key == MCSOFTSERVE and games:
                    label += ' · Standalone'
                self.system.addItem(f'{label}  ·  {games:,}', key)
                hint = f'{games:,} listings · {covers:,} matched fronts'
                if key in _SPECIAL_SYSTEMS:
                    hint += '\n' + _SPECIAL_SYSTEMS[key]
                self.system.setItemData(self.system.count()-1, hint, Qt.ItemDataRole.ToolTipRole)
            self.system.setCurrentIndex(max(0, self.system.findData(previous)))
            self.system.blockSignals(False)
        self.update_list.show()
        self.on_demand.setVisible(self.view.currentData() != 'saved')
        self.pages_get.setVisible(self.view.currentData() != 'saved')
        if not result.cards:
            if self.offset:
                self.offset = 0
                self._request(0)
                return
            index = self.system.currentIndex()
            if index > 0 and not systems[index-1][2]:
                self._empty(_SPECIAL_SYSTEMS.get(self.system.currentData(),
                            'No published title list is connected for this system yet.\n'
                            'You can still add your own games in the Games tab.'))
            elif self.view.currentData() == 'linked' and not result.linked:
                self._empty('No game files are available.\nCheck your folders in Games.')
            elif self.view.currentData() == 'saved':
                self._empty('No saved covers match these filters.\nChoose All titles to explore the catalog.')
            else:
                self._empty('No matches. Try another title, system or filter.')
            return
        self.body.setCurrentWidget(self.grid)
        self.grid.display(result.cards, images, self.selected)
        if self._resume_scroll is not None:
            self.grid.verticalScrollBar().setValue(self._resume_scroll)
            self._resume_scroll = None
        self.prev.setEnabled(result.offset > 0)
        self.next.setEnabled(result.offset + len(result.cards) < result.count)
        listed = result.summary["stats"]["listings"]
        local = len(result.private or {})
        if self.view.currentData() == 'highlights':
            self.count.setText(f'{result.count:,} picks · {listed + local:,} titles')
        else:
            self.count.setText(f'{result.offset+1:,}–{result.offset+len(result.cards):,} of {result.count:,}')
        private = f' · {local:,} from your Library only' if local else ''
        self.count.setToolTip(f'{listed:,} catalog listings{private} · updated {result.summary["built"]}')
        self._enable_actions()
        self._schedule_visible()

    def _selected(self, row, *_):
        if not row or not getattr(row, 'card', None):
            self.selection.hide()
            return
        self.selection.show()
        card = row.card
        self.selected = card.item.ident
        item = card.item
        self.title.setText(item.title)
        self.title.setToolTip(item.title)
        meta = '  ·  '.join(str(t) for t in (item.system_name, item.year, item.studio, item.source) if t)
        self.blurb.setText(meta)
        self.blurb.setToolTip(meta)
        self.action.setText('View cover' if row.real else 'Get cover' if card.downloadable else 'Title card')
        self.action.setToolTip(card.status if not card.downloadable else
                               'Save this game’s matching front cover. No regional alternatives.')
        self._enable_actions()
        if not self.worker:
            scope = _scope(card, self.system.currentData())
            self._say(scope + '   ' + (card.status if row.real else 'RetroVault title card · ' + card.status))

    def _enable_actions(self):
        row = self.grid.currentItem()
        ready = not self.worker and self.page is not None and not self.closing and not self.pending
        self.action.setEnabled(bool(row and ready and (row.real or row.card.downloadable)))
        self.open_game.setVisible(bool(row and len(row.card.owners) == 1))
        self.open_game.setEnabled(ready)
        self.pages_get.setEnabled(bool(ready and self.page and any(card.downloadable for card in self.page.cards)))

    def _activated(self, *_):
        if self.open_game.isVisible() and self.open_game.isEnabled():
            self._jump()
        elif self.grid.currentItem() and self.grid.currentItem().real:
            self._item_action()

    def _jump(self):
        row = self.grid.currentItem()
        if not row or len(row.card.owners) != 1 or self.worker:
            return
        owner, = row.card.owners
        for game in self.library.all_games:
            if key_for(game) == owner.key and owner == LocalGame.from_game(game).observed() and owner.present():
                self.pages.show_page('Library')
                self.library.inspect_game(game)
                return
        self._say('The game file changed. Refresh your Library.')
        self.refresh_page()

    def _item_action(self):
        row = self.grid.currentItem()
        if not row or self.worker:
            return
        if not row.real:
            if row.card.downloadable:
                self._download((row.card,))
            return
        from PyQt6.QtWidgets import QDialog
        dialog = QDialog(self)
        dialog.setWindowTitle(row.card.item.title)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        frame = QVBoxLayout(dialog)
        visual = QLabel()
        visual.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size = self.screen().availableGeometry().size() * .7
        image = picture(row.card.path, size)
        if image.isNull():
            self._say('This image is no longer available.')
            dialog.deleteLater()
            return
        visual.setPixmap(QPixmap.fromImage(image))
        frame.addWidget(visual)
        frame.addWidget(_button('Close', 'Return to the catalog.', dialog.accept))
        dialog.open()

    def _download_page(self):
        if not self.page or self.pending:
            return
        cards = tuple(card for card in self.page.cards if card.downloadable)
        if cards:
            self._download(cards)

    def _demand_changed(self, enabled):
        self.on_demand.setText('Auto covers · On' if enabled else 'Auto covers · Off')
        if enabled:
            self._schedule_visible()
        else:
            self.visible_timer.stop()
            if self.intent == 'visible' and self.worker:
                self.worker.requestInterruption()

    def hideEvent(self, event):
        self.on_demand.setChecked(False)
        super().hideEvent(event)

    def _schedule_visible(self, *_):
        if not self.closing and self.on_demand.isChecked() and self.isVisible():
            self.visible_timer.start()

    def _visible_covers(self):
        """No speculative network requests on open, while typing, or for unseen pages."""
        if (self.closing or self.pending or self.worker or not self.page or not self.on_demand.isChecked()
                or not self.isVisible() or not self.grid.isVisible() or self.window().isMinimized()
                or self.artwork.worker or self.artwork.discovery.busy):
            return
        visible = self.grid.viewport().rect()
        chosen = []
        for i in range(self.grid.count()):
            row = self.grid.item(i)
            card = row.card
            if (not card.downloadable or card.item.ident in self._tried
                    or not self.grid.visualItemRect(row).intersects(visible)):
                continue
            chosen.append(card)
            if len(chosen) >= 4:
                break
        if chosen:
            self._download(tuple(chosen), visible=True)

    def _download(self, cards, *, visible=False):
        if self.worker or not self.page or self.pending:
            return
        if self.artwork.worker or self.artwork.discovery.busy:
            self._say('Finish the current scan or artwork download first.')
            return
        self._cover_dir = self.artwork.directory
        note, directory = self.page.note, self._cover_dir
        local_games = tuple(LocalGame.from_game(game) for game in self.library.all_games)

        # Track attempted *games* even when the provider rejects an image.
        # The page must not try a different image on the next redraw.
        self._tried.update(card.item.ident for card in cards)
        received = self._received

        def job(fetch, thread):
            thread.received = received
            def transfer(url, limit, etag):
                if visible and thread.received + limit > RUN_LIMIT:
                    raise Stopped('Browsing reached 1 GB. Saved pictures are available offline.')
                data, tag = fetch(url, limit, etag)
                if visible and data:
                    thread.received += len(data)
                return data, tag

            return browse.acquire(directory, note, cards, transfer, local_games=local_games,
                                  check=lambda: _check(thread),
                                  progress=thread.progress.emit, updated=thread.saved.emit)
        self._start(job, 'visible' if visible else 'covers')

    def _sync(self):
        if self.worker:
            return
        answer = QMessageBox.question(self, 'Update the game list?',
            'Download title lists and cover references from LaunchBox, Libretro and MAME? '
            'The first setup needs about 320 MB of downloads and 2.5 GB of working space. '
            'Your games, artwork, settings and saves stay in place.\n\n'
            'No covers, game files or cores are downloaded by this step.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return

        def job(_, thread):
            return synchronize(lambda msg: thread.progress.emit(msg, 0, 0), lambda: _check(thread))
        self._start(job, 'setup')

    def _start(self, task, intent):
        self.intent = intent
        thread = self.worker = MediaThread(task, self)
        thread.finished.connect(self._finished)
        thread.progress.connect(self._progress)
        thread.saved.connect(self._saved)
        self.cancel.setVisible(intent != 'lookup')
        self.update_list.setVisible(intent == 'lookup')
        self.update_list.setEnabled(False)
        self.begin.setEnabled(False)
        self._enable_actions()
        self._say({'setup': 'Preparing the game directory…', 'lookup': 'Checking local titles…',
                   'covers': 'Checking for existing covers…', 'visible': 'Looking up visible covers…'}[intent])
        thread.start()

    def _progress(self, name, done, total):
        if self.sender() is self.worker:
            self._say(f'{done+1} of {total} · {name}' if total else name)

    def _saved(self, key, images, choice):
        if (self.sender() is self.worker and not self.closing and self.artwork.directory == self._cover_dir
                and not self.artwork.discovery.busy):
            for game in self.library.all_games:
                if key_for(game) == key:
                    self.artwork._apply(game, images, choice)
                    break

    def _finished(self):
        thread = self.worker
        if self.sender() is not thread:
            return
        self.worker = None
        thread.deleteLater()
        self.cancel.hide()
        self.update_list.setVisible(not self.begin.isVisible())
        self.update_list.setEnabled(True)
        self.begin.setEnabled(True)
        if self.closing:
            self.idle.emit()
            return
        if self.intent == 'visible':
            self._received = getattr(thread, 'received', self._received)
            if thread.problem and not thread.isInterruptionRequested():
                self.on_demand.setChecked(False)
        if self.intent in ('covers', 'visible') and self.page and not self.pending:
            self._resume_scroll = self.grid.verticalScrollBar().value()
        if thread.problem:
            if self.intent == 'lookup' and not self.pending:
                self._empty('Could not open the local game catalog.\n' + thread.problem)
            self._say(thread.problem)
        elif self.intent == 'lookup':
            if not self.pending:
                self._display(*thread.result)
        else:
            self._say(thread.result if self.intent in ('covers', 'visible') else 'Game directory updated.')
        if self.intent != 'lookup':
            self.page = None
            self.pending = True
            self.window().statusBar().showMessage(self.note.text(), 12000)
        if self.pending:
            self._request(0)
        else:
            self._enable_actions()

    def _cancel(self):
        self.on_demand.setChecked(False)
        if self.worker:
            self.worker.requestInterruption()
            self._say('Stopping safely…')

    def shutdown(self):
        self.closing = True
        self.timer.stop()
        self.visible_timer.stop()
        self._cancel()
        return self.worker is None


def _check(thread):
    if thread.isInterruptionRequested():
        raise Stopped('Stopped. Saved covers and the previous game list are safe.')
