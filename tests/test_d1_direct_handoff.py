"""Selected-edition launch planning with fake artifact observations."""

from dataclasses import replace
from hashlib import sha256
from unittest.mock import Mock, call

import pytest

from controllers.game_launch_controller import GameLaunchController
from services.emulators.direct_handoff import DirectLaunchHandoff
from services.emulators.models import NES, RETROARCH, selected_backend
from services.emulators.session import EmulatorSession
from services.library.models import Game
from services.libretro_runtime.launch_boundary import LaunchPlan
from services.libretro_runtime.models import LaunchRequest
from services.presentation.hardware_runtime import HardwareRuntimeOrchestrator
from services.presentation.hardware_state import HardwareIndicatorPolicy, HardwareRuntimeState
from services.presentation.process_lifecycle import ProcessLifecycleAdapter


@pytest.fixture
def direct_launch():
    edition = {'name': 'Selected edition', 'rom': '/library/selected.nes',
               'local_file_id': 'local-file:selected'}
    game = Game('Original', 'NES', 1990, '', 'fceumm',
                rom='/library/original.nes', local_file_id='local-file:original',
                rvdb_platform_id=NES)
    core_file = '/approved-build/fceumm_libretro.so'
    # The observer models measurements of two fixture files.
    observed = {
        edition['rom']: sha256(b'approved NES edition').hexdigest(),
        core_file: sha256(b'approved FCEUmm binary').hexdigest(),
    }
    request = LaunchRequest(
        run_id='direct-test',
        core_path='/d1/core/fceumm_libretro.so',
        core_sha256=observed[core_file],
        content_path='/d1/content/fixture.nes',
        content_sha256=observed[edition['rom']],
        system_directory='/d1/system',
        save_directory='/d1/save',
        build_manifest_sha256='a' * 64,
    )
    handoff = DirectLaunchHandoff(
        request=request,
        edition_file=edition['rom'],
        edition_id=edition['local_file_id'],
        core_file=core_file,
        runtime_tree_sha256='b' * 64,
        worker_source_sha256='c' * 64,
        admission_receipt_sha256='d' * 64,
        observe_sha256=Mock(side_effect=observed.__getitem__),
    )
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': '/usr/bin/true', 'cores': {'directory': ''}},
                                'emulation': {'preferred_player': RETROARCH}}
    retroarch = Mock()
    retroarch.process_running.return_value = False
    snes9x = Mock()
    snes9x.process_running.return_value = False
    session = EmulatorSession(retroarch, snes9x)
    supervisor = Mock()
    supervisor.process_running.return_value = False
    supervisor.launch.return_value = {
        'success': False, 'operational': False, 'error': 'Mock supervisor received plan.',
    }
    controller = GameLaunchController(launcher=session, config_loader=loader, direct_request=handoff)
    callbacks = {
        'choose_edition': Mock(return_value=edition),
        'choose_archive': Mock(),
        'choose_cheats': Mock(),
        'status': Mock(),
        'warning': Mock(),
        'played': Mock(),
    }
    return controller, game, callbacks, supervisor, observed


def test_selected_edition_reaches_mock_supervisor_as_one_launch_plan(direct_launch):
    controller, game, callbacks, supervisor, observed = direct_launch
    controller.launcher.direct = supervisor
    handoff = controller.direct_request
    assert controller.launch(game, **callbacks) is False

    supervisor.launch.assert_called_once_with(LaunchPlan(
        request=handoff.request,
        runtime_tree_sha256=handoff.runtime_tree_sha256,
        worker_source_sha256=handoff.worker_source_sha256,
        library_content_sha256=observed[handoff.edition_file],
        admission_receipt_sha256=handoff.admission_receipt_sha256,
    ))
    assert handoff.observe_sha256.call_args_list == [call(handoff.edition_file), call(handoff.core_file)]
    assert game.rom == '/library/original.nes'
    assert game.local_file_id == 'local-file:original'
    assert controller.last_result['operational'] is False
    controller.launcher.retroarch.launch.assert_not_called()
    callbacks['choose_archive'].assert_not_called()
    callbacks['choose_cheats'].assert_not_called()
    callbacks['played'].assert_not_called()


@pytest.mark.parametrize(('artifact', 'error'), [
    ('core_file', 'FCEUmm core SHA-256 does not match'),
    ('edition_file', 'Selected NES content SHA-256 does not match'),
])
def test_substituted_artifact_stops_before_dispatch(direct_launch, artifact, error):
    controller, game, callbacks, supervisor, observed = direct_launch
    controller.launcher.direct = supervisor
    handoff = controller.direct_request
    observed[getattr(handoff, artifact)] = sha256(b'substituted bytes').hexdigest()

    assert controller.launch(game, **callbacks) is False
    assert error in controller.last_result['error']
    supervisor.launch.assert_not_called()
    controller.launcher.retroarch.launch.assert_not_called()
    callbacks['played'].assert_not_called()


@pytest.mark.parametrize(('field', 'value', 'error'), [
    ('rom', None, 'requires an explicit physical NES edition'),
    ('rom', '/library/other.nes', 'does not match the approved edition'),
    ('rom', '/library/other.7z', 'requires a loose NES file'),
    ('local_file_id', 'local-file:other', 'does not match the approved edition'),
])
def test_wrong_or_missing_edition_stops_before_artifact_observation(direct_launch, field, value, error):
    controller, game, callbacks, supervisor, _ = direct_launch
    controller.launcher.direct = supervisor
    callbacks['choose_edition'].return_value[field] = value

    assert controller.launch(game, **callbacks) is False
    assert error in controller.last_result['error']
    controller.direct_request.observe_sha256.assert_not_called()
    supervisor.launch.assert_not_called()
    controller.launcher.retroarch.launch.assert_not_called()


def test_plain_launch_request_cannot_skip_handoff(direct_launch):
    controller, game, callbacks, supervisor, _ = direct_launch
    controller.launcher.direct = supervisor
    controller.direct_request = controller.direct_request.request

    assert controller.launch(game, **callbacks) is False
    assert 'not yet qualified' in controller.last_result['error']
    supervisor.launch.assert_not_called()


def test_matching_plan_keeps_builtin_direct_launcher_gated(direct_launch):
    controller, game, callbacks, _, _ = direct_launch
    runtime = HardwareRuntimeOrchestrator(HardwareIndicatorPolicy())
    controller.process_lifecycle = ProcessLifecycleAdapter(runtime, controller.launcher)

    assert controller.launch(game, **callbacks) is False
    assert controller.last_result['operational'] is False
    assert 'launch withheld' in controller.last_result['error']
    assert controller.launcher.active_process is None
    assert runtime.state is HardwareRuntimeState.IDLE
    controller.launcher.retroarch.launch.assert_not_called()
    callbacks['played'].assert_not_called()
    assert selected_backend(controller.config, NES) == RETROARCH


def test_missing_digest_observation_stops_before_dispatch(direct_launch):
    controller, game, callbacks, supervisor, _ = direct_launch
    controller.launcher.direct = supervisor
    controller.direct_request = replace(controller.direct_request, observe_sha256=Mock(return_value=None))

    assert controller.launch(game, **callbacks) is False
    assert 'no valid SHA-256 observation' in controller.last_result['error']
    supervisor.launch.assert_not_called()
