from controllers.game_launch_controller import GameLaunchController
from services.media_paks import DISPLAY_SYSTEMS, MOVIE_SYSTEMS, display_editions, find_movie, movie_folder
from ui.widgets.play_setup import SetupNotice
from services.emulators.play_setup import availability_message, managed_issue
from ui.widgets.media_preview import MoviePreview
from ui.library.widgets.game_card import CoverLabel, CoverPreview, short_system
from services.emulators.models import DIRECT, RETROARCH, SNES9X, STANDALONE_NOTICE, UNAVAILABLE, selected_backend
from services.emulators.models import selected_route
from services.libretro_runtime.core_profiles import profile_for_route
from services.emulators.core_manager import display_name
from services.presentation.hardware_state import HardwareRuntimeState
from PyQt6.QtWidgets import (
    QWidget,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QInputDialog,
    QMessageBox,
    QVBoxLayout,
    QHBoxLayout,
    QTextEdit,
)

from PyQt6.QtGui import QPainter

from PyQt6.QtCore import Qt, pyqtSignal

from pathlib import Path




from services.retroarch.archive_variant import ArchiveVariantFormatter
from ui.library.widgets.game_edition_launcher import GameEditionLauncher
from ui.library.widgets.cheat_studio import CheatStudio

from services.rvdb import RVDBError
from ui.library.widgets.presentation_studio import PresentationStudio


_MANAGED_SAVE_NOTE = 'In-game saves are separate for each player. Save states are available while playing.'


class _GameDetailsScrollContent(QWidget):

    def minimumSizeHint(
        self
    ):
        hint = super().minimumSizeHint()

        hint.setWidth(
            0
        )

        return hint


class _BarText(QLabel):
    def __init__(self, role):
        super().__init__()
        self.setObjectName(role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def display(self, text):
        if self.text() != text:
            self.setText(text)
            self.setToolTip(text)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter,
                             self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()))


class _PlayBar(QFrame):
    """Present the existing actions. Launch, state and exit handling stay in GameDetails."""

    def __init__(self, details):
        super().__init__()
        self.setObjectName("PlayBar")
        self.details = details
        self.filtered = False
        self._running = False
        column = QVBoxLayout(self)
        column.setContentsMargins(15, 11, 12, 11)
        self.notice = SetupNotice()
        column.addWidget(self.notice)
        row = QHBoxLayout()
        column.addLayout(row)
        row.setSpacing(8)
        labels = QVBoxLayout()
        labels.setSpacing(3)
        self.title = _BarText("PlayingTitle")
        self.hint = _BarText("PlayingHint")
        labels.addWidget(self.title)
        labels.addWidget(self.hint)
        row.addLayout(labels, 1)
        self.media = QPushButton('Media…')
        self.media.setObjectName('GameMediaAction')
        self.media.setAccessibleName('Media Studio')
        self.media.setToolTip('Change this game’s covers, video, frame and other media in Media Studio.')
        self.media.clicked.connect(self._open_studio)
        row.addWidget(self.media)
        self.info = QPushButton("Game info")
        self.info.setObjectName("GameInfoAction")
        self.info.setToolTip("Show artwork, movie, description, favorites and game settings.")
        self.info.setCheckable(True)
        self.info.toggled.connect(self._show_info)
        row.addWidget(self.info)
        for button in (details.save_button, details.stop_button, details.launch_button):
            row.addWidget(button)
        details.setMinimumWidth(320)
        details.setMaximumWidth(410)
        details.hide()
        self.sync()

    def _open_studio(self):
        studio = getattr(self.details, 'studio', None)
        if studio and not self._running and not self.filtered and self.details.current_game is not None:
            studio.open(self.details.current_game)

    def _show_info(self, visible):
        self.info.setText("Close info" if visible else "Game info")
        self.details.setVisible(visible)
        if visible:
            self.details.refresh_movie()

    def open_info(self):
        if self.info.isEnabled():
            self.info.setChecked(True)

    def sync(self, running=None):
        if running is not None:
            self._running = running
        details = self.details
        game = details.current_game
        active = game is not None and not self.filtered
        self.notice.setVisible(active and not self._running and self.notice.issue is not None)
        self.info.setEnabled(active)
        if not active:
            self.info.setChecked(False)
        details.launch_button.setVisible(active and not self._running)
        details.stop_button.setVisible(self._running)
        details.save_button.setVisible(active and (not self._running or details.save_button.isEnabled()))
        self.info.setVisible(active)
        self.media.setVisible(active and not self._running and getattr(details, 'studio', None) is not None)
        if not active:
            if self._running:
                self.title.display("Game in progress")
                self.hint.display("Close the running game before starting another one.")
            elif self.filtered and game is not None:
                self.title.display("Select a game in these results")
                self.hint.display("Your previous selection is outside the current filters.")
            else:
                self.title.display("Choose a game")
                self.hint.display("Select a game, then click Play. Game info shows its cover and options.")
            return
        self.title.display(str(game.name))
        backend = {DIRECT: 'Managed Libretro', RETROARCH: 'RetroArch', SNES9X: 'Snes9x',
                   UNAVAILABLE: 'No compatible player'}.get(
            details._backend, 'Check emulator settings')
        text = details.launch_status.text()
        if text and text != "Ready when you are.":
            self.hint.display(text)
        else:
            self.hint.display("  ·  ".join(filter(None, (short_system(game), str(game.year or ''), backend))))


class GameDetails(QWidget):
    selection_changed = pyqtSignal(object)
    core_installed = pyqtSignal()
    choose_managed = None
    movies_requested = pyqtSignal(object)
    display_requested = pyqtSignal(object)
    artwork_requested = pyqtSignal()
    play_bar = None

    def create_play_bar(self):
        if self.play_bar is None:
            self.play_bar = _PlayBar(self)
            # The narrow inspector puts everyday actions first. Keep the
            # complete RVDB record available without repeating it up front.
            self.summary = QLabel()
            self.summary.setObjectName('LibraryInspectorSummary')
            self.summary.setWordWrap(True)
            self.summary.setTextFormat(Qt.TextFormat.PlainText)
            self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.expand_profile = QPushButton()
            self.expand_profile.setCheckable(True)
            self.expand_profile.setToolTip('Show game information, the emulator and the original RVDB details.')
            self.expand_profile.toggled.connect(self._show_profile)
            self._show_profile(False)
            self.display_button = QPushButton('Full screen and bezels…')
            self.display_button.clicked.connect(self._open_display)
            self.display_button.hide()
            self.art_button = QPushButton('Artwork…')
            self.art_button.setToolTip('View covers, rotate the box, add a picture or refresh artwork for this game.')
            self.art_button.clicked.connect(self._open_artwork)
            media = QWidget()
            row = QHBoxLayout(media)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(self.art_button)
            row.addWidget(self.movie_options)
            for i, control in enumerate((self.summary, self.display_button, self.favorite_button, self.collection_button,
                                         media, self.expand_profile), start=1):
                self._info_layout.insertWidget(i, control)
        return self.play_bar

    def _show_profile(self, show):
        self.expand_profile.setText('Hide full profile' if show else 'Show full profile')
        self.metadata.setVisible(show)
        self.description.setVisible(show)


    def __init__(
        self,
        rvdb_service=None,
        favorite_handler=None,
        played_handler=None,
        collection_names_provider=None,
        collection_add_handler=None,
        presentation_resolver_provider=None,
        presentation_store=None,
        launcher=None,
        process_lifecycle=None,
        archive_runtime=None,
        cheat_service=None,
        launch_controller=None,
    ):

        super().__init__()

        self.setObjectName(
            "LibraryGameDetails"
        )


        self.current_game = None

        self.rvdb_service = (
            rvdb_service
        )

        self.favorite_handler = (
            favorite_handler
        )

        self.played_handler = (
            played_handler
        )

        self.collection_names_provider = (
            collection_names_provider
        )

        self.collection_add_handler = (
            collection_add_handler
        )

        self.presentation_resolver_provider = (
            presentation_resolver_provider
        )

        self.presentation_store = (
            presentation_store
        )


        self.launch_controller = launch_controller or GameLaunchController(
            launcher=launcher, process_lifecycle=process_lifecycle,
            archive_runtime=archive_runtime, cheat_service=cheat_service)
        for name in ('config', 'core_resolver', 'launcher', 'process_lifecycle',
                     'archive_runtime', 'cheat_service', 'diagnostics'):
            setattr(self, name, getattr(self.launch_controller, name))

        outer = QVBoxLayout(
            self
        )

        outer.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        outer.setSpacing(
            0
        )

        self.details_scroll = QScrollArea(
            self
        )

        self.details_scroll.setObjectName(
            "LibraryGameDetailsScroll"
        )

        self.details_scroll.setWidgetResizable(
            True
        )

        self.details_scroll.setFrameShape(
            QScrollArea.Shape.NoFrame
        )

        self.details_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.details_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.details_content = _GameDetailsScrollContent()

        self.details_content.setObjectName(
            "LibraryGameDetailsContent"
        )

        self.details_content.setMinimumWidth(
            0
        )

        self.details_content.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )

        main = QVBoxLayout(
            self.details_content
        )


        top = QVBoxLayout()

        top.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        top.setSpacing(
            10
        )



        self.cover = CoverLabel("🎮")
        self.cover.setObjectName(
            "LibraryDetailsCover"
        )


        self.cover.setMinimumHeight(
            220
        )

        self.cover.setMaximumHeight(
            300
        )

        self.cover.setMinimumWidth(
            0
        )

        self.cover.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Preferred,
        )


        self.cover.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )


        top.addWidget(
            self.cover
        )



        info = QVBoxLayout()
        self._info_layout = info


        self.title = QLabel(
            "Select a game"
        )

        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setObjectName(
            "LibraryDetailsTitle"
        )

        self.title.setWordWrap(
            True
        )

        self.title.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )


        self.metadata = QLabel()
        self.metadata.setTextFormat(Qt.TextFormat.PlainText)

        self.metadata.setObjectName(
            "LibraryDetailsMetadata"
        )

        self.metadata.setWordWrap(
            True
        )

        self.metadata.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )


        self.description = QTextEdit()

        self.description.setObjectName(
            "LibraryDetailsDescription"
        )


        self.description.setReadOnly(
            True
        )


        info.addWidget(
            self.title
        )


        info.addWidget(
            self.metadata
        )


        info.addWidget(
            self.description
        )


        top.addLayout(
            info
        )

        top.setStretch(
            0,
            0,
        )

        top.setStretch(
            1,
            0,
        )


        main.addLayout(
            top
        )



        self._movie_preferences = None
        self._movie = None
        self._movie_config = {}
        self.movie_button = QPushButton("Watch preview")
        self.movie_button.setObjectName("LibraryWatchMovie")
        self.movie_button.clicked.connect(self._watch_movie)
        self.movie_button.hide()
        main.insertWidget(0, self.movie_button)
        self.movie_options = QPushButton('Movie options…', self)
        self.movie_options.setToolTip('Link one gameplay clip or a folder of short videos. Nothing downloads automatically.')
        self.movie_options.clicked.connect(self._open_movies)
        self.movie_options.hide()
        self.movie_message = QLabel()
        self.movie_message.setTextFormat(Qt.TextFormat.PlainText)
        self.movie_message.setWordWrap(True)
        self.movie_message.hide()
        main.insertWidget(1, self.movie_message)

        self.profile = QLabel(
            "Launch Profile"
        )

        self.profile.setObjectName(
            "LibraryLaunchProfile"
        )


        main.addWidget(
            self.profile
        )

        self.backend_note = QLabel()
        self.backend_note.setTextFormat(Qt.TextFormat.PlainText)
        self.backend_note.setWordWrap(True)
        self.backend_note.hide()
        main.addWidget(self.backend_note)



        self.favorite_button = QPushButton(
            "☆ Add to Favorites"
        )

        self.favorite_button.setObjectName(
            "LibraryFavoriteAction"
        )

        self.favorite_button.setEnabled(
            False
        )

        self.favorite_button.clicked.connect(
            self.toggle_favorite
        )

        main.addWidget(
            self.favorite_button
        )


        self.collection_button = QPushButton(
            "＋ Add to Collection"
        )

        self.collection_button.setObjectName(
            "LibraryCollectionAction"
        )

        self.collection_button.setEnabled(
            False
        )

        self.collection_button.clicked.connect(
            self.add_to_collection
        )

        main.addWidget(
            self.collection_button
        )


        self.launch_button = QPushButton(
            "▶ Play"
        )

        self.launch_button.setObjectName(
            "LibraryLaunchAction"
        )

        self.launch_button.setEnabled(
            False
        )


        self.launch_button.clicked.connect(
            self.launch_game
        )


        main.addWidget(
            self.launch_button
        )


        self.stop_button = QPushButton(
            "■ Stop Game"
        )

        self.stop_button.setObjectName(
            "LibraryStopAction"
        )

        self.stop_button.setEnabled(
            False
        )

        self.stop_button.clicked.connect(
            self.stop_game
        )

        main.addWidget(
            self.stop_button
        )

        self.save_button = QPushButton('Saves and recovery…')
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.manage_saves)
        main.addWidget(self.save_button)


        self._launch_session_active = False
        self._managed_launch = False
        self._backend = RETROARCH
        self._stopping_owner = None
        self._follow_session = True
        self._metadata_tail = []

        self.launch_status = QLabel(
            "Ready when you are."
        )

        self.launch_status.setObjectName(
            "LibraryLaunchStatus"
        )

        self.launch_status.setTextFormat(Qt.TextFormat.PlainText)
        self.launch_status.setWordWrap(
            True
        )

        main.addWidget(
            self.launch_status
        )



        self.presentation_studio = PresentationStudio(
            presentation_store=(
                self.presentation_store
            ),
            presentation_resolver_provider=(
                self.presentation_resolver_provider
            ),
            parent=self,
        )

        main.addWidget(
            self.presentation_studio
        )

        main.addStretch(
            1
        )

        self.details_scroll.setWidget(
            self.details_content
        )

        outer.addWidget(
            self.details_scroll
        )



    def _reset_details_scroll_position(
        self
    ):
        """
        Start a newly-selected Game Details context at the top.

        The inspector is intentionally vertically scrollable.
        Scroll position belongs to the current inspection
        context and must not leak into the next selected game
        or the empty-selection state.
        """

        bar = (
            self.details_scroll
            .verticalScrollBar()
        )

        bar.setValue(
            bar.minimum()
        )


    def show_game(
        self,
        game
    ):


        selection_changed = (
            self.current_game is not game
        )

        self.current_game = game
        if self.play_bar is not None:
            if selection_changed:
                self.expand_profile.setChecked(False)
            facts = '  ·  '.join(filter(None, (
                short_system(game), str(game.year or ''), str(getattr(game, 'genre', '') or '').strip()
            )))
            story = ' '.join(str(getattr(game, 'description', '') or '').split())
            if len(story) > 200:
                story = story[:200].rsplit(' ', 1)[0] + '…'
            self.summary.setText(facts + ('\n\n' + story if story else ''))
        self.refresh_movie()

        if selection_changed:
            self._launch_session_active = False
            self._managed_launch = False
            self._follow_session = True

        self._refresh_favorite_button()
        self._refresh_collection_button()
        self._refresh_cover()


        self.title.setText(
            game.name
        )


        self._metadata_tail = []

        rvdb_platform_id = getattr(
            game,
            "rvdb_platform_id",
            None,
        )

        rvdb_platform = None

        if (
            rvdb_platform_id
            and self.rvdb_service is not None
        ):
            try:
                view = (
                    self.rvdb_service
                    .platform_view(
                        rvdb_platform_id
                    )
                )
            except RVDBError:
                view = None

            if view is not None:
                rvdb_platform = (
                    view.platform
                )

        if rvdb_platform is not None:
            canonical_name = (
                rvdb_platform.name
                or rvdb_platform_id
            )

            self._metadata_tail.extend(
                [
                    "",
                    "RVDB Platform:",
                    canonical_name,
                    (
                        "RVDB ID: "
                        f"{rvdb_platform_id}"
                    ),
                ]
            )

            release_year = (
                rvdb_platform.release_year
            )

            if release_year not in (
                None,
                "",
            ):
                self._metadata_tail.append(
                    "Platform Release: "
                    f"{release_year}"
                )

        profile_lines = [
            game.name,
            "",
            "RetroVault Game Profile",
        ]

        rvdb_game_id = getattr(
            game,
            "rvdb_game_id",
            "",
        )

        if (
            isinstance(
                rvdb_game_id,
                str,
            )
            and rvdb_game_id.strip()
        ):
            canonical_game = None

            if self.rvdb_service is not None:
                try:
                    canonical_game = (
                        self.rvdb_service.game(
                            rvdb_game_id.strip()
                        )
                    )
                except RVDBError:
                    canonical_game = None

            profile_lines.extend(
                [
                    "",
                    "RVDB Game:",
                ]
            )

            if canonical_game is not None:
                profile_lines.append(
                    canonical_game.name
                )

            profile_lines.append(
                f"RVDB ID: {rvdb_game_id.strip()}"
            )

        profile_metadata = []

        year = getattr(
            game,
            "year",
            None,
        )

        if year not in (
            None,
            "",
            0,
        ):
            profile_metadata.append(
                f"Release Year: {year}"
            )

        genre = getattr(
            game,
            "genre",
            "",
        )

        if (
            isinstance(
                genre,
                str,
            )
            and genre.strip()
        ):
            profile_metadata.append(
                f"Genre: {genre.strip()}"
            )

        developer = getattr(
            game,
            "developer",
            "",
        )

        if (
            isinstance(
                developer,
                str,
            )
            and developer.strip()
        ):
            profile_metadata.append(
                "Developer: "
                f"{developer.strip()}"
            )

        publisher = getattr(
            game,
            "publisher",
            "",
        )

        if (
            isinstance(
                publisher,
                str,
            )
            and publisher.strip()
        ):
            profile_metadata.append(
                "Publisher: "
                f"{publisher.strip()}"
            )

        if profile_metadata:
            profile_lines.extend(
                [
                    "",
                    *profile_metadata,
                ]
            )

        description = getattr(
            game,
            "description",
            "",
        )

        if (
            isinstance(
                description,
                str,
            )
            and description.strip()
        ):
            profile_lines.extend(
                [
                    "",
                    description.strip(),
                ]
            )

        self.description.setPlainText(
            "\n".join(
                profile_lines
            )
        )

        self.refresh_backend()

        self._reset_details_scroll_position()
        self.selection_changed.emit(game)

    def refresh_backend(self):
        """Refresh the selection after a settings change without disturbing the session."""
        game = self.current_game
        from services.emulators.play_setup import target
        from services.library.media_sets import media_for
        platform, _ = target(game)
        media = media_for(game)
        note = ''
        try:
            config = self.launch_controller.config_loader.load() if game is not None else {}
            self._backend = selected_backend(config, platform)
            self._direct_route = selected_route(config, platform) if self._backend == DIRECT else None
        except (OSError, ValueError) as exc:
            self._backend = None
            note = f'Unable to read emulator settings. {exc}'

        direct = self._backend == DIRECT
        if self.play_bar is not None:
            self.display_button.setVisible(direct and platform in DISPLAY_SYSTEMS and bool(self.receivers(self.display_requested)))
            identified = direct and bool(display_editions(game))
            self.display_button.setEnabled(identified)
            self.display_button.setToolTip(
                'Choose how to show this game and add a frame in Media → Bezels.' if identified else
                'Refresh the Library to identify the game file before changing its display.')
        core = getattr(game, 'core', '')
        if direct:
            profile = profile_for_route(self._direct_route)
            core = display_name(profile)
            self.launch_button.setText('▶ Play · Managed Libretro')
            self.launch_button.setToolTip(
                f'Play with {core} in Managed Libretro. If needed, Play installs the verified core once.')
            note = self._direct_guidance(profile)
        elif self._backend == SNES9X:
            self.launch_button.setText('▶ Play · Snes9x')
            self.launch_button.setToolTip(STANDALONE_NOTICE)
        elif self._backend == UNAVAILABLE:
            note = 'No compatible player for this system. Check Core Manager for supported systems.'
            self.launch_button.setText('▶ Play')
            self.launch_button.setToolTip(note)
        else:
            self.launch_button.setText('▶ Play')
            if media and self._backend == RETROARCH:
                if media.problem:
                    note = media.problem
                elif media.missing:
                    note = 'Missing from this set · ' + ', '.join(media.missing)
                elif not media.system:
                    note = 'Choose Play to select the system for these files.'
                elif media.multiple:
                    note = (f'{media.label} · Opens together. If asked to swap, open '
                            'Quick Menu → Disc Control. Eject, choose the next disk and insert it.')
                else:
                    note = 'Open this game with the compatible disc player.'
            self.launch_button.setToolTip(
                (note or 'Play with RetroArch') +
                '\nIf the recommended core is missing and available to download, Play installs it once.')

        if game is not None:
            lines = [f'System: {game.platform}', f'Core: {core}']
            self.metadata.setText('\n'.join(lines + self._metadata_tail))
        self.profile.setText('Managed Libretro' if direct else 'Launch Profile')
        self.backend_note.setText(note)
        self.backend_note.setVisible(bool(note))
        # Presentation Studio describes the RetroArch stack. Keep those settings intact.
        self.presentation_studio.setVisible(self._backend == RETROARCH)
        self.presentation_studio.set_game(game if self._backend == RETROARCH else None)
        self._refresh_launch_button()

    def refresh_managed_note(self, checks):
        """Reflect a fresh Settings check without probing the selected core again."""
        platform = getattr(self.current_game, 'rvdb_platform_id', '')
        if self._backend == DIRECT and platform in checks:
            note = self._direct_guidance(profile_for_route(self._direct_route), checks[platform])
            self.backend_note.setText(note)
            self.backend_note.setVisible(bool(note))

    def _direct_guidance(self, profile, result=None):
        if self._managed_running(selected=True):
            return _MANAGED_SAVE_NOTE
        variants = GameEditionLauncher.variants_for_game(self.current_game)
        suffixes = {Path(str(v.get('rom') or '')).suffix.lower() for v in variants
                    if isinstance(v, dict) and v.get('local_file_id')}
        archived = '.7z' in suffixes and getattr(self.launcher, 'managed_archives', False) is True
        if not archived and suffixes.isdisjoint(profile.content_suffixes):
            formats = ', '.join(sorted(profile.content_suffixes))
            return f'Add a loose cartridge file ({formats}) to the Library for direct play.'

        status = getattr(self.launcher, 'managed_libretro_status', None)
        if result is None and callable(status):
            try:
                result = status(self._direct_route)
            except (OSError, RuntimeError, ValueError) as exc:
                result = (False, str(exc))
        if isinstance(result, tuple) and len(result) == 2 and result[0] is False:
            message = availability_message(str(result[1]))
            if message.lower().startswith('import the verified local core'):
                return managed_issue(self._direct_route, *result).help
            return message if 'settings' in message.lower() else f'{message} Check Managed Libretro in Settings.'
        if archived:
            return 'Choose a version if prompted. Each archived version has its own saves.'
        return _MANAGED_SAVE_NOTE

    def _open_display(self):
        if self._backend == DIRECT and display_editions(self.current_game):
            self.display_requested.emit(self.current_game)

    def _open_artwork(self):
        if self.current_game is None:
            return
        try:
            config = self.launch_controller.config_loader.load()
            folder = config.get('paths', {}).get('artwork', {}).get('directory', '')
        except (OSError, ValueError):
            folder = ''
        preview = CoverPreview(self, self.current_game, folder)
        preview.settings.setVisible(bool(self.receivers(self.artwork_requested)))
        preview.settings_requested.connect(self.artwork_requested)
        preview.open()

    def _open_movies(self):
        if getattr(self.current_game, 'rvdb_platform_id', None) in MOVIE_SYSTEMS:
            self.movies_requested.emit(self.current_game)

    def bind_movies(self, preferences):
        self._movie_preferences = preferences
        self.reload_movie_folders()

    def reload_movie_folders(self):
        try:
            self._movie_config = self._movie_preferences.config()
        except (OSError, ValueError):
            self._movie_config = {}
        self.refresh_movie()

    def refresh_movie(self):
        self._movie = None
        self.movie_button.hide()
        self.movie_options.hide()
        self.movie_message.hide()
        if (self.current_game is None or self._movie_preferences is None or self.play_bar is None
                or not self.play_bar.info.isChecked()
                or getattr(self.current_game, 'rvdb_platform_id', '') not in MOVIE_SYSTEMS):
            return
        self.movie_options.show()
        try:
            config = self._movie_config
            self._movie = find_movie(config, self.current_game)
        except (OSError, ValueError) as exc:
            self.movie_message.setText(f'Movie unavailable. {exc}')
            self.movie_message.show()
            return
        if self._movie is not None:
            self.movie_button.setToolTip(f'Play {self._movie.path.name} from this computer. No download.')
            self.movie_button.show()
        else:
            if not movie_folder(config, self.current_game.rvdb_platform_id):
                return
            self.movie_message.setText('No matching clip. Use Movie options to link one.')
            self.movie_message.show()

    def _watch_movie(self):
        if self._movie is None or self.current_game is None:
            return
        try:
            MoviePreview(self, self.current_game.name, self._movie).play()
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            self.movie_message.setText(f'Movie unavailable. {exc}')
            self.movie_message.show()

    def _refresh_cover(self):
        self.cover.show_cover(self.current_game)

    def _refresh_favorite_button(self):

        if self.current_game is None:

            self.favorite_button.setEnabled(
                False
            )

            self.favorite_button.setText(
                "☆ Add to Favorites"
            )

            return


        self.favorite_button.setEnabled(
            True
        )


        if getattr(
            self.current_game,
            "favorite",
            False,
        ):

            self.favorite_button.setText(
                "★ Remove from Favorites"
            )

        else:

            self.favorite_button.setText(
                "☆ Add to Favorites"
            )


    def toggle_favorite(self):

        if self.current_game is None:
            return


        favorite = not bool(
            getattr(
                self.current_game,
                "favorite",
                False,
            )
        )


        try:

            if self.favorite_handler is not None:

                self.favorite_handler(
                    self.current_game,
                    favorite,
                )

            else:

                self.current_game.favorite = (
                    favorite
                )

        except (
            OSError,
            ValueError,
        ) as exc:

            QMessageBox.warning(
                self,
                "Favorite Update Failed",
                "RetroVault could not update "
                "this game's Favorite status.\n\n"
                f"{exc}",
            )

            return


        self._refresh_favorite_button()


    def _select_archive_member(
        self,
        rom,
        *,
        members=None,
    ):
        """
        Return the archive member selected for this launch.

        A single playable member launches directly. Multi-member
        archives expose every playable variant, with RetroVault's
        preferred member preselected. Cancelling the selector aborts
        the launch without changing durable Library identity.
        """
        if members is None:
            members = self.archive_runtime.playable_members(rom)

        if not members:
            return ""

        if len(members) == 1:
            return members[0]

        preferred = (
            self.archive_runtime
            .preferred_from_members(
                rom,
                members,
            )
        )

        default_index = 0

        if preferred in members:
            default_index = members.index(
                preferred
            )

        variants = [
            ArchiveVariantFormatter.describe(
                member,
                preferred=(
                    member == preferred
                ),
            )
            for member in members
        ]

        labels = []
        label_counts = {}
        used = set()

        for variant in variants:
            base_label = variant.display_name

            occurrence = (
                label_counts.get(
                    base_label,
                    0,
                )
                + 1
            )

            label = base_label if occurrence == 1 else f"{base_label} [Variant {occurrence}]"
            while label in used:
                occurrence += 1
                label = f"{base_label} [Variant {occurrence}]"
            label_counts[base_label] = occurrence
            used.add(label)
            labels.append(label)

        selected, accepted = (
            QInputDialog.getItem(
                self,
                "Select Game Version",
                "Choose the version to launch:",
                labels,
                default_index,
                False,
            )
        )

        if not accepted:
            return None

        try:
            selected_index = labels.index(
                selected
            )
        except ValueError:
            raise ValueError(
                "Archive variant selector returned "
                "an unknown display value."
            ) from None

        if not (
            0
            <= selected_index
            < len(variants)
        ):
            raise ValueError(
                "Archive variant selector returned "
                "an invalid member index."
            )

        return variants[
            selected_index
        ].member


    def _set_launch_status(
        self,
        message: str,
    ) -> None:
        self._follow_session = False
        self.launch_status.setText(message)
        if self.play_bar is not None:
            self.play_bar.sync()


    def _process_session_running(self) -> bool:
        self.launch_controller.launcher = self.launcher
        return self.launch_controller._process_session_running()


    def sync_process_session(
        self,
    ) -> None:
        """
        Synchronize controls with shared emulator process ownership.

        A details pane owns launch-status text only for the game it
        launched. Launch availability, however, follows the single
        shared emulator process session across every details pane.
        """

        self._refresh_launch_button()


    def process_exited(
        self,
    ) -> None:
        if not self._launch_session_active and self._stopping_owner is None:
            return

        managed = self._managed_launch or self._stopping_owner is not None
        self._launch_session_active = False
        self._managed_launch = False
        self._stopping_owner = None
        error = getattr(self.launcher, 'managed_libretro_error' if managed else 'retroarch_error', '')
        if isinstance(error, str) and error:
            self._set_launch_status(f'Game session ended. {error}' if managed else error)
        else:
            self._set_launch_status('Game session ended.')
        self._refresh_launch_button()


    def stop_game(self):
        if not self._process_session_running():
            return

        managed = self._managed_running()
        if managed and self._stopping():
            return
        confirm = getattr(self.launcher, 'confirm_managed_exit', None)
        if managed and callable(confirm) and confirm('library_stop', self.stop_game) is True:
            return
        owner = getattr(self.launcher, 'active_process', None)
        try:
            self.launch_controller.stop()
        except (OSError, RuntimeError, ValueError) as exc:
            self._set_launch_status(f'Unable to stop game: {exc}')
            return

        if managed:
            self._stopping_owner = owner
        self._set_launch_status("Stopping game...")
        self._refresh_launch_button()

    def _stopping(self):
        return (getattr(self.process_lifecycle, 'state', None) is HardwareRuntimeState.STOP_REQUESTED
                or (self._stopping_owner is not None and self._stopping_owner is self.launcher.active_process))

    def _managed_running(self, *, selected=False):
        running = getattr(self.launcher, 'managed_libretro_running', None)
        if not callable(running):
            return False
        if not selected:
            return running() is True
        if self.current_game is None:
            return False
        editions = {v['local_file_id'] for v in GameEditionLauncher.variants_for_game(self.current_game)
                    if isinstance(v, dict) and isinstance(v.get('local_file_id'), str) and v['local_file_id'].strip()}
        return bool(editions) and running(edition_ids=editions) is True

    def manage_saves(self):
        if self.current_game is None:
            return
        try:
            if self._managed_running():
                if self._stopping() or not self._managed_running(selected=True):
                    raise ValueError('Select the Library game that owns the running managed session.')
                from ui.library.widgets.save_manager import ManagedSaveStates

                dialog = ManagedSaveStates(self.launcher, self)
                dialog.exec()
                dialog.deleteLater()
                return
            if selected_backend(self.launch_controller.config_loader.load(),
                                getattr(self.current_game, 'rvdb_platform_id', '')) == DIRECT:
                raise ValueError('Launch this game with managed Libretro to use its save-state slots.')
            variant = self._select_game_edition()
            if variant is None:
                return
            game = self._launch_target_from_variant(variant)
            from ui.library.widgets.save_manager import SaveManager
            SaveManager(game, self.launch_controller.config_loader, self.launcher, self).exec()
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, 'Save management unavailable', str(exc))

    def _select_game_edition(
        self,
    ):
        """
        Return the physical edition selected for this launch.

        Canonical Library entries with one physical edition launch
        directly. Multi-edition families use RetroVault's grouped
        Game Edition Launcher.

        Cancelling selection aborts only this launch attempt and does
        not alter canonical Library identity.
        """

        if self.current_game is None:
            return None

        return GameEditionLauncher.choose(
            self.current_game,
            self,
        )


    def _launch_target_from_variant(self, variant):
        # Compatibility entry point for callers inspecting an edition before launch.
        self.launch_controller.current_game = self.current_game
        try:
            return self.launch_controller._launch_target_from_variant(variant)
        finally:
            self.launch_controller.current_game = None


    def _select_cheats(
        self,
        launch_game,
        archive_member="",
    ):
        """
        Run Cheat Studio against the exact physical launch target.

        Returning None means the user cancelled the launch.
        Returning an empty list means continue without cheats.
        """

        return CheatStudio.choose(
            game=launch_game,
            archive_member=archive_member,
            cheat_service=self.cheat_service,
            parent=self,
        )


    def _cheat_runtime_file(self, cheats):
        return self.launch_controller._cheat_runtime_file(cheats)


    def _choose_for_play(self):
        # Save management also asks for a physical edition. Only Play can open Media Studio.
        game = self.current_game
        variant = self._select_game_edition()
        studio = getattr(self, 'studio', None)
        if variant is None or self.current_game is not game:
            return None
        if studio is not None and not studio.before_play(game, variant):
            return None
        return variant if self.current_game is game else None

    def _choose_disk_system(self, media):
        from services.emulators.disk_player import choice_labels
        labels = choice_labels(media)
        game = self.current_game
        name, ok = QInputDialog.getItem(
            self, 'Choose a system', 'Several systems use this file type. Which one is this game for?',
            list(labels.values()), 0, False)
        if ok and self.current_game is game:
            return next((key for key, label in labels.items() if label == name), None)
        return None

    def launch_game(self):
        from ui.widgets.core_download import request
        from ui.library.widgets.disk_setup import prepare_disks

        controller = self.launch_controller
        selection = self.current_game

        def guard(check):
            def still_selected():
                if self.current_game is not selection:
                    raise ValueError('The Library selection changed. Choose Play again.')
                check()
            return still_selected

        def acquire(offer, session, check):
            still_selected = guard(check)
            self._set_launch_status(f'Setting up {offer.name} for this game…')
            result = request(self, offer, session, still_selected)
            if result:
                still_selected()
                self.core_installed.emit()
            return result

        def choose(platform, route, config, check):
            return self.choose_managed(self, platform, route, config, guard(check))

        def wait_for_disks(work):
            return prepare_disks(self, work) and self.current_game is selection

        for name in ('config', 'core_resolver', 'launcher', 'process_lifecycle',
                     'archive_runtime', 'cheat_service', 'diagnostics'):
            setattr(controller, name, getattr(self, name))
        self._launch_session_active = controller.launch(
            self.current_game,
            choose_edition=self._choose_for_play,
            choose_archive=self._select_archive_member,
            choose_cheats=self._select_cheats,
            status=self._set_launch_status,
            warning=lambda title, message: QMessageBox.warning(self, title, message),
            played=self.played_handler,
            presentation_provider=self.presentation_resolver_provider,
            acquire_core=acquire,
            choose_managed=choose if self.choose_managed is not None else None,
            choose_disk_system=self._choose_disk_system,
            wait_for_disks=wait_for_disks,
        )
        self._managed_launch = self._launch_session_active and self._managed_running()
        if self._managed_launch:
            self.backend_note.setText(_MANAGED_SAVE_NOTE)
        self._refresh_launch_button()

    def _refresh_collection_button(
        self,
    ):
        enabled = (
            self.current_game is not None
            and bool(
                getattr(
                    self.current_game,
                    "rom",
                    "",
                )
            )
            and self.collection_names_provider
            is not None
            and self.collection_add_handler
            is not None
        )

        self.collection_button.setEnabled(
            enabled
        )


    def add_to_collection(
        self,
    ):
        if (
            self.current_game is None
            or self.collection_names_provider
            is None
            or self.collection_add_handler
            is None
        ):
            return

        names = list(
            self.collection_names_provider()
        )

        if not names:
            QMessageBox.information(
                self,
                "Collections",
                (
                    "Create a collection on the "
                    "Playlists page first."
                ),
            )
            return

        name, accepted = QInputDialog.getItem(
            self,
            "Add to Collection",
            "Collection:",
            names,
            0,
            False,
        )

        if not accepted:
            return

        try:
            self.collection_add_handler(
                name,
                self.current_game,
            )
        except (
            KeyError,
            ValueError,
            OSError,
        ) as exc:
            QMessageBox.warning(
                self,
                "Collections",
                str(exc),
            )
            return

        QMessageBox.information(
            self,
            "Collections",
            (
                f'Added "{self.current_game.name}" '
                f'to "{name}".'
            ),
        )

    def _refresh_launch_button(self):
        process_running = self._process_session_running()
        managed = process_running and self._managed_running()
        owned = managed and self._managed_running(selected=True)
        stopping = managed and self._stopping()
        launch_enabled = (bool(getattr(self.current_game, 'rom', '')) and self._backend not in (None, UNAVAILABLE)
                          and not self._launch_session_active and not process_running)

        self.launch_button.setEnabled(launch_enabled)
        self.stop_button.setEnabled(process_running and not stopping)
        self.stop_button.setText('■ Stop Running Game' if managed and not owned else '■ Stop Game')
        if owned or self._backend == DIRECT:
            self.save_button.setText('Save and load states…')
            self.save_button.setToolTip('Choose a save-state slot for this running edition.'
                                        if owned else 'Launch this game to use save states.')
            self.save_button.setEnabled(owned and not stopping)
        else:
            self.save_button.setText('Saves and recovery…')
            self.save_button.setToolTip('Manage this edition’s saves after quitting the game.')
            self.save_button.setEnabled(launch_enabled)

        if self._follow_session and self.current_game is not None:
            if owned:
                self.launch_status.setText('Playing this game with managed Libretro.')
            elif process_running:
                self.launch_status.setText('Another game session is running.')
            else:
                self.launch_status.setText('Ready when you are.')

        if self.play_bar is not None:
            self.play_bar.sync(process_running)

    def clear_game(
        self,
    ):
        self.current_game = None
        if self.play_bar is not None:
            self.summary.clear()
        self.refresh_movie()
        self._launch_session_active = False
        self._managed_launch = False
        self._metadata_tail = []

        self.title.setText(
            "Select a game"
        )
        self.metadata.clear()
        self.description.clear()
        self.profile.setText(
            "Launch Profile"
        )

        self._set_launch_status(
            "Ready when you are."
        )

        self.cover.clear()
        self.cover.setText(
            "🎮"
        )

        self._refresh_favorite_button()
        self._refresh_collection_button()
        self.refresh_backend()

        self._reset_details_scroll_position()
        self.selection_changed.emit(None)
