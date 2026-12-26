"""Media editors shared by the Media workspace and Media Studio."""
from pathlib import Path

from PyQt6.QtCore import QRect, QSignalBlocker, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractButton, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyleOptionButton, QVBoxLayout,
    QWidget,
)

from services.media_paks import (
    BEZEL_SYSTEMS,
    CLASSIC, CONSOLES, DISPLAY_SYSTEMS, MOVIE_SYSTEMS, PICTURES, SNES, SOURCES, MediaPreferences,
    clip_names, display_editions, frame_data, frame_id, installed_bezel,
    game_display, movie_folder, movie_override, read_local_frame, start_fullscreen, theme_id, THEME_FRAMES,
)
from services.media_borders import console_picture
from services.presentation.system_bezels import ARCADE, SYSTEM_BEZELS
from ui.theme import apply_theme
from ui.themes import PALETTES, Palette
from ui.widgets.frame_download import FrameDownload
from ui.widgets.media_preview import Bezel, FramePreview, FullScreenPreview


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
        self.heading = QHBoxLayout()
        title = _label(heading, 'PakTitle')
        self.title = title
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.heading.addWidget(title, 1)
        self.body.addLayout(self.heading)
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
        super().__init__('Menu themes',
                         'Select a color scheme to try it. Choose Keep theme to use it next time you open RetroVault.')
        self.saved = 'midnight'
        self.preview = self.saved
        self.preferences = None
        self.group = QButtonGroup(self)
        self.tiles = {}
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.load_palettes()
        self.body.addLayout(self.grid)
        self.restore = _button('Undo preview', 'Bring back your saved colors.', self.undo)
        self.apply = _button('Keep theme', 'Save these colors for the next time RetroVault opens.', self.save, True)
        self.caption = _label('')
        _row(self.body, self.caption, self.restore, self.apply)
        self.caption.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.finish()
        self.sync()

    def load_palettes(self):
        from services.media_paks import THEMES
        from services.media_catalog import extra_themes
        extras = extra_themes()
        for key, values in extras.items():
            PALETTES[key] = Palette(*values)
        for i, key in enumerate((*THEMES, *extras)):
            if key not in self.tiles:
                tile = self.tiles[key] = ThemeTile(key)
                self.group.addButton(tile)
                tile.clicked.connect(lambda checked, key=key: self.select(key))
                self.grid.addWidget(tile, i//2, i%2)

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


class MediaCheck(QCheckBox):
    """Keep an actual check mark in addition to the theme's color change."""

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.isChecked():
            option = QStyleOptionButton()
            self.initStyleOption(option)
            box = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
            with QPainter(self) as p:
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.translate(box.center())
                p.setPen(QPen(QColor('#071724'), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(-4, 0, -1, 3)
                p.drawLine(-1, 3, 5, -3)


class Bezels(_Tab):
    back_requested = pyqtSignal()

    def __init__(self):
        super().__init__('System Bezels',
                         'Choose a border for the screen. Preview it here or try it full screen before saving.')
        self.preferences = None
        self.set_frame = None
        self.set_fullscreen = None
        self.edition = None
        self.edition_bar = QWidget()
        self.edition_bar.hide()
        row = QHBoxLayout(self.edition_bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.editions = QComboBox()
        self.editions.setAccessibleName("Choose a game edition for this display")
        self.editions.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.editions.currentIndexChanged.connect(self._select_edition)
        self.use_defaults = _button('Use console defaults', 'Remove only the frame and full-screen overrides '
                                    'for this game file. Your saves and the console settings stay in place.',
                                    self.reset_edition)
        self.back = _button('Back to game', 'Leave the preview and return to Game info.',
                            lambda: self.back_requested.emit())
        row.addWidget(self.editions, 1)
        row.addWidget(self.use_defaults)
        row.addWidget(self.back)
        self.body.addWidget(self.edition_bar)
        self.console = QComboBox()
        self.console.setAccessibleName('System for the bezel')
        self.console.setMaxVisibleItems(12)
        self.console.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.console.setMinimumContentsLength(14)
        for key, name in BEZEL_SYSTEMS.items():
            self.console.addItem(name, key)
        self.mode = QComboBox()
        self.mode.setAccessibleName('Bezel style')
        self._modes(self.console.currentData())
        self.mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode.setMinimumContentsLength(15)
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
        self.fullscreen = MediaCheck('Start in full screen')
        self.fullscreen.setObjectName('MediaCheck')
        self.fullscreen.setToolTip('Save this choice for this console now. Your frame is saved separately.')
        self.fullscreen.setAccessibleDescription(self.fullscreen.toolTip())
        self.fullscreen.setEnabled(False)
        self.fullscreen.clicked.connect(self.save_fullscreen)
        self.expand = _button('Preview full screen', 'Try this layout on your display without starting a game '
                              'or saving anything. Press Escape to return.', self.show_preview)
        keys = _label('F11  Full screen    ·    F10  Toggle frame')
        keys.setToolTip('During play, F11 switches between full screen and a window. '
                        'F10 hides or shows your chosen frame for this session.')
        keys.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        keys.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.keys = keys
        self.vertical = MediaCheck('Preview a vertical game')
        self.vertical.setObjectName('MediaCheck')
        self.vertical.setToolTip('Try the tall Arcade layout here. Games choose their own orientation when you play.')
        self.vertical.hide()
        _row(self.body, self.fullscreen, self.expand, self.vertical, keys)
        self.preview = FramePreview()
        self.vertical.toggled.connect(self.preview.set_portrait)
        self.preview.setMinimumHeight(142)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.body.addWidget(self.preview, 1)
        self.detail = _label('')
        self.detail.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _row(self.body, self.detail, self.source)
        self.scope_note = _label('')
        self.body.addWidget(self.scope_note)
        self.body.addWidget(self.status)
        self.console.currentIndexChanged.connect(self.load)
        self.mode.currentIndexChanged.connect(self.render)
        self.local = None
        self.pending = None
        self.downloaded = None
        self.saved = ''
        self.render()

    def _modes(self, key):
        self.console.setToolTip(self.console.currentText())
        self.installed = ''
        self.install_error = ''
        if self.edition:
            try:
                self.installed = installed_bezel(key, self.edition)
            except (ValueError, OSError) as exc:
                self.install_error = str(exc)
        with QSignalBlocker(self.mode):
            self.mode.clear()
            if key in SYSTEM_BEZELS:
                self.mode.addItem('RetroVault Classic', 'classic')
                self.mode.addItem('Off', '')
                return
            self.mode.addItem('No frame', '')
            if self.installed:
                self.mode.addItem('Game bezel · Downloaded', 'game')
            if key in CLASSIC:
                self.mode.addItem('RetroVault Classic', 'classic')
            self.mode.addItem('My picture', 'local')
            pictures = PICTURES.get(key, {})
            for code, label in (('day', 'Day'), ('night', 'Night')):
                if code in pictures:
                    self.mode.addItem('Duimon · ' + label, code)
            for code, theme in THEME_FRAMES.items():
                self.mode.addItem('Skyline · ' + PALETTES[theme].name, code)
            for code, label in (('alt_day', 'Alt day'), ('alt_night', 'Alt night'),
                                ('jp_day', 'Japan day'), ('jp_night', 'Japan night')):
                if code in pictures:
                    self.mode.addItem('Duimon · ' + label, code)

    def show_game(self, game):
        """Freeze the selected Library files. Never guess an edition from the title."""
        files = display_editions(game)
        if not files:
            return False
        with QSignalBlocker(self.console), QSignalBlocker(self.editions):
            self.console.setCurrentIndex(self.console.findData(game.rvdb_platform_id))
            self.editions.clear()
            for key, path in files.items():
                name = Path(path).name or str(game.name)
                self.editions.addItem('This game  ·  ' + name, key)
                self.editions.setItemData(self.editions.count() - 1, path or name,
                                          Qt.ItemDataRole.ToolTipRole)
            selected = self.editions.findData(getattr(game, 'local_file_id', ''))
            if selected >= 0:
                self.editions.setCurrentIndex(selected)
        self.edition_bar.show()
        self.console.setEnabled(False)
        self._select_edition()
        self.verticalScrollBar().setValue(0)
        return True

    def _select_edition(self):
        self.edition = self.editions.currentData()
        self.editions.setToolTip(self.editions.currentData(Qt.ItemDataRole.ToolTipRole) or '')
        self.load()

    def reset_edition(self):
        if not self.edition:
            return
        try:
            self.preferences.use_console_defaults(self.console.currentData(), self.edition)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not restore the defaults. {exc}', True)
            return
        self.load()
        self.tell('This game now follows the console settings.')

    def _scope(self, customized=False):
        self.title.setText('Game Bezels' if self.edition else 'System Bezels')
        self.use_defaults.setEnabled(customized)
        if self.console.currentData() in SYSTEM_BEZELS:
            self.scope_note.setText('Filters and overlays you chose for a game or system take priority.')
            self.apply.setToolTip('Change the default border for this system. Your filters and overlays stay saved.')
            self.apply.setAccessibleDescription(self.apply.toolTip())
            return
        if self.edition:
            text = ('Only this archive, including the versions inside it. '
                    if self.editions.currentText().lower().endswith('.7z') else 'Only this game file. ')
            text += 'Custom display settings saved.' if customized else 'Currently using the console defaults.'
        else:
            text = 'For Managed Libretro on this console. Change a single game in Game info.'
        self.scope_note.setText(text)
        scope = 'this game file' if self.edition else 'this console'
        for button, tip in (
            (self.fullscreen, f'Save full screen or windowed play for {scope} now. Frames are saved separately.'),
            (self.apply, f'Save the selected frame choice for {scope} for the next Managed Libretro launch.'),
        ):
            button.setToolTip(tip)
            button.setAccessibleDescription(tip)

    def load(self):
        self.tell('')
        self.local = None
        self.downloaded = None
        self.saved = ''
        key = self.console.currentData()
        self._modes(key)
        builtin = key in SYSTEM_BEZELS
        self.fullscreen.setVisible(not builtin)
        self.keys.setVisible(not builtin)
        self.vertical.setVisible(key == ARCADE)
        self.vertical.setChecked(False)
        error = self.install_error
        self._scope()
        self.fullscreen.setChecked(False)
        self.fullscreen.setEnabled(False)
        if self.preferences:
            try:
                config = self.preferences.config()
                self.saved = frame_id(config, key)
                fullscreen = start_fullscreen(config, key)
                if self.edition:
                    display = game_display(config, key, self.edition)
                    self._scope(display.customized)
                    if display.frame is not None:
                        self.saved = display.frame
                    if display.fullscreen is not None:
                        fullscreen = display.fullscreen
                self.fullscreen.setChecked(fullscreen)
                self.fullscreen.setEnabled(not builtin and callable(self.set_fullscreen))
            except (OSError, ValueError) as exc:
                error = f'Could not read your frame choice. {exc}'
        style = next((name for name, picture in PICTURES.get(key, {}).items() if picture.digest == self.saved),
                     self.saved if self.saved in ('', 'classic', *THEME_FRAMES) else 'local')
        if self.installed and self.saved == self.installed:
            style = 'game'
        with QSignalBlocker(self.mode):
            self.mode.setCurrentIndex(max(0, self.mode.findData(style)))
        self.render()
        if error:
            self.tell(error, True)

    def show_preview(self):
        if self.preview.frame is not None or not self.mode.currentData():
            preview = FullScreenPreview(self, self.console.currentText(), self.preview.frame,
                                        portrait=self.preview.portrait)
            preview.showFullScreen()

    def save_fullscreen(self, enabled):
        key = self.console.currentData()
        try:
            self.preferences.choose_fullscreen(key, enabled, edition=self.edition)
        except (OSError, ValueError) as exc:
            self.fullscreen.setChecked(not enabled)
            self.tell(f'Could not save this display choice. {exc}', True)
            return
        if self.edition:
            self._scope(True)
        else:
            self.set_fullscreen(key, enabled)
        mode = 'in full screen' if enabled else 'in a window'
        game = 'This game' if self.edition else f'Your next {DISPLAY_SYSTEMS[key]} game'
        self.tell(f'{game} will start {mode} in Managed Libretro.')

    def download_picture(self):
        if self.pending:
            self.render()
            self.tell('Download canceled. Your current frame is unchanged.')
            return
        key, style = self.console.currentData(), self.mode.currentData()
        if style not in PICTURES.get(key, {}) or self.preview.frame is not None:
            return
        # Recheck on click. Another Studio window may have just added the picture.
        self.render()
        if self.preview.frame is not None or self.download.isHidden():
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
        if self.edition and not getattr(self, 'embedded', False) and not event.spontaneous():
            # Entering the ordinary Bezels tab later edits the console again.
            self.edition_bar.hide()
            self.console.setEnabled(True)
            with QSignalBlocker(self.editions):
                self.editions.clear()
            self.edition = None
            self.load()
        elif self.pending:
            self.render()
        super().hideEvent(event)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Choose a frame picture', '',
                                               'Frame pictures and overlays (*.png *.PNG *.cfg *.CFG)')
        if not path:
            return
        self.preview_file(path)

    def preview_file(self, path):
        if self.console.currentData() in SYSTEM_BEZELS:
            self.tell('Choose the built-in bezel here. For a custom border, choose Overlays in Media Studio.')
            return False
        try:
            data = read_local_frame(path)
            ready = Bezel(data)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not use this frame. {exc}', True)
            return False
        self.local = data, ready, Path(path).name
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData('local'))
        self.mode.blockSignals(False)
        self.render()
        return True

    def render(self):
        self.transfer.cancel()
        self.pending = None
        key, mode = self.console.currentData(), self.mode.currentData()
        self.mode.setToolTip(self.mode.currentText())
        picture = PICTURES.get(key, {}).get(mode)
        builtin = key in SYSTEM_BEZELS
        self.choose.setVisible(not builtin and not picture and mode != 'game')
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
                if builtin:
                    label = SYSTEM_BEZELS[key].design + '  ·  Built in  ·  ' + (
                        'Preview only' if changed else 'System default')
            elif mode == 'game':
                if not self.installed or installed_bezel(key, self.edition) != self.installed:
                    raise ValueError('The downloaded bezel changed. Reopen this game.')
                frame = Bezel.saved(key, self.installed)
                changed = self.saved != self.installed
                label = ('The Bezel Project  ·  Saved on this computer. '
                         + ('Choose Use this frame to apply it to this game.' if changed else 'In use for this game.'))
            elif mode in THEME_FRAMES:
                frame = Bezel.saved(key, mode)
                label = 'An original RetroVault landscape. Nothing to download. Game colors stay the same.'
            elif picture:
                label = 'Frame by Duimon  ·  CC BY-NC-ND 4.0. '
                if mode.startswith(('jp_', 'alt_')):
                    variant = 'Super Famicom' if key == SNES else 'Famicom' if mode.startswith('jp_') else 'NES'
                    label += variant + (' alternate. ' if mode.startswith('alt_') else '. ')
                changed = False
                try:
                    needs_copy = self.downloaded is not None
                    if needs_copy:
                        data = self.downloaded[1]
                    else:
                        data = console_picture(key, mode, self.preferences.config() if self.preferences else None)
                except FileNotFoundError:
                    label += (f'Download one {DISPLAY_SYSTEMS[key]} picture from GitHub to preview it. '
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
                    if not needs_copy:
                        label += 'Saved on this computer. '
                    if changed:
                        label += 'Choose Use this frame to keep it.' if needs_copy else 'Choose Use this frame to apply it.'
            elif mode == 'local':
                if self.local:
                    data, frame, name = self.local
                    label = f'{name}  ·  Saves a {len(data)/1048576:.1f} MB copy. Your original stays in place.'
                elif self.saved and self.saved != 'classic' and self.saved not in THEME_FRAMES:
                    frame = Bezel.saved(key, self.saved)
                    label = 'Your saved picture.'
                    changed = False
                else:
                    label = 'Choose a PNG picture with a clear center or a setup file (.cfg) for one picture.'
                    changed = False
            elif builtin:
                label = 'Use your saved display settings without the built-in border.'
            else:
                label = 'Play at the usual size without a surrounding picture.'
        except (OSError, ValueError) as exc:
            self.tell(f'The saved frame is unavailable. {exc}', True)
            label, changed = 'Play without a frame or choose another picture.', False
        if builtin:
            self.apply.setText('Use system bezel' if mode else 'Turn off bezel')
        else:
            self.apply.setText('Remove frame' if not mode else 'Use this frame')
        self.apply.setEnabled(changed and self.preferences is not None)
        self.expand.setEnabled(frame is not None or not mode)
        self.detail.setText(label)
        self.preview.frame = frame
        self.preview.update()

    def save(self):
        key, choice = self.console.currentData(), self.mode.currentData()
        if choice == 'game':
            try:
                if (not self.edition or not self.installed or self.preview.frame is None
                        or installed_bezel(key, self.edition) != self.installed):
                    raise ValueError('The downloaded bezel changed. Reopen this game.')
                choice, _ = frame_data(key, self.installed)
            except (OSError, ValueError) as exc:
                self.tell(str(exc), True)
                return
        if choice in PICTURES.get(key, {}):
            if not self.downloaded or self.downloaded[0] != (key, choice) or self.preview.frame is None:
                return
            choice = self.downloaded[1]
        if choice == 'local':
            if self.local is None:
                return
            choice = self.local[0]
        try:
            self.saved = self.preferences.choose_frame(key, choice, edition=self.edition)
        except (OSError, ValueError) as exc:
            self.tell(f'Could not save this frame. {exc}', True)
            return
        if key in SYSTEM_BEZELS:
            self.render()
            self.tell(f'Saved for your next {BEZEL_SYSTEMS[key]} game.')
            return
        if self.edition:
            self._scope(True)
        elif self.set_frame:
            self.set_frame(key, self.preview.frame)
        self.local = self.downloaded = None
        self.render()
        self.tell('Saved for this game in Managed Libretro.' if self.edition else
                  f'Saved for the next {DISPLAY_SYSTEMS[key]} game in Managed Libretro.')


class Overlays(_Tab):
    open_page = pyqtSignal(str)

    def __init__(self, *, has_retroarch=True):
        super().__init__('Featured creators',
                         'Explore the original collections. Links marked ↗ open in your browser. Check each creator’s terms before using their work.')
        providers = (
            ('orionsangel', 'Orionsangel', 'Game-themed frames',
             'Console art and arcade scenes. A picture with a clear center works as a bezel.'),
            ('duimon_frames', 'Duimon', 'Standalone frames',
             'Console and TV frames. The NES, SNES and Sega Genesis originals are also available in Bezels.'),
            ('duimon', 'Duimon', 'Mega Bezel themes',
             'Add reflections and TV effects to RetroArch. These need the separate Mega Bezel filter and its folders.'),
            ('emumovies', 'EmuMovies', 'Bezels and overlays',
             'Borders for many systems. You may need an account to download a collection.'),
        )
        self.links = {}
        grid = QGridLayout()
        grid.setSpacing(12)
        if not has_retroarch:
            providers = [row for row in providers if row[0] != 'duimon']
        for index, (key, creator, kind, detail) in enumerate(providers):
            card = QFrame()
            card.setObjectName('PakPanel')
            block = QVBoxLayout(card)
            block.setContentsMargins(18, 16, 18, 16)
            block.setSpacing(9)
            label = _label(creator, 'PakKicker')
            label.setWordWrap(False)
            label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            block.addWidget(label)
            block.addWidget(_label(kind, 'SectionTitle'))
            block.addWidget(_label(detail))
            block.addStretch()
            tip = f'{detail} Opens {creator} in your browser. No automatic download.'
            link = {'duimon_frames': 'View frames', 'duimon': 'View themes'}.get(key, 'Visit ' + creator)
            self.links[key] = _button(link + ' ↗', tip, lambda checked, key=key: self.browse(key))
            block.addWidget(self.links[key], 0, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(card, index // 2, index % 2)
        for col in range(2):
            grid.setColumnStretch(col, 1)
        self.body.addLayout(grid)
        if has_retroarch:
            _row(self.body, _button('My overlays', 'Browse installed frames and organize local RetroArch files.',
                                    lambda: self.open_page.emit('Overlays')),
                 _button('My filters', 'Browse your installed RetroArch screen effects.',
                         lambda: self.open_page.emit('Shaders')), None)
        self.finish()


class Movies(_Tab):
    folder_changed = pyqtSignal()
    back_requested = pyqtSignal()

    def __init__(self):
        super().__init__('Video previews',
                         'Add a short clip to Game info. Videos only play when you choose Watch preview.')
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
        self.console.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.console.setMinimumContentsLength(15)
        for key, name in MOVIE_SYSTEMS.items():
            self.console.addItem(name, key)
        self.link = _button('View collection ↗', '', lambda: self.browse(self.console.currentData()))
        system = _label('System', 'SectionTitle')
        system.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        system.setWordWrap(False)
        _row(box, system, self.console, None, self.link)
        self.collection_note = _label('Pick individual clips with EmuMovies above, or open the full collection in your browser. '
                                      'A full set can take several gigabytes.')
        box.addWidget(self.collection_note)
        box = _panel(self.body)
        box.addWidget(_label('Use videos on this computer', 'SectionTitle'))
        box.addWidget(_label('Keep each system’s clips in its own folder. Use one MP4 per game, up to 128 MB. '
                             'Match the game title or filename, like Moon Run.nes → Moon Run.mp4.'))
        self.path = _label('', 'PakPath')
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.path)
        self.choose = _button('Link video folder…', 'Point to the unpacked MP4 files. No copying or moving.',
                              self.pick, True)
        self.remove = _button('Unlink', 'Forget the folder for this console. Keep every movie file.',
                              lambda: self.save(''))
        _row(box, self.choose, self.remove, None)
        self.body.addWidget(_label('Have a clip with a different name? Open Media Studio, choose a game, '
                                  'then select Videos to link that file.'))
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
        self.link.setVisible(key in CONSOLES)
        self.collection_note.setVisible(key in CONSOLES)
        tip = f'Browse short {MOVIE_SYSTEMS[key]} gameplay movies on EmuMovies. Opens your browser. You choose the download.'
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
        self.path.setText(folder or 'No movie folder linked for ' + MOVIE_SYSTEMS[key])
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
    page.bezels.set_fullscreen = getattr(runtime, 'set_desktop_fullscreen', None)

    def display_for(console, edition, frame, fullscreen):
        current = preferences.config()
        choice = game_display(current, console, edition)
        # Resolve local pictures on demand, before the worker startup clock.
        # Avoid decoding a full-resolution image for every system at startup.
        if choice.frame is not None or frame is None:
            selected = frame_id(current, console) if choice.frame is None else choice.frame
            try:
                frame = Bezel.saved(console, selected) if selected else None
            except (OSError, ValueError):
                frame = None
        return frame, fullscreen if choice.fullscreen is None else choice.fullscreen

    provider = getattr(runtime, 'set_desktop_display_provider', None)
    if callable(provider):
        provider(display_for)
    if callable(page.bezels.set_fullscreen):
        for console in DISPLAY_SYSTEMS:
            page.bezels.set_fullscreen(console, start_fullscreen(config, console))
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
