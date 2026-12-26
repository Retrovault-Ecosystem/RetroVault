"""One on-demand editor shared by Library, Playlists, Systems and Media Packs."""
from PyQt6.QtCore import Qt, QObject, QSignalBlocker
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox,
                             QPushButton, QSizePolicy, QVBoxLayout)

from services.emulators.models import DIRECT, RETROARCH, SNES9X, selected_backend
from services.media_paks import BEZEL_SYSTEMS, DISPLAY_SYSTEMS, MOVIE_SYSTEMS, media_config
from services.presentation.system_bezels import SYSTEM_BEZELS
from ui.pages.artwork import _check
from ui.pages.media_paks import _button, _label, _row
from .artwork_viewer import StudioGallery
from .studio_assets import Effects
from .studio_editors import Appearance, Clips, Frames, Hint, Pictures, Sounds
from .studio_targets import TargetPicker, current_card

SECTIONS = {
    'art': ('Pictures', 'Choose covers, box views, labels, logos and screenshots.', 'Artwork'),
    'movie': ('Videos', 'Choose a gameplay preview or a folder of clips.', 'Videos'),
    'frame': ('Bezels', 'Preview a system bezel or choose a border for a game.', 'Bezels'),
    'overlay': ('Overlays', 'Choose a RetroArch overlay for a game or a whole system.', 'Overlays'),
    'shader': ('Filters', 'Choose a RetroArch screen effect, also called a shader.', 'Filters'),
    'theme': ('Themes', 'Try different colors for the app.', 'Themes'),
    'sound': ('Sounds', 'Choose a sound for switching pages.', 'Sounds'),
}


class MediaStudioHub(QObject):
    def __init__(self, window, media, preferences):
        super().__init__(window)
        self.owner, self.media, self.preferences = window, media, preferences
        self.jobs, self.downloads = window.artwork_jobs, window.media_downloads
        self.presentation = self.jobs.library.details.presentation_studio.service
        self.dialog = None

    @property
    def galleries(self):
        pages = self.owner.pages.pages
        if 'Overlays' not in pages:
            return {}
        return {'overlay': pages['Overlays'].overlay_service, 'shader': pages['Shaders'].shader_service}

    def refresh_effects(self):
        for details in self.owner._launch_status_details:
            details.presentation_studio.refresh()

    def open(self, game=None, *, platform='', section='', reference=''):
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return self.dialog
        try:
            dialog = MediaStudio(self, game, platform=platform, section=section, reference=reference)
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self.owner, 'Media Studio', str(exc))
            return None
        self.dialog = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.finished.connect(self._closed)
        dialog.open()
        return dialog

    def _closed(self):
        self.dialog = None

    def before_play(self, game, variant):
        # Only the Play flow may opt into this prompt. Never start another launch.
        if media_config(self.preferences.config()).get('show_before_play') is not True:
            return True
        if self.dialog is not None:
            raise ValueError('Close Media Studio before starting another game.')
        dialog = MediaStudio(self, game, playing=variant)
        self.dialog = dialog
        try:
            return (dialog.exec() == QDialog.DialogCode.Accepted and dialog.confirmed
                    and not dialog.stale and dialog.picker.matches_launch(game, variant))
        finally:
            self.dialog = None
            dialog.deleteLater()


class MediaStudio(QDialog):
    """Save one explicit choice at a time. Closing a preview cannot trigger Play."""

    def __init__(self, hub, game=None, *, platform='', section='', playing=None, reference=''):
        super().__init__(hub.owner)
        self.setWindowTitle('Media Studio')
        self.setObjectName('MediaStudio')
        self.hub, self.playing, self.card = hub, playing, game
        self.stale = self.confirmed = False
        self.panel = None
        self.assets = {}
        self.previews = {section: reference} if reference else {}
        self.finished_studio = False
        self.picker = TargetPicker(hub.jobs.library.all_games, game, platform, playing)
        if playing is not None:
            self.picker.target()
        self.hub.jobs.library.catalog_changed.connect(self._catalog_changed)
        screen = self.screen().availableGeometry()
        self.resize(min(960, screen.width()-44), min(786, screen.height()-80))
        self.setMinimumSize(640, 450)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(19, 14, 19, 14)
        layout.setSpacing(10)
        self.before = _check('Show before play', 'Open Media Studio after choosing a game file and before '
                             'launching it. This switch is saved immediately for future games.',
                             media_config(hub.preferences.config()).get('show_before_play') is True)
        self.before.clicked.connect(self._preference)
        self.title = _label('Media Studio', 'PakTitle')
        self.title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.sources = _button('Download media…', 'Choose a source, systems and media types. '
                               'Download only your selection.', self.open_sources, True)
        self.sources.setVisible(playing is None)
        _row(layout, self.title, self.sources, self.before)
        self.message = _label('', 'PakNotice')
        self.message.hide()
        layout.addWidget(self.message)
        layout.addWidget(self.picker)
        self.context = _label('', 'PakKicker')
        layout.addWidget(self.context)
        self.body = QHBoxLayout()
        self.body.setSpacing(17)
        layout.addLayout(self.body, 1)
        self.nav = QListWidget()
        self.nav.setObjectName('StudioSections')
        self.nav.setAccessibleName('Kind of media')
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setMinimumWidth(116)
        self.nav.setFixedWidth(max(134, max(self.nav.fontMetrics().horizontalAdvance(t[0])
                                            for t in SECTIONS.values()) + 53))
        self.nav.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
        self.sections = [key for key in SECTIONS if hub.media.has_retroarch or key not in ('overlay', 'shader')]
        for key in self.sections:
            label, tip, _ = SECTIONS[key]
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(tip)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, tip)
            self.nav.addItem(item)
        self.body.addWidget(self.nav)
        self.more = _button('Get media…', 'Browse optional downloads. Nothing is downloaded just by opening this.',
                            self.browse)
        self.more.setVisible(playing is None)
        self.emumovies = _button('EmuMovies…', 'Sign in to choose artwork, static frames or video clips '
                                 'for your selection.', self.open_emumovies)
        foot = _label('Saved choices stay in place. Previews are temporary.', 'LibrarySubtitle')
        self.cancel = _button('Cancel play', 'Go back without starting the game. Saved choices stay in place.',
                              self.reject)
        self.cancel.setVisible(playing is not None)
        self.done_button = _button('Continue to play' if playing is not None else 'Done',
                                   ('Continue with the same game file. Only saved settings are used.' if playing is not None
                                    else 'Return without starting a game. Only saved choices are kept.'), self._finish, True)
        foot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        _row(layout, self.more, self.emumovies, foot, self.cancel, self.done_button)
        self.picker.changed.connect(self._render)
        self.nav.currentRowChanged.connect(self._render)
        if not section:
            section = 'art'
            if self.picker.platform:
                key = self.picker.platform
                direct = selected_backend(hub.preferences.config(), key) == DIRECT
                if key in SYSTEM_BEZELS or (key in DISPLAY_SYSTEMS and direct):
                    section = 'frame'
                elif playing is not None:
                    section = 'overlay'
        self.select(section)
        self.nav.setFocus()

    @property
    def section(self):
        return self.nav.currentItem().data(Qt.ItemDataRole.UserRole)

    def select(self, section):
        self.nav.setCurrentRow(self.sections.index(section) if section in self.sections else 0)

    def _preference(self, enabled):
        try:
            self.hub.preferences.show_studio_before_play(enabled)
        except (OSError, ValueError) as exc:
            self.before.setChecked(not enabled)
            self.message.setText('Could not save this setting. ' + str(exc))
            self.message.show()
        else:
            self.message.hide()

    def _catalog_changed(self):
        if self.finished_studio:
            return
        self.stale = True
        for child in self.findChildren(QDialog):
            if child.isVisible():
                child.reject()
        self.reject()
        self.hub.owner.statusBar().showMessage('The Library changed. Pick the game again to edit media.', 6000)

    def check_active(self, panel):
        if (self.stale or self.finished_studio or self.panel is not panel
                or self.binding != self.picker.binding()):
            raise ValueError('The selection changed. Choose it again.')
        game = self.picker.game
        if game is not None and current_card(self.hub.jobs.library.all_games, game) is not game:
            raise ValueError('The Library changed. Please reopen Media Studio.')

    def _finish(self):
        if self.playing is not None:
            try:
                if not self.picker.matches_launch(self.card, self.playing):
                    raise ValueError('The game file changed. Choose the game again.')
                self.check_active(self.panel)
            except (OSError, ValueError) as exc:
                self.message.setText(str(exc))
                self.message.show()
                self.done_button.setEnabled(False)
                return
        self.confirmed = True
        self.accept()

    def _dispose(self):
        if self.panel is not None:
            if hasattr(self.panel, 'dispose'):
                self.panel.dispose()
            self.body.removeWidget(self.panel)
            self.panel.hide()
            self.panel.deleteLater()
            self.panel = None

    def done(self, result):
        self.finished_studio = True
        self._dispose()
        super().done(result)

    def _render(self):
        if self.stale or self.finished_studio:
            return
        self._dispose()
        key = self.section
        global_setting = key in ('theme', 'sound')
        self.picker.setVisible(not global_setting)
        self.picker.show_file_choice(key in ('frame', 'overlay', 'shader'))
        self.binding = self.picker.binding()
        self.backend = RETROARCH
        try:
            if global_setting:
                self.context.setText('Whole app  ·  All games and systems share this menu setting.')
            else:
                self._describe()
            self.panel = self._editor(key)
        except (OSError, ValueError, RuntimeError) as exc:
            self.panel = Hint('Check this selection', str(exc))
        self.body.addWidget(self.panel, 1)
        self.sources.setToolTip('Choose a game or system border. Reuse local files and download only missing pictures.'
                                if key in ('frame', 'overlay') else
                                'Choose a source, systems and media types. Download only your selection.')
        self.more.setVisible(self.playing is None and key != 'art')
        self.emumovies.setVisible(self.playing is None and key not in ('shader', 'sound'))
        self.more.setText('Included filters…' if key == 'shader' else 'Get media…')
        self.more.setToolTip('View RetroVault’s included TV filters in Media Packs.' if key == 'shader' else
                             'Find more ' + SECTIONS[key][2].lower() + '. You choose what to download.')
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)

    def _describe(self):
        target, key = self.picker, self.section
        if target.key == 'game' and target.game is None:
            text = 'Choose a game above. Nothing is selected yet.'
        elif target.key == 'default':
            text = 'All systems  ·  A game or system choice takes priority.'
        else:
            self.backend = selected_backend(self.hub.preferences.config(), target.platform)
            player = {DIRECT: 'Managed Libretro', RETROARCH: 'RetroArch',
                      SNES9X: 'Snes9x standalone'}.get(self.backend, 'No compatible player')
            if target.key == 'game':
                scope = ('One Library card  ·  All editions' if key in ('art', 'movie') else 'Only this game file')
            else:
                scope = MOVIE_SYSTEMS[target.platform] + '  ·  System setting'
            text = scope if key in ('art', 'movie') else scope + '    /    Player  ·  ' + player
            if key == 'frame' and target.platform in SYSTEM_BEZELS:
                name = BEZEL_SYSTEMS[target.platform]
                text = f'{name}  ·  System bezel' + (' preview' if target.key == 'game' else '')
            elif key == 'frame' and self.backend != DIRECT:
                text += '    /    Frames apply to Managed Libretro only.'
        if (target.game and key in ('frame', 'overlay', 'shader') and len(target.variants) == 1):
            self.context.setToolTip(target.files.currentText())
        else:
            self.context.setToolTip('')
        self.context.setText(text)

    def _editor(self, key):
        target = self.picker
        if key == 'theme':
            return Appearance(self)
        if key == 'sound':
            return Sounds(self)
        if target.key == 'game' and target.game is None:
            if not target.rows:
                return Hint('No games here yet', 'Add a game in the Library or choose another system above.',
                            'Edit system instead', self.to_system)
            return Hint('Which game?', 'Choose a title in the game list. Search by title or filename to narrow it down.')
        if key == 'frame':
            if target.platform not in BEZEL_SYSTEMS:
                note = Hint('Choose a system', 'Try a built-in system bezel or a Managed Libretro frame.')
                if self.playing is None:
                    for name, label in tuple(DISPLAY_SYSTEMS.items())[:4]:
                        note.body.insertWidget(note.body.count()-1, _button('Choose ' + label,
                                               'Show the ' + label + ' frame choices.',
                                               lambda _, value=name: self.to_system(value)))
                return note
            return Frames(self)
        if key in ('overlay', 'shader'):
            return Effects(self, key)
        if key == 'movie':
            if not target.platform:
                return Hint('Choose a system', 'Use a different video folder for each system. '
                            'You can also pick a clip for one game.', 'Choose a system', self.to_system)
            return Clips(self)
        return StudioGallery(self) if target.game is not None else Pictures(self)

    def to_system(self, key=None):
        with QSignalBlocker(self.picker.scope):
            self.picker.scope.setCurrentIndex(self.picker.scope.findData('system'))
        if key and not self.picker.playing and key != self.picker.system.currentData():
            self.picker.system.setCurrentIndex(self.picker.system.findData(key))
        else:
            self._render()

    def preview_frame(self, path):
        self.select('frame')
        if isinstance(self.panel, Frames):
            self.panel.preview_file(path)

    def open_sources(self):
        if self.playing is None and not self.stale:
            focus = None
            if self.picker.game is not None and self.picker.platform in DISPLAY_SYSTEMS:
                try:
                    self.check_active(self.panel)
                    focus = self.picker.game, self.picker.target()
                except (OSError, ValueError):
                    if self.section in ('frame', 'overlay'):
                        self.message.setText('Choose the game file again before downloading a border.')
                        self.message.show()
                        return
            dialog = self.hub.downloads.open_sources(self.picker.platform, self.section, focus=focus)
            if dialog is not None:
                dialog.finished.connect(self._sources_closed)

    def _sources_closed(self):
        if self.stale or self.finished_studio:
            return
        dialog = self.sender()
        available = {k for system, k in dialog.ready if system == self.picker.platform}
        if {'overlay', 'game_overlay'} & dialog.added:
            self.assets.pop('overlay', None)
        relevant = {'theme': {'palettes'}, 'sound': {'effects'}, 'frame': {'console', 'game'},
                    'overlay': {'overlay', 'game_overlay'},
                    'movie': {'video'}}.get(self.section, set())
        if relevant.intersection(dialog.added | available):
            self._render()
            if isinstance(self.panel, Frames):
                mode = ('game' if 'game' in available and self.panel.installed else
                        'day' if 'console' in available else '')
                if mode and (index := self.panel.mode.findData(mode)) >= 0:
                    self.panel.mode.setCurrentIndex(index)
            elif self.section == 'overlay' and isinstance(self.panel, Effects):
                self.panel.preview_download(available)

    def open_emumovies(self):
        if self.playing is not None:
            return
        try:
            self.check_active(self.panel)
            system, game = self.picker.platform, self.picker.game
            edition = self.picker.target() if game and self.section == 'frame' else None
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            self.message.show()
            return
        group = SECTIONS[self.section][2]
        self.reject()
        self.hub.downloads.open_emumovies(group, game, edition, system)

    def browse(self):
        if self.playing is not None:
            return
        key, game, system = self.section, self.picker.game, self.picker.platform
        if isinstance(self.panel, StudioGallery):
            self.panel.online.click()
            return
        if key == 'art' and isinstance(self.panel, Pictures) and self.panel.look.isEnabled():
            self.panel.open_artwork()
            return
        try:
            self.check_active(self.panel)
            file = self.picker.target() if isinstance(self.panel, Frames) and game is not None else None
        except (OSError, ValueError) as exc:
            self.message.setText(str(exc))
            self.message.show()
            return
        self.reject()
        if key == 'shader':
            page = self.hub.media
            self.hub.owner.pages.show_page('RetroVault Visuals')
            page.show_included(kind='shader')
            return
        self.hub.downloads.show_section(SECTIONS[key][2], active=game if file else None,
                                        file=file, platform=system)
