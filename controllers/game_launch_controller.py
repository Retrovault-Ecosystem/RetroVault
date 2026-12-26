"""Qt-independent launch workflow; registered adapters retain execution ownership."""
import copy
from pathlib import Path
from config import ConfigLoader
from models.launch_profile import LaunchProfile
from services.library.game_variants import normalize_variant_category
from services.library.media_sets import media_for
from services.presentation.launch_resolver import LaunchPresentationResolver
from services.presentation.hardware_state import HardwareRuntimeState
from services.retroarch import CoreResolver, LaunchDiagnostics, LaunchValidator
from services.retroarch.launcher import RetroArchLauncher
from services.retroarch.discovery import retroarch_executable
from services.retroarch.archive_runtime import ArchiveRuntime
from services.cheats import CheatService
from services.emulators.models import (
    DIRECT, SNES9X, UNAVAILABLE, LibraryDirectRequest, StandaloneRequest, selected_backend, selected_route,
)
from services.emulators.session import EmulatorSession


class GameLaunchController:
    def __init__(self, *, launcher=None, process_lifecycle=None, archive_runtime=None,
                 cheat_service=None, config_loader=None, direct_request=None):
        self.direct_request = direct_request  # in-memory only; never read from settings
        self.config_loader = config_loader or ConfigLoader()
        self.config = self.config_loader.load()
        self.core_resolver = CoreResolver(self.config)
        self.launcher = launcher if launcher is not None else EmulatorSession(RetroArchLauncher(
            executable=retroarch_executable(self.config) or 'retroarch'))
        self.process_lifecycle = process_lifecycle
        self.archive_runtime = archive_runtime if archive_runtime is not None else ArchiveRuntime()
        self.cheat_service = cheat_service if cheat_service is not None else CheatService()
        self.diagnostics = LaunchDiagnostics()
        self.validator_factory = None
        self._launch_session_active = False
        self._launch_in_progress = False
        self._pending_cheat_inputs = set()

    def cleanup_inputs(self):
        errors = []
        for path in tuple(self._pending_cheat_inputs):
            try:
                Path(path).unlink(missing_ok=True)
                self._pending_cheat_inputs.remove(path)
            except OSError as exc:
                errors.append(str(exc))
        if errors:
            raise OSError("; ".join(errors))

    def launch(self, game, *, choose_edition, choose_archive, choose_cheats,
               status, warning, played=None, presentation_provider=None, acquire_core=None,
               choose_managed=None, choose_disk_system=None, wait_for_disks=None):
        if self._launch_in_progress:
            status('Unable to launch: another launch is being prepared.')
            return False
        self._launch_in_progress = True
        # Dialog callbacks contain UI interaction only. All preparation and ownership
        # stay here. Calls are synchronous and guarded by the shared launcher.
        self.current_game = game
        self._select_game_edition = choose_edition
        self._select_archive_member = choose_archive
        self._select_cheats = choose_cheats
        self._set_launch_status = status
        self.warning = warning
        self.played_handler = played
        self.presentation_resolver_provider = presentation_provider
        self._acquire_core = acquire_core
        self._choose_managed = choose_managed
        self._choose_disk_system = choose_disk_system
        self._wait_for_disks = wait_for_disks
        self._owned_cheat_input = ''
        self._launch_session_active = False
        self.last_result = {'success': False, 'error': 'Launch cancelled or preparation failed.'}
        try:
            self.cleanup_inputs()
            self._launch()
            return self._launch_session_active
        except (OSError, ValueError, RuntimeError) as exc:
            self.last_result = {'success': False, 'error': str(exc)}
            status(f'Unable to launch: {exc}')
            if (self.process_lifecycle is not None
                    and self.process_lifecycle.state is HardwareRuntimeState.LAUNCH_REQUESTED):
                self.process_lifecycle.launch_failed()
            return False
        finally:
            if self._owned_cheat_input:
                self._pending_cheat_inputs.add(self._owned_cheat_input)
            try:
                self.cleanup_inputs()
            except OSError as exc:
                warning('Cheat Input Cleanup Failed', str(exc))
            self._launch_in_progress = False
            # Do not retain bound widgets between launches in the shared controller.
            self.current_game = None
            self._select_game_edition = self._select_archive_member = self._select_cheats = None
            self._set_launch_status = self.warning = self.played_handler = None
            self.presentation_resolver_provider = None
            self._acquire_core = None
            self._choose_managed = None
            self._choose_disk_system = None
            self._wait_for_disks = None

    def stop(self):
        if self.process_lifecycle is not None:
            self.process_lifecycle.stop_requested()
        else:
            self.launcher.stop()

    def _process_session_running(
        self,
    ) -> bool:
        if self.launcher is None:
            return False

        process_running = getattr(
            self.launcher,
            "process_running",
            None,
        )

        if process_running is None:
            return False

        try:
            running = process_running()
        except (
            OSError,
            RuntimeError,
        ):
            return False

        if not isinstance(
            running,
            bool,
        ):
            return False

        return running

    def _launch_target_from_variant(
        self,
        variant,
    ):
        """
        Build a launch-time game view for a selected physical edition.

        The canonical Library object remains untouched. Presentation
        resolution, core selection, validation and launch all receive
        the selected edition's ROM while inheriting canonical metadata
        that is shared by the game family.
        """

        if (
            self.current_game is None
            or not isinstance(
                variant,
                dict,
            )
        ):
            return self.current_game

        from copy import copy

        launch_game = copy(
            self.current_game
        )

        launch_game.local_file_id = str(variant.get("local_file_id", "") or "")
        if "rvdb_game_id" in variant:
            launch_game.rvdb_game_id = variant["rvdb_game_id"]

        variant_name = str(
            variant.get(
                "name",
                "",
            )
            or ""
        ).strip()

        variant_rom = str(
            variant.get(
                "rom",
                "",
            )
            or ""
        ).strip()

        variant_source = str(
            variant.get(
                "source",
                "",
            )
            or ""
        ).strip()

        if variant_name:
            launch_game.name = (
                variant_name
            )

        if variant_rom:
            launch_game.rom = (
                variant_rom
            )

        # Use membership from the scanned edition only. Never inherit the
        # preferred release's later discs when a different release was chosen.
        media = media_for(self.current_game)
        if media or variant.get('media_set'):
            matched = next((item for item in getattr(self.current_game, 'variants', ())
                            if isinstance(item, dict) and item.get('rom') == launch_game.rom and
                            item.get('local_file_id', '') == launch_game.local_file_id), None)
            if matched is not None:
                media = matched.get('media_set')
            elif launch_game.rom != self.current_game.rom:
                raise ValueError('This disc set is no longer in the Library. Refresh before playing.')
            if variant.get('media_set') is not None and variant['media_set'] != media:
                raise ValueError('This disc selection changed. Pick the game again.')
            launch_game.media_set = media
            launch_game.media_choices = (matched.get('media_choices', ()) if matched is not None
                                         else getattr(self.current_game, 'media_choices', ()))
            launch_game.core = media.core if media else (matched or {}).get('core', '')

        if variant_source:
            launch_game.source = (
                variant_source
            )

        launch_game.variant_category = (
            normalize_variant_category(
                variant.get(
                    "category",
                    "other",
                )
            )
        )

        launch_game.variant_label = str(
            variant.get(
                "label",
                "",
            )
            or ""
        )

        launch_game.variant_region = str(
            variant.get(
                "region",
                "",
            )
            or ""
        )

        launch_game.variant_language = str(
            variant.get(
                "language",
                "",
            )
            or ""
        )

        launch_game.variant_revision = str(
            variant.get(
                "revision",
                "",
            )
            or ""
        )

        launch_game.is_primary_variant = bool(
            variant.get(
                "preferred",
                False,
            )
        )

        return launch_game

    def _cheat_runtime_file(
        self,
        cheats,
    ):
        if not cheats:
            return ""

        return self.cheat_service.runtime_file(
            cheats
        )

    def _core_settings_failed(self, error):
        self.last_result = {'success': False, 'error': str(error)}
        self._set_launch_status(f'Unable to load core settings: {error}')

    def _launch_settings(self, platform_id, expected=None):
        current = self.config_loader.load()
        backend = selected_backend(current, platform_id)
        if backend == UNAVAILABLE:
            raise ValueError('No compatible player for this system. Check Core Manager for supported systems.')
        if expected is not None and backend != expected:
            raise ValueError('The emulator changed during selection. Launch the game again.')
        return current, backend

    def _setup_for_play(self, game, config, confirm, *, switch=False):
        """A dialog or download can outlive the choice that opened it."""
        from services import file_guard

        platform = game.rvdb_platform_id
        selection = (platform, game.rom, getattr(game, 'core', ''), getattr(game, 'local_file_id', ''))
        path = Path(game.rom).expanduser()
        before = path.stat()
        if not path.is_file() or not before.st_size:
            raise ValueError('Choose an available game before installing its core.')
        old_player = copy.deepcopy(config.get('retroarch', {}))
        backend = selected_backend(config, platform)
        route = selected_route(config, platform) if backend == DIRECT or switch else None

        def check(expected=backend):
            now, _ = self._launch_settings(platform, expected=expected)
            if (selection != (game.rvdb_platform_id, game.rom, getattr(game, 'core', ''),
                              getattr(game, 'local_file_id', '')) or self._process_session_running()):
                raise ValueError('The game changed during setup. Choose Play again.')
            file_guard.require('Game file', before, path.stat())
            if media_for(game):
                game.media_set.verify(for_play=True)
            if route and selected_route(now, platform) != route:
                raise ValueError('The Managed Libretro core changed. Choose Play again.')
            if backend != DIRECT and now.get('retroarch', {}) != old_player:
                raise ValueError('The RetroArch settings changed. Choose Play again.')

        check()
        if not confirm(check):
            self._set_launch_status('Launch cancelled.')
            return False
        check(DIRECT if switch else backend)
        return True

    def _install_for_play(self, game, offer, config):
        return self._setup_for_play(game, config, lambda check: self._acquire_core(offer, self.launcher, check))

    def _download_for_retroarch(self, game, config, resolution):
        from services.emulators import on_demand
        from services.retroarch import core_download
        from services.retroarch.validator import executable_path

        platform = getattr(game, 'rvdb_platform_id', '')
        if not platform or resolution.status != 'missing':
            return resolution
        offer = on_demand.retroarch(resolution.identity)
        if not offer:
            return resolution
        command = getattr(self.launcher, 'command', None) or config['retroarch']['executable']
        if not executable_path(command):
            raise ValueError('Choose the RetroArch application in Settings before downloading this core.')
        if not self._install_for_play(game, offer, config):
            return None
        # The exact copy just installed must be the one that will run. A new
        # match in the user's RetroArch folder invalidates this launch.
        resolved = self.core_resolver.resolve(game.core, platform_id=platform)
        if (resolved.identity != offer.identifier or not resolved.path
                or Path(resolved.path) != core_download.directory() / offer.filename):
            raise ValueError('Could not confirm the selected RetroArch core. Check Core Manager.')
        return resolved

    def _archive_chooser(self, rom, config):
        """Apply the same import choice to both players' fresh, validated listings."""
        from services.library.identity import location_key
        from services.library.source_manager import rom_choices

        allowed = rom_choices(config or {}).get(location_key(rom))
        if allowed is None:
            return self._select_archive_member
        permitted = set(allowed)

        def choose(path, *, members=None):
            if members is None:
                members = self.archive_runtime.playable_members(path)
            available = tuple(m for m in members if m in permitted)
            if not available:
                raise ValueError('No imported versions remain in this archive. Add the folder again.')
            chosen = self._select_archive_member(path, members=available)
            if chosen is not None and chosen not in available:
                raise ValueError('Choose an imported game version.')
            return chosen

        return choose

    def _launch(self):

        if not self.current_game:

            return

        if self._process_session_running():
            self._set_launch_status(
                "Unable to launch: another game session is running."
            )
            return

        selected_variant = (
            self._select_game_edition()
        )

        if selected_variant is None:
            self._set_launch_status(
                "Launch cancelled."
            )
            return

        launch_game = (
            self._launch_target_from_variant(
                selected_variant
            )
        )

        if launch_game is None:
            return

        self._set_launch_status(
            f'Preparing "{launch_game.name}"...'
        )

        platform_id = getattr(launch_game, 'rvdb_platform_id', '')
        media = media_for(launch_game)
        if platform_id == 'platform.arcade' and not media:
            # A Library card can group several ZIPs. Choose for the selected
            # file again, even if the card came from an older Library cache.
            from services.library.import_files import arcade_core
            launch_game = copy.copy(launch_game)
            launch_game.core = arcade_core(launch_game.rom, launch_game.core)
        if media:
            from services.emulators import disk_player
            if self.direct_request is not None:
                raise ValueError('This player does not accept a disc set.')
            try:
                if media.packed:
                    editions = {m.member: m for m in launch_game.media_choices}
                    choose = self._archive_chooser(launch_game.rom, self.config_loader.load())
                    selected = (choose(launch_game.rom, members=tuple(editions)) if len(editions) != 1
                                or choose is not self._select_archive_member else media.member)
                    if selected is None:
                        self._set_launch_status('Launch cancelled.')
                        return
                    if selected not in editions:
                        raise ValueError('Choose an available disk set from this game.')
                    media = editions[selected]
                media = disk_player.select(media, launch_game.rom, self._choose_disk_system)
            except (OSError, ValueError) as exc:
                self.warning('Check game files', str(exc))
                raise
            if media is None:
                self._set_launch_status('Launch cancelled.')
                return
            launch_game = copy.copy(launch_game)
            launch_game.media_set = media
            launch_game.core = media.core
            platform_id = media.route
        if self.direct_request is not None:
            self._launch_direct(launch_game, selected_variant)
            return
        try:
            current_config, backend = self._launch_settings(platform_id)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self._core_settings_failed(exc)
            return
        if backend == DIRECT:
            self._launch_managed_libretro(launch_game, selected_variant, current_config)
            return
        if backend == SNES9X:
            self._launch_standalone(launch_game, current_config)
            return

        if self._choose_managed is not None:
            from services.emulators.on_demand import direct_only
            if direct_only(current_config, platform_id, launch_game.core):
                self._launch_managed_libretro(launch_game, selected_variant, current_config, switch=True)
                return

        archive_member = ""

        if not media and (
            Path(
                launch_game.rom
            ).suffix.lower()
            == ".7z"
        ):
            try:
                choose = self._archive_chooser(launch_game.rom, current_config)
                archive_member = choose(launch_game.rom)
            except (
                OSError,
                ValueError,
            ) as exc:
                message = (
                    "Unable to inspect archive variants: "
                    f"{exc}"
                )
                self.warning(
                    "Archive Inspection Failed",
                    (
                        "RetroVault could not inspect "
                        "the archive variants.\n\n"
                        f"{exc}"
                    ),
                )
                self._set_launch_status(
                    message
                )
                return

            if archive_member is None:
                self._set_launch_status(
                    "Launch cancelled."
                )
                return

        cheat_game = launch_game
        runtime_rom = ""

        if archive_member:
            try:
                runtime_rom = (
                    self.archive_runtime
                    .resolve(
                        launch_game.rom,
                        member=archive_member,
                    )
                )
            except (
                OSError,
                ValueError,
            ) as exc:
                self._set_launch_status(
                    "Unable to prepare archive variant: "
                    f"{exc}"
                )
                return

            cheat_game = copy.copy(
                launch_game
            )
            cheat_game.rom = runtime_rom

        try:
            selected_cheats = (
                self._select_cheats(
                    cheat_game,
                    "",
                )
            )
        except (
            OSError,
            ValueError,
        ) as exc:
            self._set_launch_status(
                "Unable to load Cheat Studio: "
                f"{exc}"
            )
            return

        if selected_cheats is None:
            self._set_launch_status(
                "Launch cancelled."
            )
            return

        try:
            cheat_file = (
                self._cheat_runtime_file(
                    selected_cheats
                )
            )
        except (
            OSError,
            ValueError,
        ) as exc:
            self._set_launch_status(
                "Unable to prepare cheats: "
                f"{exc}"
            )
            return

        self._owned_cheat_input = cheat_file

        if self.process_lifecycle is not None:
            self.process_lifecycle.launch_requested(
                getattr(
                    launch_game,
                    "rvdb_platform_id",
                    "",
                )
            )



        # A chooser can stay open while settings change. Never launch a
        # different backend with the first backend's selected files.
        try:
            current_config, _ = self._launch_settings(platform_id, expected=backend)
            self.core_resolver.core_directory = current_config.get("retroarch", {}).get("cores", {}).get("directory", "")
            self.core_resolver.executable = (getattr(self.launcher, 'command', None)
                                             or retroarch_executable(current_config))
            resolution = self.core_resolver.resolve(
                launch_game.core,
                platform_id=platform_id,
            )
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self._core_settings_failed(exc)
            if self.process_lifecycle is not None:
                self.process_lifecycle.launch_failed()
            return
        if not resolution.path and self._acquire_core is not None:
            setup_game = launch_game
            if media:
                setup_game = copy.copy(launch_game)
                setup_game.rvdb_platform_id = platform_id
            resolution = self._download_for_retroarch(setup_game, current_config, resolution)
            if resolution is None:
                if self.process_lifecycle is not None:
                    self.process_lifecycle.launch_failed()
                return
        core_path = resolution.path
        if not core_path:
            message = "Unable to launch: " + resolution.message
            self.warning( "Emulator Core Unavailable", resolution.message)

            self._set_launch_status(
                message
            )

            if self.process_lifecycle is not None:
                self.process_lifecycle.launch_failed()

            return



        shader = ""
        overlay = ""
        resolver = None
        visual_tuning = ()

        if (
            self.presentation_resolver_provider
            is not None
        ):
            try:
                resolver = (
                    self.presentation_resolver_provider()
                )
                presentation = resolver.resolve(
                    launch_game
                )
                if isinstance(resolver, LaunchPresentationResolver):
                    visual_tuning = resolver.describe(launch_game).visual_tuning
                shader = presentation.shader
                overlay = presentation.overlay
            except (
                OSError,
                ValueError,
            ) as exc:
                if isinstance(resolver, LaunchPresentationResolver):
                    self._set_launch_status(f"Launch presentation unavailable: {exc}")
                    if self.process_lifecycle is not None:
                        self.process_lifecycle.launch_failed()
                    return
                self.warning(
                    "Visual Presentation Unavailable",
                    (
                        "RetroVault could not load "
                        "the selected visual presentation.\n\n"
                        "The game may still use its system's default visuals.\n\n"
                        f"{exc}"
                    ),
                )

        if media:
            before, _ = self._launch_settings(platform_id, expected=backend)
            file_id = getattr(launch_game, 'local_file_id', '')
            if media.packed and self._wait_for_disks is not None:
                from services import file_guard
                core_stat = Path(core_path).stat()

                def prepare(control):
                    nonlocal runtime_rom
                    runtime_rom = disk_player.prepare(media, file_id, control=control)

                if not self._wait_for_disks(prepare):
                    self._set_launch_status('Launch cancelled.')
                    if self.process_lifecycle is not None:
                        self.process_lifecycle.launch_failed()
                    return
                if not runtime_rom or self._process_session_running():
                    raise ValueError('Game setup changed. Choose Play again.')
                after, _ = self._launch_settings(platform_id, expected=backend)
                if after.get('retroarch') != before.get('retroarch'):
                    raise ValueError('The player changed during setup. Choose Play again.')
                media.verify(for_play=True)
                file_guard.require('Player core', core_stat, Path(core_path).stat())
            else:
                runtime_rom = disk_player.prepare(media, file_id)

        profile = LaunchProfile(

            local_file_id=getattr(launch_game, 'local_file_id', '') or '',
            source_rom=launch_game.rom,

            game=launch_game.name,

            rom=(
                runtime_rom
                or launch_game.rom
            ),

            core=core_path,

            overlay=overlay,

            shader=shader,
            visual_tuning=visual_tuning,

            archive_member=(
                ""
                if runtime_rom
                else archive_member
            ),

            cheat_file=cheat_file

        )

        profile.platform_id = str(platform_id or "").strip()



        executable = getattr(self.launcher, "command", None)
        if not isinstance(executable, str) or not executable:
            executable = self.config["retroarch"]["executable"]

        validator = (self.validator_factory or LaunchValidator)(

            executable,

            profile.core

        )



        result = validator.validate(

            profile.rom

        )



        if not result["ready"]:

            messages = self.diagnostics.explain(
                result
            )

            self._set_launch_status(
                "Unable to launch: "
                + " ".join(messages)
            )

            if self.process_lifecycle is not None:
                self.process_lifecycle.launch_failed()

            return



        launch_result = self.launcher.launch(

            profile

        )


        self._complete_launch(launch_game, launch_result, 'RetroArch')

    def _launch_direct(self, game, selected_variant):
        from services.emulators.direct_handoff import DirectLaunchHandoff
        from services.emulators.models import NES, DirectLaunchRequest
        handoff = self.direct_request
        if type(handoff) not in (DirectLaunchRequest, DirectLaunchHandoff):
            raise ValueError('Invalid direct-runtime request.')
        if getattr(game, 'rvdb_platform_id', '') != NES:
            raise ValueError('D1 direct runtime supports NES only.')
        if type(handoff) is DirectLaunchRequest:
            handoff.validate()
            raise ValueError('Direct runtime admission and isolated launch are not yet qualified.')
        # Phase 4 passes the selected physical edition to its adapter. Require an
        # explicit file and ID here because the shared resolver can inherit a ROM.
        if (not isinstance(selected_variant, dict)
                or type(selected_variant.get('rom')) is not str
                or not selected_variant['rom'].strip()
                or type(selected_variant.get('local_file_id')) is not str
                or not selected_variant['local_file_id']):
            raise ValueError('D1 requires an explicit physical NES edition.')
        launch_direct = getattr(self.launcher, 'launch_direct', None)
        if not callable(launch_direct):
            raise ValueError('Direct session adapter is unavailable.')
        plan = handoff.plan_for(game.rom, game.local_file_id)
        if self.process_lifecycle is not None:
            self.process_lifecycle.launch_requested(game.rvdb_platform_id)
        self._complete_launch(game, launch_direct(plan), 'direct libretro')

    def _launch_managed_libretro(self, game, selected_variant, config=None, *, switch=False):
        from services.emulators import on_demand

        route = selected_route(config or {}, game.rvdb_platform_id)
        if (type(selected_variant) is not dict or type(selected_variant.get('rom')) is not str
                or not selected_variant['rom'].strip() or type(selected_variant.get('local_file_id')) is not str
                or not selected_variant['local_file_id'].strip()
                or selected_variant['rom'] != game.rom or selected_variant['local_file_id'] != game.local_file_id):
            raise ValueError('Managed Libretro requires an explicit physical Library edition.')
        launch_direct = getattr(self.launcher, 'launch_direct', None)
        if not callable(launch_direct):
            raise ValueError('Managed Libretro session adapter is unavailable.')
        source = Path(game.rom).expanduser().resolve(strict=True)
        archive = None
        if source.suffix.lower() == '.7z':
            if getattr(self.launcher, 'managed_archives', False) is not True:
                raise ValueError('This managed runtime requires a loose cartridge file.')
            from services.emulators.managed_archive import resolve_archive
            archive = resolve_archive(str(source), route, self._archive_chooser(source, config))
            if archive is None:
                self._set_launch_status('Launch cancelled.')
                return
            try:
                latest, _ = self._launch_settings(game.rvdb_platform_id, expected=selected_backend(
                    config or {}, game.rvdb_platform_id))
                if selected_route(latest, game.rvdb_platform_id) != route:
                    raise ValueError('The core changed during selection. Launch the game again.')
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                self._core_settings_failed(exc)
                return
        installed = getattr(self.launcher, 'managed_core_installed', None)
        missing = not switch and self._acquire_core is not None and callable(installed) and installed(route) is False
        if switch or missing:
            from services.libretro_runtime.core_profiles import profile_for_route
            if archive is None and source.suffix.lower() not in profile_for_route(route).content_suffixes:
                raise ValueError('This game format is unavailable for the selected core. Check Core Manager.')
        if switch:
            def confirm(check):
                return self._choose_managed(game.rvdb_platform_id, route, config, check)

            if not self._setup_for_play(game, config, confirm, switch=True):
                return
            if not callable(installed) or installed(route) is not True:
                raise ValueError('Could not confirm the selected Managed Libretro installation.')
        elif missing:
            offer = on_demand.managed(route)
            if offer is None:
                raise ValueError('This system needs a verified Managed Libretro build. Check Core Manager.')
            if not self._install_for_play(game, offer, config):
                return
            if installed(route) is not True:
                raise ValueError('Could not confirm this Managed Libretro installation.')
        request = LibraryDirectRequest(game.rvdb_platform_id, game.local_file_id, str(source), archive,
                                       route.partition('@')[2] or None)
        if self.process_lifecycle is not None:
            self.process_lifecycle.launch_requested(game.rvdb_platform_id)
        self._complete_launch(game, launch_direct(request), 'managed Libretro')

    def _launch_standalone(self, game, config):
        from config.controller_preferences import from_config
        if not callable(getattr(self.launcher, 'launch_standalone', None)):
            raise ValueError('Standalone session adapter is unavailable.')
        if self.process_lifecycle is not None:
            self.process_lifecycle.launch_requested(game.rvdb_platform_id)
        request = StandaloneRequest(
            game=game.name, rom=game.rom, platform_id=game.rvdb_platform_id,
            local_file_id=getattr(game, 'local_file_id', ''),
            executable=config.get('emulation', {}).get('snes9x_executable', ''),
            controller_preferences=from_config(config))
        result = self.launcher.launch_standalone(request)
        self._complete_launch(game, result, 'Snes9x standalone')

    def _complete_launch(self, launch_game, launch_result, backend):
        if self.process_lifecycle is not None:
            self.process_lifecycle.launch_result(
                launch_result
            )
            state_name = getattr(getattr(self.process_lifecycle, "state", None), "name", None)
            if isinstance(state_name, str) and state_name != "RUNNING" and launch_result.get("success"):
                error = getattr(self.launcher, 'retroarch_error', '') if backend == 'RetroArch' else ''
                launch_result = {"success": False, "error": error if isinstance(error, str) and error
                                 else f"{backend} exited during startup."}

        self.last_result = launch_result

        if launch_result.get(
            "success",
            False,
        ):
            self._launch_session_active = True

            self._set_launch_status(
                f'Running "{launch_game.name}".' if backend == 'RetroArch' else f'Running "{launch_game.name}" with {backend}.'
            )
        else:
            self._launch_session_active = False
            error = str(
                launch_result.get(
                    "error",
                    "Unknown launch error.",
                )
            ).strip()

            if not error:
                error = "Unknown launch error."

            self._set_launch_status(
                f"Unable to launch: {error}"
            )

        if (
            launch_result.get(
                "success",
                False,
            )
            and self.played_handler is not None
        ):

            try:

                self.played_handler(
                    launch_game
                )

            except (
                OSError,
                ValueError,
            ) as exc:

                self.warning(
                    "Recently Played Update Failed",
                    (
                        "RetroVault started the game, but "
                        "could not update Recently Played."
                        "\n\n"
                        f"{exc}"
                    ),
                )
