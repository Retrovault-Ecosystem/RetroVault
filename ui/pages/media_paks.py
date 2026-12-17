"""Media Paks lives inside the original RetroVault Visuals route."""
from pathlib import Path

from PyQt6.QtCore import QRect, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QComboBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
    QWidget,
)

from services.media_paks import (
    CLASSIC, CONSOLES, PICTURES, SOURCES, MediaPreferences, clip_names, frame_data, frame_id,
    movie_folder, movie_override, read_local_frame, theme_id,
)
from ui.theme import apply_theme
from ui.themes import PALETTES
from ui.widgets.frame_download import FrameDownload
from ui.widgets.media_preview import Bezel, FramePreview


def _label(text, role="PakBody"):
    label = QLabel()
    label.setObjectName(role)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _button(text, tip, slot, primary=False):
    button = QPushButton(text)
    button.setToolTip(tip)
    button.setAccessibleDescription(tip)
    button.setObjectName('PakAction' if primary else 'PakButton')
    button.clicked.connect(slot)
    return button


def _row(parent, *widgets):
    row = QHBoxLayout()
    row.setSpacing(10)
    for widget in widgets:
        if widget is None:
            row.addStretch(1)
        else:
            row.addWidget(widget)
    parent.addLayout(row)


def _panel(layout):
    card = QFrame()
    card.setObjectName('PakPanel')
    body = QVBoxLayout(card)
    body.setContentsMargins(18, 15, 18, 15)
    body.setSpacing(10)
    layout.addWidget(card)
    return body


class ThemeTile(QAbstractButton):
    """Local swatch showing the actual navigation, cover and action colors."""

    def __init__(self, key):
        super().__init__()
        self.key = key
        palette = PALETTES[key]
        self.setCheckable(True)
        self.setText(palette.name)
        self.setAccessibleName(palette.name)
        self.setToolTip(palette.hint + '. Preview the app colors. No download or change to game colors.')
        self.setAccessibleDescription(self.toolTip())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumHeight(137)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(340, 158)

    def paintEvent(self, event):
        color = PALETTES[self.key]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            edge = QColor(color.accent) if self.isChecked() or self.underMouse() else QColor('#41556b')
            p.setPen(QColor('#ffffff') if self.hasFocus() else edge)
            p.setBrush(QColor(color.panel))
            p.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 12, 12)
            p.setPen(Qt.PenStyle.NoPen)
            area = self.rect().adjusted(16, 15, -16, -56)
            p.setBrush(QColor(color.ground))
            p.drawRoundedRect(area, 6, 6)
            # Three shelves and a column of navigation in miniature.
            rail = min(80, area.width() // 4)
            p.setBrush(QColor(color.panel))
            p.drawRoundedRect(area.x()+7, area.y()+6, rail, area.height()-12, 4, 4)
            for i, w in enumerate((.58, .72, .46, .64)):
                p.setBrush(QColor(color.accent if i == 0 else '#748196'))
                p.drawRoundedRect(area.x()+14, area.y()+14+i*(area.height()-21)//4,
                                  round(rail*w), 4, 2, 2)
            x = area.x() + rail + 18
            pitch = max(16, (area.right()-x-6)//6)
            p.setBrush(QColor('#e4eef9'))
            p.drawRoundedRect(x, area.y()+10, max(pitch, 52), 5, 2, 2)
            for i in range(6):
                accent = QColor(color.accent)
                accent.setAlpha((95, 169, 63, 235, 118, 65)[i])
                p.setBrush(accent)
                p.drawRoundedRect(x + i*pitch, area.y()+22, pitch-5, area.height()-32, 3, 3)
            font = self.font()
            font.setBold(True)
            font.setPixelSize(16)
            p.setFont(font)
            p.setPen(QColor('#f5f8ff'))
            p.drawText(17, self.height()-33, color.name)
            font.setBold(False)
            font.setPixelSize(13)
            p.setFont(font)
            p.setPen(QColor('#c1c9d7'))
            p.drawText(17, self.height()-14, color.hint)
            if self.isChecked():
                p.setPen(QColor(color.accent))
                p.drawText(QRect(15, self.height()-50, self.width()-31, 22),
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, 'Selected')


class _Tab(QScrollArea):
    def __init__(self, heading, hint):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content = QWidget()
        self.setWidget(content)
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(0, 13, 9, 9)
        self.body.setSpacing(12)
        self.body.addWidget(_label(heading, 'PakTitle'))
        self.body.addWidget(_label(hint))
        self.status = _label('', 'PakNotice')
        self.status.hide()

    def finish(self):
        self.body.addWidget(self.status)
        self.body.addStretch(1)

    def tell(self, text, error=False):
        self.status.setText(text)
        self.status.setProperty('warning', error)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setVisible(bool(text))
        if text:
            self.ensureWidgetVisible(self.status)

    def browse(self, key):
        # Fixed pages only. The browser handles creator sign-in and pack selection.
        if key not in SOURCES or not QDesktopServices.openUrl(QUrl(SOURCES[key])):
            self.tell('Could not open your browser. Visit ' + SOURCES.get(key, 'the creator site') + ' directly.', True)


class Themes(_Tab):
    def __init__(self):
        super().__init__('Make the vault yours',
                         'Themes change menus, buttons and the Library. Select one to try it. All four are included.')
        self.saved = 'midnight'
        self.preview = self.saved
        self.preferences = None
        self.group = QButtonGroup(self)
        self.tiles = {}
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, key in enumerate(PALETTES):
            tile = self.tiles[key] = ThemeTile(key)
            self.group.addButton(tile)
            tile.clicked.connect(lambda checked, key=key: self.select(key))
            grid.addWidget(tile, i//2, i%2)
        self.body.addLayout(grid)
        self.restore = _button('Undo preview', 'Bring back your saved colors.', self.undo)
        self.apply = _button('Keep theme', 'Save these colors for the next time RetroVault opens.', self.save, True)
        self.caption = _label('')
        _row(self.body, self.caption, None, self.restore, self.apply)
        self.caption.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.finish()
        self.sync()

    def sync(self):
        changed = self.preview != self.saved
        self.tiles[self.preview].setChecked(True)
        self.restore.setEnabled(changed)
        self.apply.setEnabled(changed and self.preferences is not None)
        self.caption.setText(('Previewing ' if changed else 'Current theme  ·  ') + PALETTES[self.preview].name)

    def select(self, key):
        self.tell('')
        self.preview = key
        self.sync()
        apply_theme(QApplication.instance(), key)

    def undo(self):
        if self.preview != self.saved:
            self.select(self.saved)

    def hideEvent(self, event):
        self.undo()
        super().hideEvent(event)

    def save(self):
        try:
            self.preferences.choose_theme(self.preview)
        except (OSError, ValueError) as exc:
            self.undo()
            self.tell(f'Could not save your theme. {exc}', True)
            return
        self.saved = self.preview
        self.sync()
        self.tell('Your theme is saved.')


class Bezels(_Tab):
    def __init__(self):
        super().__init__('Frame the game',
                         'A bezel is a picture around the game. Choose an included frame, your own picture or a Duimon design.')
        self.preferences = None
        self.set_frame = None
        self.console = QComboBox()
        self.console.setAccessibleName('Console for the desktop frame')
        for key in CLASSIC:
            self.console.addItem(CONSOLES[key], key)
        self.mode = QComboBox()
        self.mode.setAccessibleName('Bezel style')
        self.mode.addItem('No frame', '')
        self.mode.addItem('RetroVault Classic', 'classic')
        self.mode.addItem('My picture', 'local')
        self.mode.addItem('Duimon · Day', 'day')
        self.mode.addItem('Duimon · Night', 'night')
        self.choose = _button('Choose file…', 'Preview a local PNG or the single image in an overlay setup file. '
                              'RetroVault never runs the setup file.', self.pick)
        self.transfer = FrameDownload(self)
        self.transfer.ready.connect(self.received)
        self.transfer.failed.connect(self.failed)
        self.download = _button('Download', '', self.download_picture)
        self.source = _button('About the art ↗', 'Open Duimon’s original pictures and usage terms on GitHub.',
                              lambda: self.browse('duimon_frames'))
        self.apply = _button('Use this frame', 'Save this frame for the next Managed Libretro game on this console.',
                             self.save, True)
        _row(self.body, self.console, self.mode, self.choose, self.download, None, self.apply)
        self.preview = FramePreview()
        self.preview.setMinimumHeight(240)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.body.addWidget(self.preview, 1)
        self.detail = _label('')
        self.detail.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _row(self.body, self.detail, self.source)
        self.body.addWidget(_label('Applies to Managed Libretro on the next launch. RetroArch uses its own settings. '
                                    'Find the original Genesis and other system frames under RetroVault Originals.'))
        self.body.addWidget(self.status)
        self.console.currentIndexChanged.connect(self.load)
        self.mode.currentIndexChanged.connect(self.render)
        self.local = None
        self.pending = None
        self.downloaded = None
        self.saved = ''
        self.render()

    def load(self):
        self.tell('')
        self.local = None
        self.downloaded = None
        self.saved = ''
        key = self.console.currentData()
        error = ''
        if self.preferences:
            try:
                self.saved = frame_id(self.preferences.config(), key)
            except (OSError, ValueError) as exc:
                error = f'Could not read your frame choice. {exc}'
        style = next((name for name, picture in PICTURES[key].items() if picture.digest == self.saved),
                     'local' if self.saved not in ('', 'classic') else self.saved)
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData(style))
        self.mode.blockSignals(False)
        self.render()
        if error:
            self.tell(error, True)

    def download_picture(self):
        if self.pending:
            self.render()
            self.tell('Download canceled. Your current frame is unchanged.')
            return
        key, style = self.console.currentData(), self.mode.currentData()
        if style not in PICTURES[key] or self.preview.frame is not None:
            return
        self.pending = key, style
        self.download.setText('Cancel download')
        self.download.setToolTip('Stop the download. No picture will be saved.')
        self.download.setAccessibleDescription(self.download.toolTip())
        self.tell('Getting one picture from Duimon on GitHub…')
        self.transfer.start(key, style)

    def received(self, data):
        if self.pending != (self.console.currentData(), self.mode.currentData()):
            return
        self.downloaded = self.pending, data
        self.render()

    def failed(self, message):
        if self.pending:
            self.render()
            self.tell(message, True)

    def hideEvent(self, event):
        if self.pending:
            self.render()
        super().hideEvent(event)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose a frame picture', '',
                                               'Frame pictures and overlays (*.png *.PNG *.cfg *.CFG)')
        if not path:
            return
        try:
            data = read_local_frame(path)
            ready = Bezel(data)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not use this frame. {exc}', True)
            return
        self.local = data, ready, Path(path).name
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(2)
        self.mode.blockSignals(False)
        self.render()

    def render(self):
        self.transfer.cancel()
        self.pending = None
        key, mode = self.console.currentData(), self.mode.currentData()
        picture = PICTURES[key].get(mode)
        self.choose.setVisible(not picture)
        self.source.setVisible(bool(picture))
        self.download.hide()
        if self.downloaded and self.downloaded[0] != (key, mode):
            self.downloaded = None
        frame, label, changed = None, '', self.saved != mode
        self.tell('')
        try:
            if mode == 'classic':
                frame = Bezel.saved(key, mode)
                label = 'Included with RetroVault. Nothing to download.'
            elif picture:
                label = 'Frame by Duimon  ·  CC BY-NC-ND 4.0. '
                changed = False
                try:
                    needs_copy = self.downloaded is not None
                    if needs_copy:
                        data = self.downloaded[1]
                    else:
                        data, _ = frame_data(key, picture.digest)
                except FileNotFoundError:
                    label += (f'Download one {CONSOLES[key]} picture from GitHub to preview it. '
                              'No games, filters or software.')
                    tip = f'{label} The picture is {picture.size:,} bytes. Choose Use this frame to keep it.'
                    self.download.setToolTip(tip)
                    self.download.setAccessibleDescription(tip)
                    self.download.setText('Download · ' + picture.size_text)
                    self.download.show()
                else:
                    picture.check(data)
                    frame = Bezel(data)
                    self.downloaded = (key, mode), data
                    changed = self.saved != picture.digest or needs_copy
                    label += ('Choose Use this frame to keep it for this console.' if changed
                              else 'Saved on this computer.')
            elif mode == 'local':
                if self.local:
                    data, frame, name = self.local
                    label = f'{name}  ·  Saves a {len(data)/1048576:.1f} MB copy. Your original stays in place.'
                elif self.saved and self.saved != 'classic':
                    frame = Bezel.saved(key, self.saved)
                    label = 'Your saved picture.'
                    changed = False
                else:
                    label = 'Choose a PNG picture with a clear center or a setup file (.cfg) for one picture.'
                    changed = False
            else:
                label = 'Play at the usual size without a surrounding picture.'
        except (OSError, ValueError) as exc:
            self.tell(f'The saved frame is unavailable. {exc}', True)
            label, changed = 'Play without a frame or choose another picture.', False
        self.apply.setText('Remove frame' if not mode else 'Use this frame')
        self.apply.setEnabled(changed and self.preferences is not None)
        self.detail.setText(label)
        self.preview.frame = frame
        self.preview.update()

    def save(self):
        key, choice = self.console.currentData(), self.mode.currentData()
        if choice in PICTURES[key]:
            if not self.downloaded or self.downloaded[0] != (key, choice) or self.preview.frame is None:
                return
            choice = self.downloaded[1]
        if choice == 'local':
            if self.local is None:
                return
            choice = self.local[0]
        try:
            self.saved = self.preferences.choose_frame(key, choice)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not save this frame. {exc}', True)
            return
        if self.set_frame:
            self.set_frame(key, self.preview.frame)
        self.local = self.downloaded = None
        self.render()
        self.tell(f'Saved for the next {CONSOLES[key]} game in Managed Libretro.')


class Overlays(_Tab):
    open_page = pyqtSignal(str)

    def __init__(self):
        super().__init__('Creator collection',
                         'Overlays add artwork around the game. Each link opens a creator page in your browser. '
                         'You decide what to download there. Check the creator’s terms before using a pack.')
        providers = (
            ('orionsangel', 'Orionsangel', 'Console & game art',
             'Pictures that make the sides of your screen look like a console or match a game. '
             'Use a picture with a clear center in Bezels. RetroArch setups may include extra files.'),
            ('duimon_frames', 'Duimon', 'Standalone frames',
             'Pictures of consoles and TV sets, including Sega Genesis. No special effects needed. '
             'Get one NES or SNES picture directly in Bezels.'),
            ('duimon', 'Duimon', 'Mega Bezel themes',
             'Console artwork with reflections and TV effects for RetroArch. Requires the separate Mega Bezel '
             'screen filter and its folders. Your RetroVault menus stay the same.'),
            ('emumovies', 'EmuMovies', 'Bezels & overlays',
             'Collections of decorative borders for different systems. You may need an account. '
             'Unpack the pictures before choosing a frame.'),
        )
        self.links = {}
        for key, creator, kind, detail in providers:
            block = _panel(self.body)
            title = _label(creator + '   ·   ' + kind, 'SectionTitle')
            title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            tip = f'{detail} Opens {creator} in your browser. No automatic download.'
            link = {'duimon_frames': 'View frames', 'duimon': 'View themes'}.get(key, 'Visit ' + creator)
            self.links[key] = _button(link + ' ↗', tip, lambda checked, key=key: self.browse(key))
            _row(block, title, self.links[key])
            block.addWidget(_label(detail))
        _row(self.body, _button('My screen overlays', 'Browse installed frames and organize local RetroArch files.',
                                lambda: self.open_page.emit('Overlays')),
             _button('My shader filters', 'Browse your installed RetroArch screen effects.',
                     lambda: self.open_page.emit('Shaders')), None)
        self.finish()


class Movies(_Tab):
    folder_changed = pyqtSignal()
    back_requested = pyqtSignal()

    def __init__(self):
        super().__init__('Watch before you play',
                         'Movies are short clips of gameplay for your Library. You choose when to play them. '
                         'They contain no games and do not install an emulator.')
        self.preferences = None
        self.game = None
        game_box = _panel(self.body)
        self.single = game_box.parentWidget()
        self.single.hide()
        self.game_heading = _label('', 'SectionTitle')
        self.game_path = _label('')
        self.game_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        game_box.addWidget(self.game_heading)
        game_box.addWidget(self.game_path)
        self.file = _button('Link one MP4…', 'Use one local video for this game, even if the name is different. '
                            'Your file stays in place. No download.', self.pick_file, True)
        self.forget = _button('Unlink this clip', 'Keep the file. Look in the console folder again.',
                              lambda: self.save_file(''))
        self.back = _button('Back to game', 'Go back to the game you selected.', lambda: self.back_requested.emit())
        _row(game_box, self.file, self.forget, None, self.back)
        box = _panel(self.body)
        self.console = QComboBox()
        self.console.setAccessibleName('Console for movie previews')
        for key, name in CONSOLES.items():
            self.console.addItem(name, key)
        self.link = _button('View on EmuMovies ↗', '', lambda: self.browse(self.console.currentData()))
        _row(box, self.console, None, self.link)
        box.addWidget(_label('1    Pick a movie collection', 'SectionTitle'))
        box.addWidget(_label('The link opens EmuMovies. Sign in there to choose your download. '
                             'A whole set can take several gigabytes. Check the file size first.'))
        box.addWidget(_label('2    Link your folder', 'SectionTitle'))
        box.addWidget(_label('Unpack your clips into a separate folder for each console. '
                             'Match the game filename or Library title, for example, Moon Run.nes → Moon Run.mp4. '
                             'Use one MP4 per game, up to 128 MB each.'))
        self.path = _label('', 'PakPath')
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.path)
        self.choose = _button('Link movie folder…', 'Point to the unpacked MP4 files. No copying or moving.',
                              self.pick, True)
        self.remove = _button('Unlink', 'Forget the folder for this console. Keep every movie file.',
                              lambda: self.save(''))
        _row(box, self.choose, self.remove, None)
        box.addWidget(_label('3    Open Game info in the Library', 'SectionTitle'))
        box.addWidget(_label('Choose Watch preview on a matching game. For a clip with a different name, '
                             'use Movie options in Game info to link it directly.'))
        self.finish()
        self.console.currentIndexChanged.connect(self.change_console)
        self.refresh()

    def change_console(self):
        self.game = None
        self.tell('')
        self.refresh()

    def show_game(self, game):
        self.console.setCurrentIndex(self.console.findData(game.rvdb_platform_id))
        self.game = game
        self.tell('')
        self.refresh()
        self.verticalScrollBar().setValue(0)

    def hideEvent(self, event):
        self.game = None
        self.single.hide()
        super().hideEvent(event)

    def refresh(self):
        key = self.console.currentData()
        folder = ''
        tip = f'Browse short {CONSOLES[key]} gameplay movies on EmuMovies. Opens your browser. You choose the download.'
        self.link.setToolTip(tip)
        self.link.setAccessibleDescription(tip)
        self.single.setVisible(self.game is not None)
        if self.preferences:
            try:
                config = self.preferences.config()
                folder = movie_folder(config, key)
                if self.game is not None:
                    chosen = movie_override(config, self.game)
                    self.game_heading.setText('Just for ' + self.game.name)
                    names = ' or '.join(n + '.mp4' for n in clip_names(self.game))
                    self.game_path.setText(('Using ' + chosen) if chosen else
                                           'Link any local clip up to 128 MB, or use the folder below. '
                                           + (f'In the folder, look for {names}.' if names else ''))
                    self.forget.setVisible(bool(chosen))
            except (OSError, ValueError) as exc:
                self.single.hide()
                self.tell(f'Could not read your movie folder. {exc}', True)
        self.path.setText(folder or 'No movie folder linked for ' + CONSOLES[key])
        self.path.setToolTip(folder or 'No folder selected')
        self.choose.setEnabled(self.preferences is not None)
        self.remove.setEnabled(bool(folder))

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose a gameplay clip', '', 'MP4 videos (*.mp4 *.MP4)')
        if path:
            self.save_file(path)

    def save_file(self, path):
        if self.game is None:
            return
        try:
            self.preferences.choose_movie(self.game, path)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not link the movie. {exc}', True)
            return
        self.tell('')
        self.refresh()
        self.folder_changed.emit()
        self.game_path.setText(('Clip linked. ' if path else 'Clip unlinked. The video file is safe. ')
                               + self.game_path.text())

    def pick(self):
        directory = QFileDialog.getExistingDirectory(self, 'Choose the folder with the unpacked clips')
        if directory:
            self.save(directory)

    def save(self, directory):
        try:
            self.preferences.choose_folder(self.console.currentData(), directory)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not save this choice. {exc}', True)
            return
        self.refresh()
        self.tell('Movie folder linked. Your files stay in place.' if directory else 'Folder unlinked. Your movies are still there.')
        self.folder_changed.emit()


def bind_media(page, settings, runtime, navigate):
    preferences = MediaPreferences(settings)
    config = preferences.config()
    page._show_first_frame = True
    page.themes.preferences = preferences
    page.themes.saved = page.themes.preview = theme_id(config)
    page.themes.sync()
    page.creators.open_page.connect(navigate)
    page.movies.preferences = preferences
    page.movies.refresh()
    page.bezels.preferences = preferences
    page.bezels.set_frame = getattr(runtime, 'set_desktop_frame', None)
    if page.bezels.set_frame:
        for console in CLASSIC:
            choice = frame_id(config, console)
            if choice:
                try:
                    frame = Bezel.saved(console, choice)
                except (OSError, ValueError):
                    # Decorations are optional. Never deny a launch or mutate a
                    # saved choice because its source failed validation.
                    frame = None
                page.bezels.set_frame(console, frame)
    page.bezels.load()
    return preferences
