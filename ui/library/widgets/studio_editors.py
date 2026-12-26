"""Focused Media Studio panels. All writes use the ordinary Library and Media Packs stores."""
from copy import copy

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QSlider, QVBoxLayout

from services.artwork.collection import CARDS, card_styles, paint_choice
from services.media_catalog import CUES, SOUNDS, installed
from services.media_paks import (BEZEL_SYSTEMS, MOVIE_SYSTEMS, clip_names, find_movie, movie_folder,
                                 movie_override, theme_id)
from services.presentation.system_bezels import SYSTEM_BEZELS
from ui.pages.artwork import ArtworkDialog, _combo
from ui.pages.media_paks import Bezels, Themes, _Tab, _button, _label, _panel, _row
from ui.widgets.media_preview import MoviePreview
from .game_card import CoverLabel


class Hint(_Tab):
    def __init__(self, title, hint, text=None, callback=None):
        super().__init__(title, hint)
        if text:
            self.action = _button(text, hint, callback, True)
            _row(self.body, self.action, None)
        self.finish()


class Frames(Bezels):
    def __init__(self, studio):
        super().__init__()
        self.embedded = True
        self.studio = studio
        home = studio.hub.media.bezels
        self.preferences = studio.hub.preferences
        self.set_frame, self.set_fullscreen = home.set_frame, home.set_fullscreen
        picker = studio.picker
        key = picker.platform
        if key not in BEZEL_SYSTEMS:
            raise ValueError('Select a system that supports bezels.')
        self.console.setCurrentIndex(self.console.findData(key))
        self.console.hide()
        self.editions.hide()
        self.back.hide()
        if picker.key == 'game' and key in SYSTEM_BEZELS:
            # A game selection can preview a system default, never edit it silently.
            self.mode.setEnabled(False)
            self.apply.hide()
            if studio.playing is None:
                self.edit_system = _button('Edit system bezel', 'Change the default for this whole system.',
                                           lambda: studio.to_system(key), True)
                self.heading.addWidget(self.edit_system)
        elif picker.key == 'game':
            target = picker.target()
            if not self.show_game(target) or self.edition != target.local_file_id:
                raise ValueError('This file needs a Library ID. Scan the game folder before choosing a frame.')
        else:
            self.load()

    def _scope(self, customized=False):
        super()._scope(customized)
        if self.edition:
            self.edition_bar.setVisible(customized)

    def _current(self):
        try:
            self.studio.check_active(self)
            picker = self.studio.picker
            edition = picker.target().local_file_id if picker.game else None
            if self.console.currentData() != picker.platform or self.edition != edition:
                raise ValueError('The game file changed. Choose it again.')
        except (OSError, ValueError) as exc:
            self.tell(str(exc), True)
            return False
        return True

    def save(self):
        if self._current():
            super().save()
            home = self.studio.hub.media.bezels
            key = self.console.currentData()
            if (key in SYSTEM_BEZELS and self.saved == self.mode.currentData()
                    and home.console.currentData() == key):
                home.load()

    def save_fullscreen(self, enabled):
        if self._current():
            super().save_fullscreen(enabled)
        else:
            self.fullscreen.setChecked(not enabled)

    def reset_edition(self):
        if self._current():
            super().reset_edition()

    def dispose(self):
        self.transfer.cancel()


class Appearance(Themes):
    def __init__(self, studio):
        super().__init__()
        self.home = studio.hub.media.themes
        self.preferences = studio.hub.preferences
        self.saved = self.preview = theme_id(self.preferences.config())
        self.sync()

    def save(self):
        super().save()
        self.home.load_palettes()
        self.home.preview = self.home.saved = self.saved
        self.home.sync()

    def dispose(self):
        self.undo()


class Sounds(_Tab):
    def __init__(self, studio):
        super().__init__('Menu sounds', 'Play a short sound when switching pages. Game sound stays the same.')
        self.preferences = studio.hub.preferences
        self.sound = studio.hub.downloads.sound
        self.sound.failed.connect(self._error)
        card = _panel(self.body)
        card.addWidget(_label('When I switch pages', 'SectionTitle'))
        self.cue = _combo('Sound when changing pages')
        self.cue.addItem('Off', '')
        self.have_pack = installed(CUES.values())
        if self.have_pack:
            for key, name in SOUNDS.items():
                self.cue.addItem(name, key)
        elif self.sound.key:
            self.cue.addItem('Sound pack unavailable', self.sound.key)
        self.cue.setCurrentIndex(max(0, self.cue.findData(self.sound.key)))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setObjectName('MenuVolume')
        self.volume.setAccessibleName('Menu volume')
        self.volume.setRange(0, 100)
        self.volume.setValue(self.sound.volume)
        self.level = QLabel()
        self.level.setMinimumWidth(self.level.fontMetrics().horizontalAdvance('100%') + 9)
        self.level.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.try_sound = _button('Listen', 'Play the selected menu sound once.', self._listen)
        self.apply = _button('Save sound', 'Remember this choice for all pages.', self.save, True)
        _row(card, self.cue, self.try_sound, None, self.apply)
        _row(card, QLabel('Volume'), self.volume, self.level)
        pack = _panel(self.body)
        from ui.pages.media_hub import MediaArt
        pack.addWidget(MediaArt('sound', '#62d4d7'), 0, Qt.AlignmentFlag.AlignHCenter)
        pack.addWidget(_label('ViRiX Dreamcore  ·  ' + ('Installed' if self.have_pack else 'Optional pack  ·  19 KB'),
                              'SectionTitle'))
        pack.addWidget(_label('Four menu sounds    ·    ' + '    ·    '.join(SOUNDS.values())))
        pack.addWidget(_label('Choose a sound and press Listen to try it before saving.' if self.have_pack
                              else 'Choose Get media → Sounds to download the pack. Your menus stay silent until you choose a sound.'))
        self.volume.valueChanged.connect(self._sync)
        self.cue.currentIndexChanged.connect(self._sync)
        self._sync()
        self.finish()

    def _error(self, message):
        self.tell(message, True)

    def _sync(self):
        key = self.cue.currentData()
        self.level.setText(f'{self.volume.value()}%')
        self.try_sound.setEnabled(self.have_pack and bool(key and self.volume.value()))
        self.volume.setEnabled(self.have_pack and bool(key))
        self.apply.setEnabled((self.have_pack or not key)
                              and (key, self.volume.value()) != (self.sound.key, self.sound.volume))

    def _listen(self):
        self.sound.play(self.cue.currentData(), self.volume.value())

    def save(self):
        key, volume = self.cue.currentData(), self.volume.value()
        try:
            self.preferences.choose_sound(key, volume)
        except (OSError, ValueError) as exc:
            self.tell(str(exc), True)
            return
        self.sound.stop()
        self.sound.key, self.sound.volume = key, volume
        self._sync()
        self.tell('Menu sound saved.' if key else 'Menu sounds off.')

    def dispose(self):
        self.sound.stop()


class Clips(_Tab):
    def __init__(self, studio):
        self.game = studio.picker.game
        self.key = studio.picker.platform
        super().__init__('Gameplay videos', 'Link one short MP4 to this Library card. Watch it in Game info.'
                         if self.game else 'Choose a folder of short MP4 clips. Each filename should match a game. '
                         'A clip linked to one game takes priority over its folder.')
        self.studio = studio
        self.preferences = studio.hub.preferences
        card = _panel(self.body)
        self.path = _label('', 'PakPath')
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.addWidget(self.path)
        self.link = _button('Choose video…' if self.game else 'Choose folder…',
                            'Keep the originals where they are. Only the link changes.', self.choose, True)
        self.remove = _button('Use system folder' if self.game else 'Unlink folder',
                              'Clear just this link. Your videos stay on disk.', lambda: self.set_path(''))
        self.watch = _button('Play video', 'Open the clip in a separate preview. Close it to return.', self.play)
        _row(card, self.link, self.watch, self.remove, None)
        self.note = _label('')
        card.addWidget(self.note)
        self.finish()
        self.refresh()

    def refresh(self):
        config = self.preferences.config()
        folder = movie_folder(config, self.key)
        if self.game is None:
            self.watch.hide()
            self.remove.setEnabled(bool(folder))
            self.path.setText(folder or 'No video folder linked for ' + MOVIE_SYSTEMS[self.key])
            self.note.setText('Store each system’s videos in a separate folder. Movies never start automatically.')
            return
        own = movie_override(config, self.game)
        self.remove.setEnabled(bool(own))
        self.remove.setText('Use system folder' if folder else 'Unlink video')
        self.watch.setEnabled(False)
        self.path.setText(own or folder or 'No video linked')
        self.note.setText('')
        try:
            entry = find_movie(config, self.game)
        except (OSError, ValueError) as exc:
            self.note.setText(f'Cannot play the linked clip. {exc}')
            return
        if entry:
            self.watch.setEnabled(True)
            source = 'Your choice' if own else 'From the system folder'
            self.note.setText(source + '  ·  ' + entry.path.name)
        else:
            names = ' or '.join(name + '.mp4' for name in clip_names(self.game))
            self.note.setText('Pick an MP4 up to 128 MB.' + (f' In the system folder, use {names}.' if names else ''))

    def choose(self):
        if self.game:
            path, _ = QFileDialog.getOpenFileName(self, 'Choose a gameplay clip', '', 'MP4 videos (*.mp4 *.MP4)')
        else:
            path = QFileDialog.getExistingDirectory(self, 'Choose a gameplay video folder')
        if path:
            self.set_path(path)

    def set_path(self, path):
        try:
            self.studio.check_active(self)
            if self.game is not None:
                self.preferences.choose_movie(self.game, path)
            else:
                self.preferences.choose_folder(self.key, path)
        except (OSError, ValueError) as exc:
            self.tell(str(exc), True)
            return
        self.studio.hub.media.movies.folder_changed.emit()
        try:
            self.refresh()
        except (OSError, ValueError) as exc:
            self.tell(f'Link changed. Could not read it back. {exc}', True)
            return
        self.tell('Video link saved.' if path else 'Link removed. The original files are safe.')

    def play(self):
        try:
            self.studio.check_active(self)
            entry = find_movie(self.preferences.config(), self.game)
            if not entry:
                raise ValueError('Choose a video first.')
            MoviePreview(self, self.game.name, entry).play()
        except (OSError, RuntimeError, ValueError) as exc:
            self.tell(str(exc), True)


class Pictures(_Tab):
    def __init__(self, studio):
        super().__init__('Library pictures', 'Choose the picture to show on game cards. '
                         'Your picks for individual games stay in place.')
        self.platform = studio.picker.platform
        self.studio = studio
        self.artwork_jobs = studio.hub.jobs
        panel = _panel(self.body)
        row = QHBoxLayout()
        row.setSpacing(18)
        self.cover = CoverLabel()
        self.cover.setFixedSize(122, 154)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setScaledContents(False)
        row.addWidget(self.cover)
        tools = QVBoxLayout()
        tools.setSpacing(10)
        self.summary = _label('', 'SectionTitle')
        tools.addWidget(self.summary)
        self.style = _combo('Picture on each Library card')
        self.cards = card_styles(self.artwork_jobs.config())
        if self.platform:
            self.style.addItem('Use Library setting  ·  ' + CARDS[self.cards['']], '')
        for key, name in CARDS.items():
            self.style.addItem(name, key)
        self.style.setCurrentIndex(self.style.findData(self.cards.get(self.platform, '')))
        self.apply = _button('Save card style', 'Use local pictures. No downloads.', self.save, True)
        self.style.currentIndexChanged.connect(self.refresh)
        tools.addWidget(self.style)
        tools.addWidget(self.apply)
        self.look = _button('Find or refresh pictures…', 'Choose the kinds of pictures and the sources to use.',
                            self.open_artwork)
        tools.addWidget(self.look)
        tools.addStretch()
        row.addLayout(tools, 1)
        panel.addLayout(row)
        self.note = _label('')
        panel.addWidget(self.note)
        self.finish()
        self.artwork_jobs.changed.connect(self.changed)
        self.artwork_jobs.busy_changed.connect(self.refresh)
        games = studio.picker.rows if self.platform else studio.picker.catalog
        self.look.setEnabled(bool(games))
        self.sample = next((g for g in games if getattr(g, 'artwork_items', ())), None)
        self.refresh()

    def changed(self, game):
        if self.sample is None and (not self.platform or game.rvdb_platform_id == self.platform):
            self.sample = game
        if self.sample is game:
            self.refresh()

    def refresh(self):
        selected = self.style.currentData()
        self.apply.setEnabled(self.artwork_jobs.worker is None and selected != self.cards.get(self.platform, ''))
        self.summary.setText('Card preview' if self.sample else 'Preferred picture')
        self.cover.setVisible(self.sample is not None)
        tip = 'Missing views use the best available picture.'
        if self.sample:
            item = copy(self.sample)
            style = selected or self.cards['']
            item.artwork = paint_choice(item, item.artwork_items, '', style)
            self.cover.show_cover(item)
            tip = f'Example  ·  {item.name}. ' + tip
        else:
            tip = 'Add games and pictures to see a preview here.'
        self.note.setText(tip)

    def save(self):
        try:
            self.studio.check_active(self)
            self.artwork_jobs.set_card_style(self.platform or None, self.style.currentData())
        except (OSError, ValueError) as exc:
            self.tell(str(exc), True)
            return
        self.cards = self.artwork_jobs.cards
        self.refresh()
        self.tell('Card style saved. Individual pictures still take priority.')

    def open_artwork(self):
        ArtworkDialog(self, self.artwork_jobs, target=self.platform or 'all').open()
