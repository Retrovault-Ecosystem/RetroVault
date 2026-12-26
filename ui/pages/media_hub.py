"""The Media workspace. Catalog cards select existing editors and download flows."""
from dataclasses import dataclass

from PyQt6.QtCore import Qt, QRect, QRectF, QSize, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QAbstractButton, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from services.media_paks import CONSOLES, MOVIE_SYSTEMS, PICTURES, frame_data
from services.presentation.system_bezels import NEO_GEO, SYSTEM_BEZELS
from ui.pages.artwork import _combo
from ui.pages.media_paks import _button, _label, _row


@dataclass(frozen=True)
class Offer:
    key: str
    name: str
    source: str
    explanation: str
    color: str
    symbol: str


# Every tile is either a local collection, a reviewed transfer surface, or a
# creator page. None of the cards initiates a request merely by being shown.
EXTRAS = (
    Offer('art', 'Game artwork', 'Community scans  ·  Libretro',
          'Fill in missing covers, logos, cartridges and screenshots.', '#41c2d6', 'cards'),
    Offer('boxes', '3D box art', 'EmuMovies',
          'Pictures of game boxes seen at an angle. Choose what to keep.', '#b895fa', 'box'),
    Offer('clips', 'Gameplay videos', 'EmuMovies',
          'Short clips to watch before choosing your next game.', '#ffa364', 'play'),
    Offer('themes', 'Menu colors', 'Catppuccin',
          'Three extra color schemes for RetroVault. Preview before saving.', '#8bd7b2', 'palette'),
    Offer('frames', 'Game bezels', 'The Bezel Project',
          'Find a border for a Nintendo or Sega game in your Library.', '#ff8e97', 'screen'),
    Offer('overlays', 'Console overlays', 'EmuMovies',
          'Bring a static PNG border into the Overlays tab.', '#77abff', 'layers'),
    Offer('intro', 'Theme videos', 'EmuMovies',
          'An animated introduction for a game in your Library.', '#d48dff', 'film'),
    Offer('sounds', 'Menu sounds', 'ViRiX Dreamcore',
          'Four short sounds for switching pages. Game audio stays the same.', '#62d4d7', 'sound'),
    Offer('duimon', 'Console frames', 'Duimon',
          'Nintendo and Sega console frames for Managed Libretro.', '#9caffc', 'screen'),
    Offer('orion', 'Game-themed frames', 'Orionsangel',
          'Browse borders and arcade scenes on the creator’s site.', '#f6bf7b', 'layers'),
    Offer('effect', 'Mega Bezel themes', 'Duimon',
          'RetroArch screen effects that need the Mega Bezel filter.', '#89d8bc', 'film'),
    Offer('collection', 'Cover collections', 'EmuMovies',
          'Import front covers, backs, spines and more from a pack.', '#ff9dca', 'cards'),
)

_SYSTEMS = {
    'Nintendo Entertainment System': 'Nintendo NES',
    'Super Nintendo Entertainment System': 'Nintendo SNES',
}
_COLORS = {'Nintendo NES': '#fb7774', 'Nintendo SNES': '#b09df4',
           'Sega Genesis': '#54b9ff', 'Sega Master System': '#52d8c9'}


def system_title(asset):
    title = asset.display_name.split(' — ', 1)[0]
    return _SYSTEMS.get(title, title)


def _drawing(p, symbol, accent, thumb):
    """A locally drawn pack label. Only included packs use actual frame images."""
    ink, shade = QColor('#eff9ff'), QColor('#101c30')
    p.setPen(Qt.PenStyle.NoPen)

    def box(x, y, w, h, color, r=3):
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def play():
        shape = QPainterPath()
        shape.moveTo(-6, -11)
        shape.lineTo(12, 0)
        shape.lineTo(-6, 11)
        shape.closeSubpath()
        p.fillPath(shape, ink)

    if symbol in ('console', 'cabinet'):
        # A few large pixels, so the center reads as a sample game, even at small sizes.
        box(-70, -39, 140, 78, shade, 4)
        if symbol == 'cabinet':
            # These presets draw the game over a solid black screen. Use the
            # same paint order here and keep the sample inside both openings.
            p.drawImage(QRect(-70, -39, 140, 78), thumb)
            p.save()
            p.setClipRect(QRect(-34, -32, 68, 51), Qt.ClipOperation.IntersectClip)
            p.translate(0, -6)
            p.scale(.8, .8)
        p.fillRect(-50, -36, 100, 72, accent.darker(315))
        p.fillRect(-41, 18, 82, 12, accent.darker(176))
        for x, y, w in ((-32, 5, 17), (-15, 11, 18), (8, 2, 22), (27, 12, 11)):
            p.fillRect(x, y, w, 21-y, accent.darker(138))
            p.fillRect(x, y, w, 3, accent)
        p.fillRect(-23, -16, 17, 4, ink)
        p.fillRect(-19, -20, 9, 4, ink)
        p.setBrush(accent.lighter(128))
        p.drawEllipse(12, -21, 13, 13)
        if symbol == 'cabinet':
            p.restore()
        elif thumb and not thumb.isNull():
            p.drawImage(QRect(-70, -39, 140, 78), thumb)
    elif symbol == 'box':
        p.shear(0, -.14)
        box(-18, -30, 50, 62, ink)
        box(-15, -27, 44, 56, shade)
        box(-13, -24, 40, 37, accent)
        p.setBrush(ink)
        p.drawEllipse(-5, -18, 11, 11)
        for i in range(8):
            p.fillRect(-13 + i*5, 8 - i*3, 5, 5 + i*3, accent.darker(182))
        box(-8, 18, 28, 3, ink)
        p.translate(-18, 0)
        p.shear(0, .37)
        box(-15, -30, 15, 62, accent.darker(162))
        box(-11, -24, 6, 7, ink, 1)
        box(-9, -12, 2, 33, accent, 1)
    elif symbol == 'cards':
        for x, y, rotation in ((-32, 3, -14), (32, 3, 14), (0, -1, 0)):
            p.save()
            p.translate(x, y)
            p.rotate(rotation)
            box(-23, -30, 46, 60, ink if not rotation else accent.darker(135))
            box(-20, -27, 40, 54, shade)
            box(-17, -22, 34, 32, accent if not rotation else accent.darker(155), 2)
            p.setBrush(ink)
            p.drawEllipse(-11, -16, 10, 10)
            for i in range(6):
                p.fillRect(-17+i*5, 4-i*3, 5, 6+i*3, accent.darker(195))
            box(-15, 15, 27, 3, ink, 1)
            box(-15, 20, 19, 2, accent, 1)
            p.restore()
    elif symbol in ('screen', 'layers'):
        if symbol == 'layers':
            box(-43, -34, 110, 60, accent.darker(150), 5)
            p.translate(-7, 6)
        box(-55, -30, 110, 60, ink, 5)
        box(-52, -27, 104, 54, accent.darker(122), 4)
        box(-36, -26, 72, 52, shade)
        for y in range(-16, 17, 5):
            p.fillRect(-27, y, 54, 2, accent.darker(175))
        for x in (-46, 42):
            box(x, -4, 4, 4, ink)
            box(x, 4, 4, 4, shade)
    elif symbol in ('play', 'film'):
        box(-53, -29, 106, 58, accent, 5)
        box(-49, -25, 98, 50, shade, 3)
        if symbol == 'film':
            for y in (-20, 15):
                for x in range(-43, 44, 13):
                    box(x, y, 7, 5, accent, 1)
        else:
            box(-43, 17, 85, 3, accent.darker(164), 1)
            box(-43, 17, 33, 3, ink, 1)
        play()
    elif symbol == 'palette':
        for i, color in enumerate(('#92cafa', '#92ebd8', '#ffaaaf', '#fab679', '#d2bcff')):
            p.save()
            p.translate(-37 + i * 18, 0)
            p.rotate(14)
            box(-12, -29, 24, 58, QColor(color), 5)
            box(-12, 13, 24, 16, shade, 3)
            box(-3, 18, 6, 6, ink)
            p.restore()
    else:
        for i, h in enumerate((10, 20, 37, 14, 27, 56, 31, 15, 43, 62, 32, 24, 42, 18, 10)):
            box(-60 + i * 8, -h/2, 5, h, ink if 5 <= i < 10 else accent)


class MediaArt(QWidget):
    """A small in-app illustration shared by introductory panels and pack cards."""

    def __init__(self, symbol, color):
        super().__init__()
        self.symbol, self.color = symbol, QColor(color)
        self.setFixedSize(150, 80)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(self.rect().center())
            _drawing(painter, self.symbol, self.color, None)


def file_info(details, kind, fields):
    """Keep technical information available below the actions."""
    frame = QFrame()
    group = QVBoxLayout(frame)
    group.setContentsMargins(0, 4, 0, 0)
    for name, field in fields:
        caption = QLabel(name)
        caption.setObjectName(kind + 'FieldLabel')
        group.addWidget(caption)
        group.addWidget(field)
    toggle = QPushButton('File details')
    toggle.setCheckable(True)
    toggle.toggled.connect(frame.setVisible)
    frame.hide()
    details.addWidget(toggle)
    details.addWidget(frame)
    return toggle


class SelectionPanel(QStackedWidget):
    """Show how to get started instead of empty file properties."""

    def __init__(self, details, kind):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.intro = QFrame()
        self.intro.setObjectName('PakPanel')
        self.addWidget(self.intro)
        self.addWidget(details)
        self.kind = kind
        overlay = kind == 'overlay'
        column = QVBoxLayout(self.intro)
        column.setContentsMargins(18, 10, 18, 10)
        column.setSpacing(9)
        column.addStretch()
        self.icon = MediaArt('layers' if overlay else 'screen', '#77abff' if overlay else '#89d8bc')
        column.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title = _label('', 'SectionTitle')
        self.note = _label('')
        for text in (self.title, self.note):
            text.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(text)
        self.browse = QPushButton()
        self.browse.setObjectName('PakAction')
        self.browse.setVisible(False)
        column.addWidget(self.browse, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.icon.setVisible(self.height() >= 218)

    def explain(self, has_files):
        overlay = self.kind == 'overlay'
        if has_files:
            self.title.setText('Choose an overlay' if overlay else 'Choose a filter')
            self.note.setText('Select a name on the left to see where you can use it.')
        else:
            self.title.setText('No installed ' + self.kind + 's yet')
            self.note.setText('Start with an included border or choose a folder of your own.'
                              if overlay else 'Start with an included filter or put your own presets in the folder above.')
        self.setCurrentIndex(0)
        self.browse.setEnabled(not has_files)
        self.browse.setVisible(bool(self.browse.text()) and not has_files)

    def show_details(self):
        self.setCurrentIndex(1)
        self.currentWidget().verticalScrollBar().setValue(0)


class PackCard(QAbstractButton):
    def __init__(self, offer, thumb=None):
        super().__init__()
        self.offer, self.thumb = offer, thumb
        self.setText(offer.name)
        self.setToolTip(offer.explanation + '\n' + offer.source)
        self.setAccessibleName(offer.name)
        self.setAccessibleDescription(offer.source + '. ' + offer.explanation)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(176)
        self.setMinimumWidth(185)

    def sizeHint(self):
        return QSize(235, self.height())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            accent = QColor(self.offer.color)
            w, h = self.width(), self.height()
            hot = self.underMouse() or self.hasFocus()
            path = QPainterPath()
            path.addRoundedRect(QRectF(1, 1, w-2, h-2), 12, 12)
            p.setClipPath(path)
            p.fillPath(path, QColor('#182d40' if hot else '#101c2a'))
            banner = QLinearGradient(0, 0, w, 77)
            banner.setColorAt(0, accent.darker(284))
            banner.setColorAt(1, accent.darker(475))
            p.fillRect(0, 0, w, 80, banner)
            p.save()
            p.setClipRect(QRect(0, 0, w, 80), Qt.ClipOperation.IntersectClip)
            p.setPen(QPen(QColor(240, 247, 255, 19), 1.2))
            for i in range(-3, 6):
                p.drawLine(0, 40 + i * 11, w, 10 + i * 13)
            p.translate(w / 2, 40)
            _drawing(p, self.offer.symbol, accent, self.thumb)
            p.restore()
            p.setClipping(False)
            p.setPen(QPen(accent.lighter(115) if hot else QColor('#253b50'), 2 if hot else 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            font = self.font()
            for y, size, weight, color, content in (
                (99, 12, True, accent.lighter(120), self.offer.source),
                (121, 16, True, QColor('#f3f9ff'), self.offer.name),
            ):
                font.setPixelSize(size)
                font.setBold(weight)
                p.setFont(font)
                p.setPen(color)
                p.drawText(13, y, QFontMetrics(font).elidedText(content, Qt.TextElideMode.ElideRight, w-40))
            p.setPen(QPen(accent, 1.8))
            p.drawLine(w-24, 108, w-18, 114)
            p.drawLine(w-24, 120, w-18, 114)
            font.setPixelSize(13)
            font.setBold(False)
            p.setFont(font)
            p.setPen(QColor('#b6c9df'))
            p.drawText(QRect(13, 127, w-26, h-130), Qt.TextFlag.TextWordWrap, self.offer.explanation)


class PackShelf(QWidget):
    """Display all included packs and optional sources without network requests."""
    selected = pyqtSignal(str)

    def __init__(self, *, has_retroarch=True):
        super().__init__()
        self.cards = {}
        self.columns = 0
        self.groups = {}
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 10, 0, 0)
        body.setSpacing(8)
        self.search = QLineEdit()
        self.search.setAccessibleName('Search media packs')
        self.search.setPlaceholderText('Find a pack or system…')
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(305)
        self.filter = _combo('Show media packs')
        for title, key in (('All packs', ''), ('Included', 'local'), ('Optional', 'extra')):
            self.filter.addItem(title, key)
        self.filter.setMinimumContentsLength(9)
        title = _label('Media Packs', 'PakTitle')
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _row(body, title, self.search, self.filter)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidget(QWidget())
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items = QVBoxLayout(self.scroll.widget())
        self.items.setContentsMargins(0, 3, 7, 6)
        self.items.setSpacing(10)
        for key, caption in (('local', 'Included with RetroVault'), ('extra', 'Optional downloads')):
            header = QWidget()
            line = QHBoxLayout(header)
            line.setContentsMargins(0, 3, 0, 0)
            label = _label(caption, 'SectionTitle')
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            line.addWidget(label, 1)
            note = _label('Preview offline' if key == 'local' else 'Review before downloading', 'LibrarySubtitle')
            note.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
            line.addWidget(note, 1)
            self.items.addWidget(header)
            grid = QGridLayout()
            grid.setSpacing(12)
            self.items.addLayout(grid)
            self.groups[key] = header, grid
        self.empty = _label('No matching packs. Try another word or show all packs.', 'PakNotice')
        self.items.addWidget(self.empty)
        self.items.addStretch()
        body.addWidget(self.scroll, 1)
        if not has_retroarch:
            # Link to the actual managed preview. No installer, shader packs
            # or per-player installation folders are needed for these images.
            for key, title in CONSOLES.items():
                try:
                    data, _ = frame_data(key, 'classic')
                except (ValueError, OSError):
                    continue
                name = 'Nintendo ' + title if title in ('NES', 'SNES') else title
                self._add(Offer('local/' + key, name, 'Frame included', 'Preview the Classic bezel for ' + title + '.',
                                _COLORS.get(name, '#8fbfe9'), 'console'), QImage.fromData(data).scaled(120, 68))
        self.system_cards = set()
        for key, bezel in SYSTEM_BEZELS.items():
            try:
                data, _ = frame_data(key, 'classic')
            except (ValueError, OSError):
                continue
            card = 'local/' + key
            self.system_cards.add(card)
            color = '#ecbb69' if key == NEO_GEO else '#55d1e9'
            self._add(Offer(card, bezel.label, 'System bezel', f'Preview the {bezel.design} border in System Bezels.',
                            color, 'cabinet'), QImage.fromData(data).scaled(
                                140, 79, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        for offer in EXTRAS:
            if not has_retroarch and offer.key in ('overlays', 'effect'):
                continue
            self._add(offer)
        self.filter.currentIndexChanged.connect(self.arrange)
        self.search.textChanged.connect(self.arrange)
        self.arrange()

    def _add(self, offer, thumb=None):
        card = self.cards[offer.key] = PackCard(offer, thumb)
        card.setParent(self.scroll.widget())
        card.clicked.connect(lambda _, key=offer.key: self.selected.emit(key))

    def refresh(self, statuses, thumbnail):
        grouped = {}
        for status in statuses:
            grouped.setdefault(system_title(status.asset), []).append(status)
        active = self.system_cards.copy()
        for name, group in grouped.items():
            key = 'local/' + name
            active.add(key)
            available = sum(s.status is not None for s in group)
            status = f'{len(group)} included' if available == len(group) else f'{available} of {len(group)} available'
            details = 'Classic frame and a TV filter for RetroArch.' if len(group) > 1 else 'Preview the included artwork.'
            if available < len(group):
                if (available and all('Mega_Bezel' in s.reason for s in group if s.status is None)
                        and any(s.status is not None and s.asset.asset_type.value == 'overlay' for s in group)):
                    status = 'Frame included'
                    details = 'The optional TV filter needs Mega Bezel.'
                else:
                    details = 'Check which items need extra files.'
            offer = Offer(key, name, status, details, _COLORS.get(name, '#8fbfe9'), 'console')
            thumb = next((v for s in group if (v := thumbnail(s)) is not None), None)
            if key in self.cards:
                tile = self.cards[key]
                tile.offer, tile.thumb = offer, thumb
                tile.setToolTip(details + '\n' + status)
                tile.setAccessibleDescription(tile.toolTip())
                tile.update()
            else:
                self._add(offer, thumb)
        for key in tuple(self.cards):
            if key.startswith('local/') and key not in active:
                self.cards[key].hide()
                self.cards[key].deleteLater()
                del self.cards[key]
        self.arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self, *_):
        text = self.search.text().strip().casefold()
        key = self.filter.currentData()
        columns = min(4, max(1, (self.width()-16) // 249))
        total = 0
        previous = self.filter
        for group, (header, grid) in self.groups.items():
            while grid.count():
                grid.takeAt(0)
            for i in range(4):
                grid.setColumnStretch(i, int(i < columns))
            found = 0
            for card in self.cards.values():
                offer = card.offer
                if offer.key.startswith('local/') != (group == 'local'):
                    continue
                shown = (not key or key == group) and text in (
                    offer.name + ' ' + offer.source + ' ' + offer.explanation).casefold()
                card.setVisible(shown)
                if shown:
                    grid.addWidget(card, found // columns, found % columns)
                    self.setTabOrder(previous, card)
                    previous = card
                    found += 1
            header.setVisible(found > 0)
            total += found
        self.columns = columns
        self.empty.setVisible(total == 0)


class EditorTab(QWidget):
    """Use the same artwork, card and sound editors as Media Studio."""

    def __init__(self, section):
        super().__init__()
        self.section = section
        self.hub = self.picker = self.panel = None
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 10, 0, 0)
        self.box.setSpacing(10)
        if section == 'art':
            self.provider = _button('EmuMovies…', 'Choose pictures to add from an EmuMovies pack.',
                                    self.get_art)
            heading = _label('Game artwork', 'PakTitle')
            heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            _row(self.box, heading, self.provider)
            self.hint = _label('Choose a game to see its pictures, or choose a system to change its card style.')
            self.box.addWidget(self.hint)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.section == 'art':
            self.hint.setVisible(self.height() >= 530)

    def bind(self, hub):
        self.hub = hub
        if self.section == 'art':
            hub.jobs.library.catalog_changed.connect(self.reset)
        else:
            hub.downloads.idle.connect(self.reset)
        if self.isVisible():
            self.reset()

    def _clear_panel(self):
        if self.panel is not None:
            if hasattr(self.panel, 'dispose'):
                self.panel.dispose()
            self.panel.hide()
            self.box.removeWidget(self.panel)
            self.panel.deleteLater()
            self.panel = None

    def _library_choice(self):
        library = self.hub.jobs.library
        game = library.details.current_game
        if (not library.play_bar.filtered and getattr(game, 'rvdb_platform_id', '') in MOVIE_SYSTEMS
                and any(row is game for row in library.all_games)):
            return game
        return None

    def reset(self):
        self._clear_panel()
        if self.picker is not None:
            self.picker.hide()
            self.box.removeWidget(self.picker)
            self.picker.deleteLater()
            self.picker = None
        if not self.hub or not self.isVisible():
            return
        if self.section == 'art':
            from ui.library.widgets.studio_targets import TargetPicker
            library = self.hub.jobs.library
            self._origin = self._library_choice()
            try:
                self.picker = TargetPicker(library.all_games, self._origin)
            except ValueError:
                # A stale or ambiguous Library selection must never imply a target.
                self.picker = TargetPicker(library.all_games)
            self.picker.show_file_choice(False)
            self.picker.changed.connect(self.render)
            self.box.addWidget(self.picker)
        self.render()

    def render(self):
        from ui.library.widgets.artwork_viewer import StudioGallery
        from ui.library.widgets.studio_editors import Hint, Pictures, Sounds
        self._clear_panel()
        try:
            if self.section == 'sound':
                self.panel = Sounds(self)
                get = _button('Browse sound pack…', 'Review the four optional menu sounds and download size.',
                              lambda: self.hub.downloads.show_section('Sounds'))
                self.panel.heading.addWidget(get)
            else:
                self.binding = self.picker.binding()
                if self.picker.game is not None:
                    self.panel = StudioGallery(self)
                elif self.picker.key == 'game':
                    self.panel = Hint('Pick a game', 'Search by title or filename, then choose a game from the list.')
                else:
                    self.panel = Pictures(self)
        except (OSError, ValueError) as exc:
            self.panel = Hint('Media unavailable', str(exc))
        self.box.addWidget(self.panel, 1)

    def check_active(self, panel):
        from ui.library.widgets.studio_targets import current_card
        if self.panel is not panel or self.binding != self.picker.binding():
            raise ValueError('This selection changed. Pick the game again.')
        game = self.picker.game
        if game is not None and current_card(self.hub.jobs.library.all_games, game) is not game:
            raise ValueError('The Library changed. Pick the game again.')

    def get_art(self):
        if self.picker:
            self.hub.downloads.open_emumovies('Artwork', self.picker.game, platform=self.picker.platform)

    def showEvent(self, event):
        super().showEvent(event)
        # Keep edits targeted at the chosen game across tabs. Follow a new
        # Library selection when the user comes back from browsing games.
        if self.hub and (self.panel is None or
                         (self.section == 'art' and self._origin is not self._library_choice())):
            self.reset()

    def hideEvent(self, event):
        if not event.spontaneous() and self.section == 'sound':
            self._clear_panel()
        super().hideEvent(event)


def bind_workspace(hub):
    """One set of download, preview and installation owners across all views."""
    media = hub.media
    downloads = hub.downloads
    media.artwork.bind(hub)
    media.sounds.bind(hub)

    def selected_game():
        lib = hub.jobs.library
        return None if lib.play_bar.filtered else lib.details.current_game

    def emumovies(group, *, system='', game=None, role=None):
        downloads.open_emumovies(group, game, platform=system, role=role)

    def open_pack(key):
        if key in media.shelf.system_cards:
            media.tabs.setCurrentWidget(media.bezels)
            console, mode = media.bezels.console, media.bezels.mode
            console.setCurrentIndex(console.findData(key[6:]))
            mode.setCurrentIndex(mode.findData('classic'))
            mode.setFocus()
        elif key.startswith('local/'):
            media.show_included(system=key[6:])
        elif key in ('boxes', 'clips', 'intro', 'collection', 'overlays'):
            group = {'clips': 'Videos', 'intro': 'Themes', 'overlays': 'Overlays'}.get(key, 'Artwork')
            platform = getattr(selected_game(), 'rvdb_platform_id', '')
            emumovies(group, system=platform, role='render' if key == 'boxes' else None)
        elif key in ('orion', 'effect'):
            media.tabs.setCurrentWidget(media.creators)
            target = media.creators.links['orionsangel' if key == 'orion' else 'duimon']
            media.creators.ensureWidgetVisible(target)
            target.setFocus()
        elif key == 'duimon':
            media.tabs.setCurrentWidget(media.bezels)
            console, mode = media.bezels.console, media.bezels.mode
            if console.currentData() not in PICTURES:
                platform = getattr(selected_game(), 'rvdb_platform_id', '')
                console.setCurrentIndex(console.findData(platform if platform in PICTURES else next(iter(PICTURES))))
            mode.setCurrentIndex(mode.findData('day'))
            mode.setFocus()
        else:
            group = {'themes': 'Themes', 'sounds': 'Sounds', 'frames': 'Bezels', 'art': 'Artwork'}[key]
            downloads.show_section(group)

    media.shelf.selected.connect(open_pack)

    def edit_current():
        panel = media.tabs.currentWidget()
        if panel is media.artwork and panel.picker:
            hub.open(panel.picker.game, platform=panel.picker.platform, section='art')
        elif panel is media.movies:
            hub.open(panel.game, platform=panel.console.currentData(), section='movie')
        elif panel is media.bezels and not panel.edition:
            hub.open(platform=panel.console.currentData(), section='frame')
        else:
            section = {media.themes: 'theme', media.sounds: 'sound', media.bezels: 'frame'}.get(panel, '')
            hub.open(selected_game(), section=section)

    media.studio_button.clicked.connect(edit_current)

    def get_media():
        if hub.owner.pages.currentWidget() is not media:
            downloads.show_section('Overlays')
            return
        panel = media.tabs.currentWidget()
        if panel is media.artwork and panel.picker:
            downloads.show_section('Artwork', active=panel.picker.game, platform=panel.picker.platform)
        elif panel is media.movies:
            downloads.show_section('Videos', active=media.movies.game, platform=media.movies.console.currentData())
        elif panel is media.bezels:
            downloads.show_section('Bezels', platform=media.bezels.console.currentData())
        else:
            group = {media.themes: 'Themes', media.creators: 'Overlays', media.sounds: 'Sounds'}
            downloads.show_section(group.get(panel, 'Artwork'))

    media.downloads_button.clicked.connect(get_media)
    media.themes.heading.addWidget(_button('More themes…', 'Review optional menu colors.',
                                           lambda: downloads.show_section('Themes')))
    find_bezel = _button('Find a bezel…', 'Browse borders for your game.',
                         lambda: downloads.show_section('Bezels', platform=media.bezels.console.currentData()))
    media.bezels.heading.addWidget(find_bezel)
    media.bezels.console.currentIndexChanged.connect(
        lambda: find_bezel.setVisible(media.bezels.console.currentData() not in SYSTEM_BEZELS))
    media.movies.heading.addWidget(_button('EmuMovies…', 'Choose gameplay or theme videos.',
                                           lambda: emumovies('Videos', system=media.movies.console.currentData(),
                                                              game=media.movies.game), True))
    media.creators.heading.addWidget(_button('EmuMovies…', 'Sign in privately or import your own files.',
                                             lambda: emumovies('Overlays' if media.has_retroarch else 'Bezels')))
    pages = hub.owner.pages.pages
    if not media.has_retroarch:
        return

    def choose_folder():
        settings = pages['Settings']
        hub.owner.pages.show_page('Settings')
        settings.jump_to_section(settings.section_picker.findText('RetroArch Assets'))
        settings.overlay_directory_edit.setFocus()

    for route, kind in (('Overlays', 'overlay'), ('Shaders', 'shader')):
        page = pages[route]

        def included(_, selection=kind):
            media.show_included(kind=selection)
            hub.owner.pages.show_page('RetroVault Visuals')

        page.included.clicked.connect(included)
        page.included.show()
        browse = page.selection.browse
        if kind == 'overlay':
            browse.setText('Overlay folder settings…')
            browse.clicked.connect(choose_folder)
        else:
            browse.setText('Explore included filters')
            browse.clicked.connect(included)
        browse.setVisible(browse.isEnabled())
    pages['Overlays'].get_overlay.clicked.connect(lambda: emumovies('Overlays'))
    pages['Overlays'].get_overlay.show()
