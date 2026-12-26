from ui.library.discovery_jobs import DiscoveryJobs
from ui.library.artwork_jobs import ArtworkJobs
from ui.pages.artwork import ArtworkDialog
from ui.pages.media_downloads import MediaDownloads
from ui.library.quick_find import QuickFind
from ui.library.widgets.media_studio import MediaStudioHub
from config.library_preferences import LibraryPreferences
from services.emulators.session import EmulatorSession
from controllers.game_launch_controller import GameLaunchController
from config.paths import RVDB_BUNDLE
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QEvent

from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
)

from ui.sidebar import Sidebar
from ui.navigation.workspaces import Workspaces
from ui.widgets.play_setup import PlaySetup
from ui.widgets.play_guide import PlayGuide

from ui.navigation.page_manager import (
    PageManager
)

from ui.pages.library_page import LibraryPage
from ui.pages.systems_page import SystemsPage
from services.retroarch.system_index import FAMILIES
from ui.pages.playlists_page import PlaylistsPage
from ui.pages.overlays_page import OverlaysPage
from ui.pages.visuals_page import NativeVisualsPage
from ui.pages.media_paks import bind_media
from ui.pages.shaders_page import ShadersPage
from ui.pages.retroarch_page import RetroArchPage
from ui.pages.settings_page import SettingsPage

from controllers.library_controller import (
    LibraryController
)

from services.rvdb import (
    RVDBConsumer,
    RVDBError,
    RVDBService,
)

from services.library.rvdb_resolver import (
    RVDBLibraryResolver,
)

from config import ConfigLoader

from services.retroarch.launcher import (
    RetroArchLauncher,
)
from services.retroarch.discovery import retroarch_executable

from services.presentation.hardware_runtime import (
    HardwareRuntimeOrchestrator,
)

from services.presentation.hardware_state import (
    HardwareIndicatorPolicy,
)

from services.presentation.process_lifecycle import (
    ProcessLifecycleAdapter,
)

from services.presentation.indicator_rendering import (
    HardwareIndicatorRenderBridge,
)

from services.presentation import (
    PresentationCompositionFactory,
    PresentationRecommendationManifest,
    PresentationStore,
)


class MainWindow(QMainWindow):

    def _open_artwork_settings(self):
        self.pages.show_page("Settings")
        settings = self.pages.pages["Settings"]
        settings.settings_content.layout().activate()
        settings.artwork_directory_edit.setFocus()
        settings.settings_scroll.ensureWidgetVisible(settings.artwork_directory_edit, 0, 55)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'workspaces'):
            self.workspaces.adapt(event.size().width())

    def shutdown_runtime(self):
        """Stop only this application's owned launch tree and resources."""
        catalog = getattr(self, 'game_catalog', None)
        if catalog is not None and not catalog.shutdown():
            self._close_after_discovery = True
            self.statusBar().showMessage('Closing the game catalog safely…')
            return False
        media = getattr(self, 'media_downloads', None)
        if media is not None and not media.shutdown():
            self._close_after_discovery = True
            self.statusBar().showMessage('Stopping the current media download…')
            return False
        artwork = getattr(self, 'artwork_jobs', None)
        if artwork is not None and not artwork.shutdown():
            self._close_after_discovery = True
            self.statusBar().showMessage('Finishing the current artwork file before closing…')
            return False
        jobs = getattr(self, 'discovery_jobs', None)
        if jobs is not None and not jobs.shutdown():
            self._close_after_discovery = True
            self.statusBar().showMessage('Cancelling Library discovery before closing…')
            return False
        try:
            getattr(self, 'emulator_session', self.retroarch_launcher).shutdown()
            controller = getattr(self, "game_launch_controller", None)
            if controller is not None:
                controller.cleanup_inputs()
        except (OSError, RuntimeError) as exc:
            self.statusBar().showMessage(f"Runtime shutdown incomplete: {exc}")
            return False
        self.process_lifecycle_timer.stop()
        checks = getattr(self, 'play_setup', None)
        if checks is not None:
            checks.cancel()
        manager = getattr(self, 'core_manager', None)
        if manager is not None:
            manager.cancel()
        return True

    def _defer_game_exit(self, source):
        # Ask before shutdown_runtime cancels discovery or starts save finalization.
        # Session logout and mandatory cleanup do not depend on user interaction.
        app = QApplication.instance()
        session = getattr(self, 'emulator_session', None)
        return (isinstance(session, EmulatorSession) and not app.isSavingSession()
                and not app.closingDown() and session.confirm_managed_exit(source, self.close))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Quit and watched is QApplication.instance():
            if self._defer_game_exit('app_quit') or not self.shutdown_runtime():
                event.ignore()
                return True
            return False
        return super().eventFilter(watched, event)

    def closeEvent(self, event):
        if not self._defer_game_exit('library_close') and self.shutdown_runtime():
            event.accept()
        else:
            event.ignore()

    def _poll_process_lifecycle(self):
        try:
            snapshot = self.process_lifecycle.poll()
        except (OSError, RuntimeError) as exc:
            self.statusBar().showMessage(f"Runtime lifecycle error: {exc}")
            return

        self.hardware_indicator_render_frame = (
            self.hardware_indicator_render_bridge.frame_for(
                snapshot
            )
        )

        if (
            self.process_lifecycle.state.name
            == "EXITED"
        ):
            for details in getattr(
                self,
                "_launch_status_details",
                (),
            ):
                details.process_exited()

            snapshot = (
                self.process_lifecycle
                .return_to_idle()
            )

            self.hardware_indicator_render_frame = (
                self.hardware_indicator_render_bridge.frame_for(
                    snapshot
                )
            )

        for details in getattr(
            self,
            "_launch_status_details",
            (),
        ):
            details.sync_process_session()


    def __init__(self, *, managed_libretro=None):

        super().__init__()


        self.setWindowTitle(
            "RetroVault"
        )

        rvdb_consumer = None
        rvdb_service = None
        rvdb_resolver = None

        try:
            rvdb_consumer = RVDBConsumer(
                RVDB_BUNDLE
            )
            rvdb_service = RVDBService(
                rvdb_consumer
            )
            rvdb_resolver = RVDBLibraryResolver(
                rvdb_service
            )
        except RVDBError as exc:
            print(
                f"RVDB unavailable: {exc}"
            )

        controller = LibraryController(
            rvdb_resolver=rvdb_resolver,
            library_enabled=rvdb_resolver is not None,
            load_on_start=False,
        )

        player = retroarch_executable(ConfigLoader().load())
        self.retroarch_launcher = (
            RetroArchLauncher(
                executable=player or 'retroarch',
                presentation_config_provider=ConfigLoader().load
            )
        )

        self.emulator_session = EmulatorSession(self.retroarch_launcher, managed_libretro=managed_libretro)

        self.hardware_runtime = (
            HardwareRuntimeOrchestrator(
                HardwareIndicatorPolicy()
            )
        )

        self.process_lifecycle = (
            ProcessLifecycleAdapter(
                self.hardware_runtime,
                self.emulator_session,
            )
        )

        self.game_launch_controller = GameLaunchController(
            launcher=self.emulator_session, process_lifecycle=self.process_lifecycle)

        self.hardware_indicator_render_bridge = (
            HardwareIndicatorRenderBridge()
        )

        self.hardware_indicator_render_frame = (
            self.hardware_indicator_render_bridge.frame_for(
                self.process_lifecycle.snapshot
            )
        )

        self.process_lifecycle_timer = QTimer(self)
        self.process_lifecycle_timer.setInterval(250)
        self.process_lifecycle_timer.timeout.connect(
            self._poll_process_lifecycle
        )
        self.process_lifecycle_timer.start()

        presentation_store = PresentationStore()

        presentation_composition_factory = (
            PresentationCompositionFactory(
                presentation_store=(
                    presentation_store
                ),
                config_loader=ConfigLoader(),
                recommendation_manifest=(
                    PresentationRecommendationManifest()
                ),
            )
        )


        self.pages = PageManager()


        def bulk_import_completed(
            _result,
        ) -> None:
            systems_page.refresh_page()
            playlists_page.refresh_collections(
                select_name=(
                    playlists_page
                    .selected_collection()
                )
            )

        def library_refresh_completed(
            _games,
        ) -> None:
            systems_page.refresh_page()
            playlists_page.refresh_collections(
                select_name=(
                    playlists_page
                    .selected_collection()
                )
            )

        library_page = LibraryPage(
            controller.get_games(),
            display_preferences=LibraryPreferences.from_config(ConfigLoader().load()),
            rvdb_service=rvdb_service,
            favorite_handler=(
                controller.set_favorite
            ),
            played_handler=(
                controller.record_played
            ),
            recent_provider=(
                controller.recent
            ),
            collection_names_provider=(
                controller.collection_names
            ),
            collection_add_handler=(
                controller.add_to_collection
            ),
            refresh_handler=(
                controller.reload_sources
            ),
            refresh_completed_handler=(
                library_refresh_completed
            ),
            bulk_import_handler=(
                controller.bulk_import
            ),
            bulk_import_completed_handler=(
                bulk_import_completed
            ),
            presentation_resolver_provider=(
                presentation_composition_factory.build_launch
            ),
            presentation_store=(
                presentation_store
            ),
            launcher=self.emulator_session,
            process_lifecycle=self.process_lifecycle,
            launch_controller=self.game_launch_controller,
        )

        self.pages.add_page(
            "Library",
            library_page
        )

        systems_page = SystemsPage(
            rvdb_service,
            families=FAMILIES,
            has_retroarch=bool(player),
            games_provider=(
                controller.get_games
            ),
            recent_provider=(
                controller.recent
            ),
        )

        self.pages.add_page(
            "Systems",
            systems_page
        )

        def add_games():
            self.pages.show_page('Library')
            library_page.toolbar.bulk_import_button.click()

        systems_page.add_games_requested.connect(add_games)
        systems_page.statistics_provider = controller.platform_statistics

        systems_page.collection_names_provider = (
            controller.collection_names
        )
        systems_page.collection_games_provider = (
            controller.collection_games
        )

        def show_system_library(
            platform_id: str,
        ) -> None:
            library_page.set_games(
                controller.get_games()
            )

            if library_page.show_platform(
                platform_id
            ):
                self.pages.show_page(
                    "Library"
                )

        systems_page.library_requested.connect(
            show_system_library
        )

        def show_system_favorites(
            platform_id: str,
        ) -> None:
            library_page.set_games(
                controller.get_games()
            )

            if library_page.show_platform(
                platform_id,
                favorites_only=True,
            ):
                self.pages.show_page(
                    "Library"
                )

        systems_page.library_favorites_requested.connect(
            show_system_favorites
        )

        def show_system_recent(
            platform_id: str,
        ) -> None:
            library_page.set_games(
                controller.get_games()
            )

            if library_page.show_platform(
                platform_id,
                recent_only=True,
            ):
                self.pages.show_page(
                    "Library"
                )

        systems_page.library_recent_requested.connect(
            show_system_recent
        )

        playlists_page = PlaylistsPage(
            controller,
            presentation_store=presentation_store,
            presentation_resolver_provider=presentation_composition_factory.build_launch,
            rvdb_service=rvdb_service,
            launcher=self.emulator_session,
            process_lifecycle=self.process_lifecycle,
            launch_controller=self.game_launch_controller,
        )

        self.pages.add_page(
            "Playlists",
            playlists_page
        )

        self._launch_status_details = (
            library_page.details,
            playlists_page.details,
        )

        def show_system_collections(
            platform_id: str,
        ) -> None:
            if playlists_page.show_platform_collections(
                platform_id
            ):
                self.pages.show_page(
                    "Playlists"
                )

        systems_page.library_collections_requested.connect(
            show_system_collections
        )

        settings_page = SettingsPage()
        if settings_page.has_retroarch:
            overlays_page = OverlaysPage(
                presentation_store=presentation_store,
                current_game_provider=lambda: library_page.details.current_game,
            )
            self.pages.add_page('Overlays', overlays_page)

        self.pages.add_page(
            "RetroVault Visuals",
            NativeVisualsPage(
                has_retroarch=settings_page.has_retroarch,
                presentation_resolver_provider=presentation_composition_factory.build_launch,
                presentation_store=(
                    presentation_store
                ),
                current_game_provider=(
                    lambda: (
                        library_page
                        .details
                        .current_game
                    )
                ),
            )
        )

        if settings_page.has_retroarch:
            shaders_page = ShadersPage(
                presentation_store=presentation_store,
                current_game_provider=lambda: library_page.details.current_game,
            )
            self.pages.add_page('Shaders', shaders_page)
            overlays_page.assets_organized.connect(shaders_page.refresh_shaders)
            settings_page.overlay_directory_saved.connect(overlays_page.set_directory)
            cores = RetroArchPage(rvdb_service)
            self.pages.add_page('RetroArch', cores)
            cores.all_systems.show()
            cores.core_settings.show()
            cores.all_systems.clicked.connect(lambda: self._from_help('systems'))
            cores.core_settings.clicked.connect(lambda: self._from_help('retroarch'))
        media = self.pages.pages["RetroVault Visuals"]
        preferences = bind_media(media, settings_page.settings_service, managed_libretro, self.pages.show_page)
        def browse_creators():
            media.tabs.setCurrentWidget(media.creators)
            self.pages.show_page("RetroVault Visuals")

        def preview_overlay(path):
            bezel = media.bezels
            game = overlays_page._current_game()
            index = bezel.console.findData(getattr(game, 'rvdb_platform_id', ''))
            if index >= 0:
                bezel.console.setCurrentIndex(index)
            bezel.load()
            media.tabs.setCurrentWidget(bezel)
            self.pages.show_page('RetroVault Visuals')
            if bezel.preview_file(path):
                bezel.apply.setFocus()

        galleries = {}
        if settings_page.has_retroarch:
            overlays_page.frame_requested.connect(preview_overlay)
            galleries = {'overlay': (overlays_page, overlays_page._selected_overlay_path),
                         'shader': (shaders_page, shaders_page._selected_shader_path)}
            for gallery, _ in galleries.values():
                gallery.media_button.clicked.connect(browse_creators)
                gallery.media_button.show()
        self.initial_theme = media.themes.saved
        def go_home(page):
            if page == 'RetroVault Visuals':
                media.show_packs()
            self.pages.show_page(page)

        settings_page.appearance_button.clicked.connect(lambda: go_home('RetroVault Visuals'))
        settings_page.appearance_button.show()
        game_origin = 'Library'

        def show_movie_options(game):
            nonlocal game_origin
            game_origin = 'Playlists' if self.pages.currentWidget() is playlists_page else 'Library'
            media.tabs.setCurrentWidget(media.movies)
            self.pages.show_page('RetroVault Visuals')
            media.movies.show_game(game)
        def show_display_options(game):
            nonlocal game_origin
            if not media.bezels.show_game(game):
                return
            game_origin = 'Playlists' if self.pages.currentWidget() is playlists_page else 'Library'
            media.tabs.setCurrentWidget(media.bezels)
            self.pages.show_page('RetroVault Visuals')
            media.bezels.fullscreen.setFocus()

        media.movies.back_requested.connect(lambda: self.pages.show_page(game_origin))
        media.bezels.back_requested.connect(lambda: self.pages.show_page(game_origin))
        for details in self._launch_status_details:
            details.movies_requested.connect(show_movie_options)
            details.display_requested.connect(show_display_options)
            details.artwork_requested.connect(self._open_artwork_settings)
            details.bind_movies(preferences)
            media.movies.folder_changed.connect(details.reload_movie_folders)
        settings_page.set_managed_core_request_handler(
            self.emulator_session.request_managed_core,
            self.emulator_session.managed_libretro_can_request,
        )
        settings_page.set_managed_libretro_status_provider(
            self.emulator_session.managed_libretro_status
        )
        for details in self._launch_status_details:
            details.core_installed.connect(settings_page.refresh_managed_libretro_status)
            settings_page.managed_backend_changed.connect(details.refresh_backend)
            settings_page.play_setup_changed.connect(
                lambda panel=details: panel.refresh_managed_note(settings_page.managed_checks))
        settings_page.library_preferences_previewed.connect(library_page.apply_display_preferences)
        settings_page.library_preferences_applied.connect(library_page.apply_display_preferences)

        def library_sources_changed() -> None:
            if hasattr(self, 'discovery_jobs'):
                self.discovery_jobs.request('refresh')
                settings_page.save_status.setText('Library source saved. Background refresh requested.')
                return
            try:
                games = controller.reload_sources()
            except (
                OSError,
                RuntimeError,
                ValueError,
            ) as exc:
                settings_page.save_status.setText(
                    "Library source saved, but live "
                    f"reload failed: {exc}"
                )
                return

            library_page.set_games(
                games
            )

            systems_page.refresh_page()

            playlists_page.refresh_collections(
                select_name=(
                    playlists_page
                    .selected_collection()
                )
            )

        settings_page.library_sources_changed.connect(
            library_sources_changed
        )

        def artwork_directory_changed(directory):
            if hasattr(self, 'discovery_jobs'):
                self.discovery_jobs.request('refresh')
                return
            library_page.set_games(controller.refresh_artwork(directory))
            playlists_page.refresh_collections(
                select_name=playlists_page.selected_collection())

        settings_page.artwork_directory_saved.connect(artwork_directory_changed)


        self.pages.add_page(
            "Settings",
            settings_page
        )

        if settings_page.config_loader.direct_selection_file is None:
            from ui.pages.core_manager import CoreManagerPage
            self.core_manager = CoreManagerPage(self.emulator_session, settings_page, self.pages.show_page)
            self.pages.add_page('Core Manager', self.core_manager)
            for details in self._launch_status_details:
                details.choose_managed = self.core_manager.choose_for_play
            settings_page.core_manager_button.clicked.connect(lambda: self.pages.show_page('Core Manager'))
            settings_page.core_manager_button.show()


        self.sidebar = Sidebar(go_home)
        self.guide = PlayGuide(self)
        library_page.help_requested.connect(self.guide.show_topic)
        self.guide.navigate.connect(self._from_help)
        self.play_setup = PlaySetup(self, library_page, systems_page, settings_page, self._launch_status_details)
        self.finder = QuickFind(self, library_page)
        self.sidebar.quick.clicked.connect(self.finder.begin)
        # Keep discovery cancellation, saves and the managed exit confirmation
        # on the same path as a window-manager close.
        self.sidebar.exit_requested.connect(self.close)


        self.discovery_jobs = DiscoveryJobs(controller, self)
        library_page.bind_discovery_jobs(self.discovery_jobs)
        self.discovery_jobs.failed.connect(settings_page.save_status.setText)
        self.discovery_jobs.idle.connect(self._discovery_shutdown_ready)
        self.artwork_jobs = ArtworkJobs(self, settings_page.settings_service, library_page, self.discovery_jobs)
        self.artwork_jobs.idle.connect(self._discovery_shutdown_ready)
        self.artwork_jobs.idle.connect(self.finder.artwork_updated)
        from ui.pages.game_catalog import GameCatalogPage
        self.game_catalog = GameCatalogPage(self.pages, library_page, self.artwork_jobs)
        self.pages.add_page('Catalog', self.game_catalog)
        self.game_catalog.idle.connect(self._discovery_shutdown_ready)
        self.discovery_jobs.published.connect(self.game_catalog._changed)
        self.media_downloads = MediaDownloads(self, media, preferences, self.artwork_jobs)
        self.media_downloads.idle.connect(self._discovery_shutdown_ready)
        media.downloads_button.show()
        self.media_studio = MediaStudioHub(self, media, preferences)
        from ui.pages.media_hub import bind_workspace
        bind_workspace(self.media_studio)
        for section, (gallery, selection) in galleries.items():
            gallery.studio_button.clicked.connect(
                lambda _, key=section, current=selection: self.media_studio.open(
                    library_page.details.current_game if not library_page.play_bar.filtered else None,
                    section=key, reference=current()))
            gallery.studio_button.show()
        media.studio_button.show()
        systems_page.studio_button.setProperty('connected', True)
        systems_page.studio_button.clicked.connect(
            lambda: self.media_studio.open(platform=systems_page._platform_key(), section='art')
            if systems_page._platform_key() else None)
        for details in self._launch_status_details:
            details.artwork_jobs = self.artwork_jobs
            details.studio = self.media_studio
            if details.play_bar is not None:
                details.play_bar.sync()
        for button in (library_page.toolbar.artwork_button, media.artwork_button, settings_page.artwork_options_button):
            button.clicked.connect(lambda: ArtworkDialog(self, self.artwork_jobs).open())
            button.show()
        art_button = library_page.toolbar.artwork_button
        self.artwork_jobs.progress.connect(
            lambda current, total: art_button.setText(f'Art {100 * current // max(total, 1)}%'))
        self.artwork_jobs.busy_changed.connect(
            lambda busy: art_button.setText('Art 0%' if busy else 'Artwork…'))
        self.workspaces = Workspaces(self.sidebar, self.pages)
        self.setCentralWidget(self.workspaces)
        self.setMinimumSize(800, 560)
        self.workspaces.help.clicked.connect(self._help)
        self.artwork_jobs.busy_changed.connect(self.workspaces.artwork_label)
        startup_sources = ConfigLoader().load().get('library', {}).get('sources', [])
        if rvdb_resolver is not None and any(source.get('enabled') for source in startup_sources):
            QTimer.singleShot(0, self.artwork_jobs.startup)
        if rvdb_resolver is None or (startup_sources and not any(s.get('enabled') for s in startup_sources)):
            self.pages.show_page("Settings")
            if rvdb_resolver is not None:
                settings_page.jump_to_section(settings_page.section_picker.findText(settings_page.library_group.title()))
        elif not startup_sources:
            library_page.welcome()
            self.pages.show_page('Library')
        if rvdb_resolver is None:
            self.statusBar().showMessage("RVDB unavailable. Install a validated bundle and restart; Library scanning is disabled.")

    def _help(self):
        page = self.pages.currentWidget()
        pages = self.pages.pages
        topic = next((key for name, key in (
            ('Systems', 'systems'), ('Playlists', 'lists'), ('Catalog', 'catalog'), ('Overlays', 'frame'),
            ('Shaders', 'frame'), ('RetroVault Visuals', 'media'),
            ('RetroArch', 'setup'), ('Settings', 'setup'), ('Core Manager', 'cores'),
        ) if pages.get(name) is page), 'play' if pages['Library'].all_games else 'add')
        self.guide.show_topic(topic)

    def _from_help(self, key):
        """Use the ordinary navigation and guarded buttons, with no implicit actions."""
        pages = self.pages.pages
        if key in ('setup', 'folders', 'buttons', 'retroarch'):
            self.pages.show_page('Settings')
            settings = pages['Settings']
            if key == 'retroarch' and not settings.has_retroarch:
                key = 'setup'
            group = {'setup': settings.managed_group, 'folders': settings.library_group,
                     'buttons': settings.controller_settings, 'retroarch': settings.runtime_group}[key]
            settings.jump_to_section(settings.section_picker.findText(group.title()))
        elif key == 'cores' and 'Core Manager' in pages:
            self.pages.show_page('Core Manager')
        elif key == 'studio':
            self.pages.show_page('RetroVault Visuals')
            pages['RetroVault Visuals'].studio_button.click()
        elif key in ('frame', 'media'):
            self.pages.show_page('RetroVault Visuals')
            if key == 'frame':
                media = pages['RetroVault Visuals']
                media.tabs.setCurrentWidget(media.bezels)
            else:
                pages['RetroVault Visuals'].show_packs()
        elif key in ('systems', 'lists', 'catalog'):
            self.pages.show_page({'systems': 'Systems', 'lists': 'Playlists', 'catalog': 'Catalog'}[key])
        else:
            self.pages.show_page('Library')
            library = pages['Library']
            if key == 'add':
                library.toolbar.bulk_import_button.click()
            elif key == 'covers':
                library.toolbar.artwork_button.click()
            elif library.all_games:
                library.toolbar.search.setFocus()
            else:
                library.empty_button.setFocus()

    def _discovery_shutdown_ready(self):
        if getattr(self, '_close_after_discovery', False):
            self._close_after_discovery = False
            self.close()
