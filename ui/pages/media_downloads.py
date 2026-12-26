"""A hand-picked set of optional media. Nothing is fetched on page entry."""
from pathlib import Path

from PyQt6.QtCore import Qt, QBuffer, QIODevice, QObject, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter
from PyQt6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                             QScrollArea, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from services import file_guard
from services.emumovies import overlay_folder
from services.artwork.catalog import Stopped, Target
from services.media_borders import LocalPictures
from services.artwork.collection import key_for
from services.media_catalog import BOX_PACKS, FRAMES, HQ_HELP, LICENSES, THEME, CUES, SOUNDS, game_frame, installed, obtain, read
from services.media_paks import (CONSOLES, DISPLAY_SYSTEMS, SOURCES, display_editions, installed_bezel,
                                frame_data, media_config, overlay_picture)
from ui.library.artwork_jobs import root
from ui.library.widgets.studio_targets import current_card, edition_for, file_key
from ui.pages.artwork import ArtworkDialog, _combo
from ui.pages.media_paks import _button, _label, _row, _panel
from ui.widgets.media_download import MediaThread
from ui.widgets.media_preview import Bezel


class ThemeSamples(QWidget):
    """Compact, local samples of the three pairs of menu and accent colors."""
    samples = (('Frappé', '#303446', '#81c8be'), ('Macchiato', '#24273a', '#f5a97f'),
               ('Mocha', '#1e1e2e', '#cba6f7'))

    def __init__(self):
        super().__init__()
        self.setFixedHeight(60)
        self.setAccessibleName('Frappé in teal, Macchiato in peach and Mocha in mauve')
        self.setToolTip('Download the colors to try each one across RetroVault before saving.')

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            font = self.font()
            font.setBold(True)
            font.setPixelSize(14)
            painter.setFont(font)
            width = (self.width() - 16) // 3
            for name, ground, accent in self.samples:
                painter.setPen(QColor(255, 255, 255, 40))
                painter.setBrush(QColor(ground))
                painter.drawRoundedRect(1, 1, width-2, 57, 8, 8)
                painter.setPen(Qt.PenStyle.NoPen)
                x = 14
                if width >= 153:
                    for opacity, height in ((242, 30), (145, 22), (90, 15)):
                        shade = QColor(accent)
                        shade.setAlpha(opacity)
                        painter.setBrush(shade)
                        painter.drawRoundedRect(x, 44-height, 8, height, 2, 2)
                        x += 11
                    x += 7
                painter.setPen(QColor(accent))
                painter.drawText(x, 35, name)
                painter.translate(width + 8, 0)


class MenuSound(QObject):
    """An optional short local cue on page changes. Gameplay has its own output."""
    failed = pyqtSignal(str)

    def __init__(self, parent, config):
        super().__init__(parent)
        saved = media_config(config).get('menu_sound')
        if not isinstance(saved, dict):
            saved = {}
        value, volume = saved.get('key'), saved.get('volume')
        self.key = value if isinstance(value, str) and value in CUES else ''
        self.volume = volume if type(volume) is int and 0 <= volume <= 100 else 25
        self.player = None
        self.device = None

    def navigate(self, _):
        if self.key:
            self.play(self.key, self.volume)

    def play(self, key, volume):
        try:
            if not key or not volume:
                self.stop()
                return
            audio = read(CUES[key])
            if self.player is None:
                from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
                self.output = QAudioOutput(self)
                self.player = QMediaPlayer(self)
                self.player.setAudioOutput(self.output)
                self.player.errorOccurred.connect(self._error)
            self.stop()
            self.device = QBuffer(self)
            self.device.setData(audio)
            self.device.open(QIODevice.OpenModeFlag.ReadOnly)
            self.output.setVolume(volume / 100)
            self.player.setSourceDevice(self.device, QUrl())
            self.player.play()
        except (ImportError, ValueError, OSError, RuntimeError, KeyError):
            self._error()

    def _error(self, *_):
        self.key = ''
        self.failed.emit('Menu sound unavailable. Check your audio output and the downloaded sound pack.')

    def stop(self):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        if self.device:
            self.device.close()
            self.device.deleteLater()
            self.device = None


class MediaDownloads(QDialog):
    """One explicit transfer at a time. No shell commands, external presets or credentials."""
    idle = pyqtSignal()
    GROUPS = ('Artwork', 'Themes', 'Bezels', 'Overlays', 'Videos', 'Sounds')

    def __init__(self, window, media, preferences, jobs):
        super().__init__(window)
        self.setWindowTitle('Get media')
        self.bound_file = None
        self.editions = []
        self.resize(820, 570)
        self.setMinimumSize(610, 415)
        self.window_owner, self.media, self.preferences, self.jobs = window, media, preferences, jobs
        if not media.has_retroarch:
            self.GROUPS = tuple(group for group in self.GROUPS if group != 'Overlays')
        self.worker = None
        self.emumovies = None
        self.sources = None
        self._origin = (None, None, '')
        self.closing = False
        self.sound = MenuSound(self, preferences.config())
        self.sound.failed.connect(self._tell)
        self.window_owner.pages.currentChanged.connect(self.sound.navigate)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)
        self.sources_button = _button('Download by system…', 'Choose several systems and media types at once.',
                                      self._from_systems, True)
        self.emumovies_button = _button('EmuMovies…', 'Sign in privately or choose an existing pack. '
                                        'Review your selection before adding files.', self._from_catalog)
        title = _label('Get media', 'PakTitle')
        title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _row(layout, title, self.sources_button, self.emumovies_button)
        self.stack = QStackedWidget()
        self.sections = {}
        self.buttons = {}
        row = QHBoxLayout()
        row.setSpacing(6)
        for group in self.GROUPS:
            b = _button(group, 'Show ' + group.lower() + ' options. Nothing downloads yet.',
                        lambda _, key=group: self.select(key))
            self.buttons[group] = b
            b.setObjectName('DownloadCategory')
            b.setAutoDefault(False)
            b.setCheckable(True)
            row.addWidget(b)
            scroll = QScrollArea()
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(QWidget())
            body = self.sections[group] = QVBoxLayout(scroll.widget())
            body.setContentsMargins(0, 1, 8, 1)
            body.setSpacing(12)
            self._build(group, body)
            body.addStretch()
            self.stack.addWidget(scroll)
        layout.addLayout(row)
        layout.addWidget(self.stack, 1)
        self.notice = _label('', 'PakNotice')
        self.notice.setMaximumHeight(82)
        layout.addWidget(self.notice)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        self.bar.setRange(0, 0)
        self.bar.setAccessibleName('Downloading media')
        self.bar.hide()
        layout.addWidget(self.bar)
        self.cancel = _button('Cancel download', 'Stop this transfer.', self._cancel)
        self.cancel.hide()
        self.close_button = _button('Done', 'Return to RetroVault.', self.reject)
        _row(layout, self.cancel, None, self.close_button)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.select('Themes')

    def _block(self, body, source, heading, copy):
        section = _panel(body)
        section.addWidget(_label(source, 'LibrarySubtitle'))
        section.addWidget(_label(heading, 'PakTitle'))
        section.addWidget(_label(copy))
        return section

    def _build(self, group, body):
        if group == 'Artwork':
            card = self._block(body, 'Community scans   /   Libretro', 'Build your own box collection',
                               'Choose covers, spines, cartridges, discs, logos or screenshots. '
                               'Open Game info → Artwork to rotate a box, read the back or use a personal scan.')
            card.addWidget(_button('Library artwork…', 'Choose games, image types and sources before downloading.',
                                   lambda: ArtworkDialog(self, self.jobs).open(), True))
            card.addWidget(_label('Already have art? Put your images in the artwork folder and refresh the Library. '
                                  'Matching uses the game filename and system.'))
            pack = self._block(body, 'EmuMovies   /   Box art', 'Ready-made 3D box pictures',
                               'These are still images of game boxes at an angle. For a box you can turn, '
                               'choose 3D box set in Library artwork instead.')
            self.pack = _combo('Console for 3D box pictures')
            for key, (size, _) in BOX_PACKS.items():
                self.pack.addItem(f'{CONSOLES[key]}  ·  about {size}', key)
            self.pack_site = _button('Get boxes ↗', 'Sign in at EmuMovies and check the collection size there.',
                                     self._pack_site, True)
            self.pack_folder = _button('Open 3D folder…', 'Create or open the 3D Boxes folder for this console '
                                       'in your artwork directory. Existing pictures stay in place.', self._pack_folder)
            _row(pack, self.pack, self.pack_site, self.pack_folder)
            pack.addWidget(_label('Unpack the pictures here, then choose Refresh Library. Set Card picture to '
                                  '3D box image to display matching files.'))
        elif group == 'Themes':
            card = self._block(body, 'Catppuccin   /   Desktop colors', 'Three new looks for RetroVault',
                               'Frappé adds cool teal accents, Macchiato brings peach highlights and Mocha '
                               'adds soft mauve. Choose a theme to preview it before saving. Game colors stay the same.')
            card.addWidget(ThemeSamples())
            card.addWidget(_label('One 84 KB color table from GitHub. No fonts, scripts or game files.'))
            self.themes = _button('Download themes', 'Get the official Catppuccin palette. Your menu colors '
                                  'change only when you select a theme.', self._themes, True)
            _row(card, self.themes, _button('View license ↗', 'Open the Catppuccin license on GitHub.',
                                           lambda: self._link('catppuccin')), None)
            self._included(body, 'Four built-in themes', 'Try the original RetroVault colors offline.',
                           'Themes', self.media.themes)
        elif group == 'Bezels':
            card = self._block(body, 'The Bezel Project', 'A custom border for one game',
                               'Choose a game for NES, SNES, Genesis, Master System, Game Gear or SG-1000. '
                               'Preview a downloaded bezel or get one matching image. Choose Use this frame to apply it.')
            self.games = _combo('Game for the bezel')
            self.games.setEditable(True)
            self.games.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            self.games.completer().setFilterMode(Qt.MatchFlag.MatchContains)
            self.games.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            self.games.lineEdit().setPlaceholderText('Search your games')
            card.addWidget(self.games)
            self.frame = _button('Get game bezel', 'Find a frame for this game.', self._frame, True)
            self.local_offer = ''
            self.games.currentIndexChanged.connect(self._bezel_offer)
            _row(card, self.frame, _button('View collection ↗', 'Visit The Bezel Project on GitHub.',
                                          self._frame_source), None)
            card.addWidget(_label('Up to 4 MB for the list plus one picture up to 24 MB. Availability varies by game.'))
            self._included(body, 'Duimon  ·  Console frames', 'Choose one border for every game on a system. '
                           'Downloaded frames work offline.', 'Bezels', self.media.bezels)
        elif group == 'Overlays':
            card = self._block(body, 'Orionsangel   /   Duimon   /   EmuMovies', 'Console art and screen effects',
                               'Get a picture for the space around a game, or explore TV effects for RetroArch. '
                               'The creator pages below open in your browser. You choose which files to get there.')
            _row(card, _button('Orionsangel ↗', 'Console and game-themed bezel art on the Libretro forum.',
                               lambda: self._link('orionsangel')),
                 _button('Duimon ↗', 'Standalone screen overlays, including Genesis. Opens GitHub.',
                         lambda: self._link('duimon_frames')),
                 _button('EmuMovies ↗', 'Browse bezel and overlay packs. An account may be required.',
                         lambda: self._link('emumovies')), None)
            card.addWidget(_label('For Managed Libretro pick a still PNG with a clear center. Multi-file Mega Bezel '
                                  'effects require separate RetroArch setup.'))
            self._included(body, 'Game and system borders', 'Choose Download by system → GitHub for game or system '
                           'overlays. Existing pictures are reused. You can also preview your own PNG in Bezels.',
                           'Bezels', self.media.bezels)
        elif group == 'Videos':
            card = self._block(body, 'EmuMovies   /   Video snaps', 'Watch a game before you play',
                               'Get short gameplay clips for the Library. Choose a system to open its video pack '
                               'in your browser. Sign in on EmuMovies and check the size before downloading. '
                               'A complete collection can be several gigabytes.')
            self.system = _combo('Movie collection')
            for key, name in CONSOLES.items():
                self.system.addItem(name, key)
            _row(card, self.system, _button('Get videos ↗', 'Open the standard-quality EmuMovies pack. '
                                          'The website handles your account and download.',
                                          lambda: self._link(self.system.currentData()), True),
                 _button('HQ options ↗', 'Open EmuMovies help for high-quality downloads through its file service.',
                         lambda: self._open_url(HQ_HELP)))
            card.addWidget(_label('For higher resolution, EmuMovies offers HQ clips through Sync or FTP. '
                                  'Those services may require a paid membership.'))
            self._included(body, 'Add your downloaded clips', 'Unpack the MP4 files, then link your folder. '
                           'Or link one clip in Game info → Movie options. Playback is always on demand.',
                           'Videos', self.media.movies)
        else:
            card = self._block(body, 'ViRiX Dreamcore   /   CC BY-NC 3.0', 'A little sound when you change pages',
                               'Four short menu sounds from Libretro. Get the pack, choose a cue and listen '
                               'before enabling it. Game audio is independent. For personal, noncommercial use.')
            self.get_sound = _button('Download sounds  ·  19 KB', 'Get four original Ogg clips from GitHub. '
                                     'No music, startup sounds or playback until you choose.', self._sounds, True)
            _row(card, self.get_sound, _button('Credits ↗', 'Read the sound author’s notes on GitHub.',
                                              lambda: self._link('virix')),
                 _button('License ↗', 'Open the Creative Commons noncommercial license.',
                         lambda: self._link('sounds')), None)
            panel = _panel(body)
            panel.addWidget(_label('Menu sound', 'SectionTitle'))
            self.cue = _combo('Choose a menu sound')
            self.cue.addItem('Off', '')
            for key, name in SOUNDS.items():
                self.cue.addItem(name, key)
            self.cue.currentIndexChanged.connect(self._enable_cue)
            self.volume = QSlider(Qt.Orientation.Horizontal)
            self.volume.setRange(0, 100)
            self.volume.setAccessibleName('Menu sound volume')
            self.level = QLabel('25%')
            self.level.setMinimumWidth(self.level.fontMetrics().horizontalAdvance('100%') + 6)
            self.volume.valueChanged.connect(lambda i: self.level.setText(str(i) + '%'))
            self.listen = _button('Listen', 'Play this cue once at the selected volume.',
                                  lambda: self.sound.play(self.cue.currentData(), self.volume.value()))
            self.save = _button('Save sound', 'Use this choice on page changes. Choose Off for silence.',
                                self._sound_choice, True)
            _row(panel, self.cue, self.volume, self.level, self.listen, self.save)

    def _included(self, body, title, explanation, button, page):
        card = _panel(body)
        card.addWidget(_label(title, 'SectionTitle'))
        card.addWidget(_label(explanation))
        _row(card, _button('Go to ' + button, explanation, lambda: self._go(page)), None)

    def _link(self, name):
        url = SOURCES.get(name) if name in SOURCES else LICENSES.get(name)
        self._open_url(url)

    def _open_url(self, url):
        if not url or not QDesktopServices.openUrl(QUrl(url)):
            self._tell('Could not open your browser.')

    def _pack_site(self):
        key = self.pack.currentData()
        if key in BOX_PACKS:
            self._open_url(BOX_PACKS[key][1])

    def _pack_folder(self):
        key = self.pack.currentData()
        if key not in BOX_PACKS:
            return
        try:
            if root(self.jobs.config()) != self.jobs.directory:
                raise ValueError('Your artwork folder changed. Refresh the Library first.')
            folder = self.jobs.directory / CONSOLES[key] / '3D Boxes'
            with file_guard.directory(folder, create=True) as opened:
                opened.check()
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                    raise ValueError('Open this folder in your file manager — ' + str(folder))
            self._tell('After adding pictures, choose Refresh Library.')
        except (OSError, ValueError) as exc:
            self._tell(str(exc))

    def _frame_source(self):
        game = self.games.currentData()
        self._open_url(LICENSES[game.rvdb_platform_id if game else next(iter(FRAMES))])

    def _bezel_offer(self):
        self.local_offer = ''
        index = self.games.currentIndex()
        if 0 <= index < len(self.editions):
            try:
                self.local_offer = installed_bezel(self.games.currentData().rvdb_platform_id, self.editions[index][0])
            except (ValueError, OSError):
                # A broken local entry cannot authorize a transfer.
                self.local_offer = None
        self.frame.setEnabled(index >= 0 and self.local_offer is not None)
        if self.local_offer is None:
            text, tip = 'Check local file', 'The downloaded bezel record is unreadable. No download will start.'
        elif self.local_offer:
            text, tip = 'Preview game bezel', 'Open the downloaded frame for this game. No download is needed.'
        else:
            text, tip = 'Get game bezel', 'Check a public list and download one matching PNG for preview.'
        self.frame.setText(text)
        self.frame.setToolTip(tip)
        self.frame.setAccessibleDescription(tip)

    def _go(self, page):
        self.accept()
        if page is self.media.movies:
            page.console.setCurrentIndex(page.console.findData(self.system.currentData()))
        self.media.tabs.setCurrentWidget(page)
        self.window_owner.pages.show_page('RetroVault Visuals')

    def _tell(self, message):
        self.notice.setText(message)
        self.notice.setToolTip(message)

    def select(self, group, *, active=None, file=None, platform=''):
        if self.worker:
            return
        if group == 'Overlays' and group not in self.buttons:
            group = 'Bezels'
        for name, button in self.buttons.items():
            button.setChecked(group == name)
        self.stack.setCurrentIndex(self.GROUPS.index(group))
        self.buttons[group].setFocus()
        if group == 'Bezels':
            games = self.jobs.library.all_games
            selected = active if active is not None else self.jobs.library.details.current_game
            self.games.clear()
            self.editions = []
            choice = -1
            system_row = -1
            supported = (g for g in games if getattr(g, 'rvdb_platform_id', '') in FRAMES)
            for game in sorted(supported, key=lambda g: g.name.casefold()):
                for edition, path in display_editions(game).items():
                    n = self.games.count()
                    if game.rvdb_platform_id == platform and system_row < 0:
                        system_row = n
                    if game is selected and (edition, path) == file_key(file if file is not None else game):
                        choice = n
                    label = f'{DISPLAY_SYSTEMS[game.rvdb_platform_id]}  ·  {game.name}   /   {Path(path).name}'
                    self.editions.append((edition, path))
                    self.games.addItem(label, game)
                    self.games.setItemData(n, path, Qt.ItemDataRole.ToolTipRole)
            if active is not None or choice >= 0 or platform:
                self.games.setCurrentIndex(choice if active is not None or not platform else system_row)
            self._bezel_offer()
        self._sync()
        self._tell('Choose an item to get it. Links marked ↗ open the creator’s website.')
        if group == 'Bezels' and not self.games.count():
            self._tell('Add a game from one of the listed systems to look for a matching bezel.')

    def show_section(self, group='Themes', *, active=None, file=None, platform=''):
        self._origin = active, file, platform
        self.select(group, active=active, file=file, platform=platform)
        if platform in BOX_PACKS:
            self.pack.setCurrentIndex(self.pack.findData(platform))
        if group == 'Videos' and platform:
            index = self.system.findData(platform)
            if index >= 0:
                self.system.setCurrentIndex(index)
            else:
                self._tell('No direct video pack for this system. Only the three listed collections are linked.')
        area = self.screen().availableGeometry()
        self.resize(min(820, area.width()-56), min(610, area.height()-90))
        self.open()

    def _from_catalog(self):
        game, edition, platform = self._origin
        group = self.GROUPS[self.stack.currentIndex()]
        if group == 'Bezels' and self.games.currentData() is not None:
            game = self.games.currentData()
            key, path = self.editions[self.games.currentIndex()]
            edition = dict(local_file_id=key, rom=path)
        elif group == 'Artwork' and platform in BOX_PACKS and platform != self.pack.currentData():
            # An explicit change of console supersedes the starting game.
            game, edition, platform = None, None, self.pack.currentData()
        elif group == 'Videos':
            platform = self.system.currentData()
            if game is not None and game.rvdb_platform_id != platform:
                game = edition = None
        elif game is None and not platform:
            game = self.jobs.library.details.current_game
        self.open_emumovies(group, game, edition, platform)

    def _from_systems(self):
        group = self.GROUPS[self.stack.currentIndex()]
        section = {'Artwork': 'art', 'Themes': 'theme', 'Bezels': 'frame', 'Overlays': 'overlay',
                   'Videos': 'movie', 'Sounds': 'sound'}[group]
        self.open_sources(self._origin[2], section)

    def open_sources(self, platform='', section='', *, focus=None):
        if self.closing or self.worker or self.emumovies is not None:
            return
        if self.sources is not None:
            self.sources.raise_()
            self.sources.activateWindow()
            return
        from ui.pages.media_sources import MediaSources
        dialog = self.sources = MediaSources(self, platform, section, focus=focus)
        dialog.finished.connect(self._sources_closed)
        # The window owner outlives a Studio that closes during a Library scan.
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.show()
        return dialog

    def _sources_closed(self):
        if self.sources is None or self.sender() is not self.sources:
            return
        dialog, self.sources = self.sources, None
        if not self.closing:
            if {'overlay', 'game_overlay'} & dialog.added and 'Overlays' in self.GROUPS:
                self.window_owner.pages.pages['Overlays'].refresh_overlays()
            if 'video' in dialog.added:
                self.media.movies.refresh()
                self.media.movies.folder_changed.emit()
            self._sync()
        self.idle.emit()

    def open_emumovies(self, group, game=None, edition=None, platform='', *, role=None):
        from ui.pages.emumovies import EmuMoviesDialog
        if self.closing or self.worker or self.emumovies is not None or self.sources is not None:
            return
        try:
            parent = self if self.isVisible() else self.window_owner
            dialog = EmuMoviesDialog(self, parent, group, game, edition, platform)
            if role is not None:
                dialog.role.setCurrentIndex(dialog.role.findData(role))
        except (OSError, ValueError) as exc:
            if self.isVisible():
                self._tell(str(exc))
            else:
                self.window_owner.statusBar().showMessage(str(exc), 7000)
            return
        self.emumovies = dialog
        dialog.finished.connect(self._emumovies_closed)
        dialog.open()

    def _emumovies_closed(self):
        dialog, self.emumovies = self.emumovies, None
        if dialog.applied and self.isVisible():
            self._tell('Your choices are in RetroVault. You can change them in Media Studio.')
        self.idle.emit()

    def _sync(self):
        self.themes.setText('Preview installed themes' if installed((THEME,)) else 'Download themes  ·  84 KB')
        self.have_sounds = installed(CUES.values())
        self.get_sound.setDisabled(self.have_sounds)
        self.get_sound.setText('Four sounds installed' if self.have_sounds else 'Download sounds  ·  19 KB')
        self.cue.setEnabled(self.have_sounds)
        self.cue.setCurrentIndex(max(0, self.cue.findData(self.sound.key)))
        self.volume.setValue(self.sound.volume)
        self.level.setText(str(self.sound.volume) + '%')
        self._enable_cue()

    def _enable_cue(self):
        self.listen.setEnabled(self.have_sounds and bool(self.cue.currentData()))
        self.volume.setEnabled(self.listen.isEnabled())
        self.save.setEnabled(self.have_sounds or bool(self.sound.key))

    def _themes(self):
        if installed((THEME,)):
            self._show_colors()
        else:
            self._run('Themes', lambda fetch, worker: obtain((THEME,), fetch, worker.isInterruptionRequested))

    def _show_colors(self):
        self.media.themes.load_palettes()
        self._go(self.media.themes)
        self.media.themes.tell('Added Catppuccin. Try Frappé, Macchiato or Mocha, then choose Keep theme.')

    def _sounds(self):
        self._run('Sounds', lambda fetch, worker: obtain(CUES.values(), fetch, worker.isInterruptionRequested))

    def _sound_choice(self):
        key, volume = self.cue.currentData(), self.volume.value()
        try:
            self.preferences.choose_sound(key, volume)
        except (OSError, ValueError) as exc:
            self._tell(str(exc))
            return
        self.sound.stop()
        self.sound.key, self.sound.volume = key, volume
        self._tell('Menu sounds saved.' if key else 'Menu sounds off.')

    def _frame(self):
        game = self.games.currentData()
        if (not game or self.games.currentText() != self.games.itemText(self.games.currentIndex())
                or not any(g is game for g in self.jobs.library.all_games)):
            self._tell('Choose a current Library game from the list.')
            return
        try:
            current_card(self.jobs.library.all_games, game)
            edition, path = self.editions[self.games.currentIndex()]
            variant = dict(local_file_id=edition, rom=path)
            item = edition_for(game, variant)
            target = Target.from_game(item)
            if self.local_offer != installed_bezel(target.platform, edition):
                self._bezel_offer()
                self._tell('The downloaded bezel changed. Review the new choice.')
                return
        except (IndexError, OSError, ValueError):
            self._tell('This game changed. Choose it again before downloading.')
            return
        if self.local_offer:
            panel = self.media.bezels
            self._go(panel)
            if not panel.show_game(item) or panel.edition != edition or panel.installed != self.local_offer:
                panel.tell('The downloaded bezel changed. Reopen this game.', True)
                return
            panel.mode.setCurrentIndex(panel.mode.findData('game'))
            return
        self.bound_game = (game, key_for(game))
        self.bound_file = (variant, target)
        try:
            overlays = overlay_folder(self.preferences.config())
        except ValueError:
            overlays = None

        def preview(fetch, worker):
            def guard():
                if worker.isInterruptionRequested():
                    raise Stopped('Preview canceled.')

            cached = overlay_picture(target.platform, edition)
            if cached:
                return frame_data(target.platform, cached)[0], target.region
            return game_frame(target, fetch, local=LocalPictures(overlays, guard))

        self._run('Bezels', preview)

    def _run(self, kind, task):
        if self.worker or self.closing:
            return
        self._tell('Getting ' + kind.lower() + ' from GitHub…')
        self.stack.setDisabled(True)
        self.sources_button.setEnabled(False)
        self.emumovies_button.setEnabled(False)
        self.close_button.setDisabled(True)
        self.bar.show()
        self.cancel.show()
        for button in self.buttons.values():
            button.setDisabled(True)
        self.kind = kind
        self.cancelled = False
        self.worker = MediaThread(task, self)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _finished(self):
        job, self.worker = self.worker, None
        job.deleteLater()
        self.stack.setEnabled(True)
        self.sources_button.setEnabled(True)
        self.emumovies_button.setEnabled(True)
        self.close_button.setEnabled(True)
        self.bar.hide()
        self.cancel.hide()
        for button in self.buttons.values():
            button.setEnabled(True)
        self._sync()
        if self.closing:
            super().reject()
        elif job.problem or self.cancelled:
            self._tell(job.problem or 'Cancelled.')
        elif self.kind == 'Themes':
            self._show_colors()
        elif self.kind == 'Sounds':
            self._tell('Sounds ready. Pick one, then choose Listen.')
        elif self.kind == 'Bezels':
            self._preview_frame(*job.result)
        self.idle.emit()

    def _preview_frame(self, payload, region):
        game, key = self.bound_game
        try:
            if not self.bound_file or key != key_for(game) or current_card(self.jobs.library.all_games, game) is not game:
                raise ValueError
            variant, target = self.bound_file
            item = edition_for(game, variant)
            if (item.local_file_id not in display_editions(game)
                    or Target.from_game(item) != target):
                raise ValueError
        except (OSError, ValueError):
            self._tell('The Library changed. No frame was applied.')
            return
        try:
            frame = Bezel(payload)
        except (ValueError, OSError) as exc:
            self._tell(str(exc))
            return
        bezels = self.media.bezels
        self._go(bezels)
        if not bezels.show_game(item) or bezels.edition != item.local_file_id:
            bezels.tell('The selected game changed. No frame was applied.', True)
            return
        bezels.local = payload, frame, 'The Bezel Project  ·  ' + (region or game.name)
        bezels.mode.setCurrentIndex(bezels.mode.findData('local'))
        bezels.render()
        bezels.tell('Preview only. Choose Use this frame to keep it for this game.')

    def _cancel(self):
        if self.worker:
            self.cancelled = True
            self.worker.requestInterruption()
            self._tell('Cancelling…')

    def reject(self):
        self.sound.stop()
        if self.worker:
            self._cancel()
        else:
            super().reject()

    def shutdown(self):
        self.closing = True
        self.sound.stop()
        self._cancel()
        if self.emumovies is not None:
            self.emumovies.reject()
        if self.sources is not None:
            self.sources.reject()
        return self.worker is None and self.emumovies is None and self.sources is None
