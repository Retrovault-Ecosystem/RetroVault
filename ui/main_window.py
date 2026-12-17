from ui.library.discovery_jobs import DiscoveryJobs
from config.library_preferences import LibraryPreferences
from services.emulators.session import EmulatorSession
from controllers.game_launch_controller import GameLaunchController
from config.paths import RVDB_BUNDLE
from PyQt6.QtCore import QTimer
from PyQt6.QtCore import QEvent

from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QHBoxLayout,
)

from ui.sidebar import Sidebar

from ui.navigation.page_manager import (
    PageManager
)

from ui.pages.library_page import LibraryPage
from ui.pages.systems_page import SystemsPage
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


    def shutdown_runtime(self):
        """Stop only this application's owned launch tree and resources."""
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

        self.retroarch_launcher = (
            RetroArchLauncher(
                executable=ConfigLoader().load()["retroarch"]["executable"],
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

        overlays_page = OverlaysPage(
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

        self.pages.add_page(
            "Overlays",
            overlays_page
        )

        self.pages.add_page(
            "RetroVault Visuals",
            NativeVisualsPage(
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

        shaders_page = ShadersPage(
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

        self.pages.add_page(
            "Shaders",
            shaders_page
        )

        overlays_page.assets_organized.connect(
            shaders_page.refresh_shaders
        )

        self.pages.add_page(
            "RetroArch",
            RetroArchPage(
                rvdb_service
            )
        )

        settings_page = SettingsPage()
        media = self.pages.pages["RetroVault Visuals"]
        preferences = bind_media(media, settings_page.settings_service, managed_libretro, self.pages.show_page)
        def browse_creators():
            media.tabs.setCurrentWidget(media.creators)
            self.pages.show_page("RetroVault Visuals")

        for gallery in (overlays_page, shaders_page):
            gallery.media_button.clicked.connect(browse_creators)
            gallery.media_button.show()
        self.initial_theme = media.themes.saved
        settings_page.appearance_button.clicked.connect(lambda: self.pages.show_page("RetroVault Visuals"))
        settings_page.appearance_button.show()
        movie_origin = 'Library'

        def show_movie_options(game):
            nonlocal movie_origin
            movie_origin = 'Playlists' if self.pages.currentWidget() is playlists_page else 'Library'
            media.tabs.setCurrentWidget(media.movies)
            self.pages.show_page('RetroVault Visuals')
            media.movies.show_game(game)

        media.movies.back_requested.connect(lambda: self.pages.show_page(movie_origin))
        for details in self._launch_status_details:
            details.movies_requested.connect(show_movie_options)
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
            settings_page.managed_backend_changed.connect(details.refresh_backend)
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

        settings_page.overlay_directory_saved.connect(
            overlays_page.set_directory
        )

        self.pages.add_page(
            "Settings",
            settings_page
        )


        self.sidebar = Sidebar(self.pages.show_page)
        self.pages.currentChanged.connect(self._sync_navigation)
        # Keep discovery cancellation, saves and the managed exit confirmation
        # on the same path as a window-manager close.
        self.sidebar.exit_requested.connect(self.close)


        container = QWidget()

        layout = QHBoxLayout()

        layout.setContentsMargins(
            0,
            0,
            0,
            0,
        )

        layout.setSpacing(
            0
        )


        layout.addWidget(self.sidebar)

        layout.addWidget(
            self.pages,
            1,
        )


        container.setLayout(
            layout
        )

        self.setCentralWidget(
            container
        )
        self.discovery_jobs = DiscoveryJobs(controller, self)
        library_page.bind_discovery_jobs(self.discovery_jobs)
        self.discovery_jobs.failed.connect(settings_page.save_status.setText)
        self.discovery_jobs.idle.connect(self._discovery_shutdown_ready)
        startup_sources = ConfigLoader().load().get('library', {}).get('sources', [])
        if rvdb_resolver is not None and any(source.get('enabled') for source in startup_sources):
            QTimer.singleShot(0, lambda: self.discovery_jobs.request('startup'))
        if rvdb_resolver is None or not any(source.get('enabled') for source in startup_sources):
            self.pages.show_page("Settings")
        if rvdb_resolver is None:
            self.statusBar().showMessage("RVDB unavailable. Install a validated bundle and restart; Library scanning is disabled.")

    def _sync_navigation(self, index):
        current = self.pages.widget(index)
        for name, page in self.pages.pages.items():
            if page is current:
                self.sidebar.set_active_page(name)
                break

    def _discovery_shutdown_ready(self):
        if getattr(self, '_close_after_discovery', False):
            self._close_after_discovery = False
            self.close()
