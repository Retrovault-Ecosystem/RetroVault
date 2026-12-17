"""Exercise D1 staging with synthetic bytes and a mock backing store."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from unittest.mock import Mock, call

import pytest

from controllers.game_launch_controller import GameLaunchController
from services.emulators.direct_handoff import DirectLaunchHandoff
from services.emulators.models import NES
from services.emulators.session import EmulatorSession
from services.library.models import Game
from services.libretro_runtime.artifact_staging import (
    BackingObject, StagingBackend, StagingRun, stage_artifacts, verified_profiled_staging_run,
)
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.linux_backing_store import LinuxStagingBackend
from services.libretro_runtime.models import LaunchRequest
from services.libretro_runtime.profiled_request import ProfiledCoreRequest


class MockStaging:
    def __init__(self, sources):
        self.sources = sources
        self.objects = {}
        self.destinations = {}
        self.released = []
        self.run = Mock(spec=StagingRun)
        self.run.stage.side_effect = self.stage
        self.run.observe.side_effect = self.destinations.__getitem__
        self.run.read_at.side_effect = self.read_at
        self.backend = Mock(spec=StagingBackend)
        self.backend.open_run.side_effect = self.open_run

    @contextmanager
    def open_run(self, run_id, plan_sha256):
        self.run_id = run_id
        self.plan_sha256 = plan_sha256
        try:
            yield self.run
        finally:
            self.released.extend(self.objects)
            self.objects.clear()
            self.destinations.clear()

    def stage(self, source, worker_path, limit):
        raw = self.sources[source]
        assert len(raw) <= limit
        identity = f'object-{len(self.objects) + 1}'
        backing = BackingObject(self.run_id, self.plan_sha256, worker_path, identity, len(raw), True)
        self.objects[identity] = raw
        self.destinations[worker_path] = backing
        return backing

    def read_at(self, object_id, offset, length):
        return self.objects[object_id][offset:offset + length]


@pytest.fixture
def setup():
    core_file = '/approved-build/fceumm_libretro.so'
    edition_file = '/library/selected.nes'
    sources = {core_file: b'synthetic core' * 6000, edition_file: b'approved selected edition'}
    expected = {path: sha256(raw).hexdigest() for path, raw in sources.items()}
    request = LaunchRequest(
        run_id='staging-test',
        core_path='/d1/core/fceumm_libretro.so',
        core_sha256=expected[core_file],
        content_path='/d1/content/selected.nes',
        content_sha256=expected[edition_file],
        system_directory='/d1/system',
        save_directory='/d1/save',
        build_manifest_sha256='a' * 64,
    )
    handoff = DirectLaunchHandoff(
        request=request,
        edition_file=edition_file,
        edition_id='local-file:selected',
        core_file=core_file,
        runtime_tree_sha256='b' * 64,
        worker_source_sha256='c' * 64,
        admission_receipt_sha256='d' * 64,
        observe_sha256=Mock(side_effect=expected.__getitem__),
    )
    plan = handoff.plan_for(edition_file, handoff.edition_id)
    staging = MockStaging(sources)

    def verify(**overrides):
        options = {'core_file': handoff.core_file, 'edition_file': handoff.edition_file,
                   'backend': staging.backend}
        return stage_artifacts(plan, **(options | overrides))

    return plan, handoff, staging, verify


def test_staged_bytes_match_plan_and_remain_owned_at_dispatch(setup):
    plan, handoff, staging, verify = setup
    supervisor = Mock()

    with verify() as receipt:
        assert receipt.run_id == plan.request.run_id
        assert receipt.plan_sha256 == plan.sha256
        assert receipt.core.backing.worker_path == plan.request.core_path
        assert receipt.content.backing.worker_path == plan.request.content_path
        assert receipt.core.sha256 == plan.request.core_sha256
        assert receipt.content.sha256 == plan.request.content_sha256 == plan.library_content_sha256
        assert receipt.core.backing.object_id in staging.objects
        assert receipt.content.backing.object_id in staging.objects
        assert receipt.sha256 != replace(receipt, run_id='other-run').sha256
        assert plan.admission_receipt_sha256 == handoff.admission_receipt_sha256
        supervisor(plan, receipt)
        assert not staging.released

    supervisor.assert_called_once_with(plan, receipt)
    staging.backend.open_run.assert_called_once_with(plan.request.run_id, plan.sha256)
    assert staging.run.stage.call_args_list == [
        call(handoff.core_file, plan.request.core_path, 64 * 1024 * 1024),
        call(handoff.edition_file, plan.request.content_path, 16 * 1024 * 1024),
    ]
    assert staging.run.observe.call_args_list == [
        call(plan.request.core_path), call(plan.request.content_path),
        call(plan.request.core_path), call(plan.request.content_path),
    ]
    core = receipt.core.backing
    assert staging.run.read_at.call_args_list == [
        call(core.object_id, 0, 65536),
        call(core.object_id, 65536, core.size - 65536),
        call(core.object_id, core.size, 1),
        call(receipt.content.backing.object_id, 0, receipt.content.backing.size),
        call(receipt.content.backing.object_id, receipt.content.backing.size, 1),
    ]
    assert staging.released == [core.object_id, receipt.content.backing.object_id]
    assert not staging.objects


@pytest.mark.parametrize('substitution', [None, 'core_file', 'edition_file'])
def test_play_routes_only_verified_staged_artifacts_to_mock_supervisor(setup, substitution):
    plan, handoff, staging, _ = setup
    supervisor = Mock()
    if substitution is not None:
        path = getattr(handoff, substitution)
        staging.sources[path] = b'x' * len(staging.sources[path])

    def launch(staged_plan):
        with stage_artifacts(staged_plan, core_file=handoff.core_file,
                             edition_file=handoff.edition_file, backend=staging.backend) as receipt:
            supervisor(staged_plan, receipt)
        return {'success': False, 'operational': False, 'error': 'Mock handoff complete'}

    retroarch = Mock()
    retroarch.process_running.return_value = False
    snes9x = Mock()
    snes9x.process_running.return_value = False
    session = EmulatorSession(retroarch, snes9x)
    session.direct = Mock()
    session.direct.process_running.return_value = False
    session.direct.launch.side_effect = launch
    loader = Mock()
    loader.load.return_value = {'retroarch': {'executable': 'retroarch', 'cores': {'directory': ''}}}
    controller = GameLaunchController(launcher=session, config_loader=loader, direct_request=handoff)
    game = Game('Original', 'NES', 1990, '', 'fceumm',
                rom='/library/original.nes', local_file_id='local-file:original', rvdb_platform_id=NES)
    played = Mock()

    assert controller.launch(
        game, choose_edition=lambda: {'rom': handoff.edition_file, 'local_file_id': handoff.edition_id},
        choose_archive=Mock(), choose_cheats=Mock(), status=Mock(), warning=Mock(), played=played,
    ) is False

    session.direct.launch.assert_called_once_with(plan)
    assert staging.run.stage.call_args_list[1].args[0] == handoff.edition_file
    if substitution is None:
        supervisor.assert_called_once()
        dispatched_plan, receipt = supervisor.call_args.args
        assert dispatched_plan == plan
        assert receipt.plan_sha256 == plan.sha256
        assert receipt.content.sha256 == plan.library_content_sha256
        assert controller.last_result['operational'] is False
    else:
        supervisor.assert_not_called()
        role = 'core' if substitution == 'core_file' else 'content'
        assert f'Staged {role} SHA-256 does not match' in controller.last_result['error']
    retroarch.launch.assert_not_called()
    played.assert_not_called()


@pytest.mark.parametrize(('source', 'role'), [('core_file', 'core'), ('edition_file', 'content')])
def test_substituted_staged_bytes_stop_even_with_matching_source_observations(setup, source, role):
    _, handoff, staging, verify = setup
    path = getattr(handoff, source)
    staging.sources[path] = b'x' * len(staging.sources[path])
    supervisor = Mock()

    with pytest.raises(ValueError, match=f'Staged {role} SHA-256 does not match'):
        with verify() as receipt:
            supervisor(receipt)

    supervisor.assert_not_called()
    assert not staging.objects
    assert len(staging.released) == 2


@pytest.mark.parametrize(('field', 'value'), [
    ('run_id', 'different-run'),
    ('plan_sha256', '0' * 64),
    ('worker_path', '/wrong/target'),
    ('sealed', False),
    ('size', 64 * 1024 * 1024 + 1),
])
def test_rejects_invalid_backing_metadata_before_readback(setup, field, value):
    _, _, staging, verify = setup
    staging.run.stage.side_effect = lambda *args: replace(staging.stage(*args), **{field: value})

    with pytest.raises(ValueError, match='Invalid staged core backing object'):
        with verify():
            pytest.fail('Invalid backing object was admitted')

    staging.run.read_at.assert_not_called()
    assert len(staging.released) == 1


@pytest.mark.parametrize('during_readback', [False, True])
def test_destination_substitution_detected_before_or_after_readback(setup, during_readback):
    plan, _, staging, verify = setup
    observations = 0

    def observe(path):
        nonlocal observations
        observed = staging.destinations[path]
        observations += 1
        if path == plan.request.core_path and (not during_readback or observations > 2):
            return replace(observed, object_id='substituted')
        return observed

    staging.run.observe.side_effect = observe
    with pytest.raises(ValueError, match='destination changed backing object'):
        with verify():
            pytest.fail('Replaced destination was admitted')

    assert staging.run.read_at.called == during_readback
    assert len(staging.released) == 2


def test_core_and_content_cannot_share_a_backing_identity(setup):
    plan, _, staging, verify = setup

    def stage(*args):
        backing = staging.stage(*args)
        if backing.worker_path == plan.request.content_path:
            return replace(backing, object_id=staging.destinations[plan.request.core_path].object_id)
        return backing

    staging.run.stage.side_effect = stage
    with pytest.raises(ValueError, match='share a backing object'):
        with verify():
            pytest.fail('Aliased artifacts were admitted')

    staging.run.read_at.assert_not_called()
    assert len(staging.released) == 2


@pytest.mark.parametrize(('fault', 'error'), [
    ('short', 'Incomplete or oversized'),
    ('oversized', 'Incomplete or oversized'),
    ('extra-tail', 'size does not match'),
])
def test_rejects_inexact_byte_streams(setup, fault, error):
    _, _, staging, verify = setup

    def read_at(identity, offset, length):
        raw = staging.read_at(identity, offset, length)
        if fault == 'extra-tail':
            return raw or b'x'
        return raw[:-1] if fault == 'short' else raw + b'x'

    staging.run.read_at.side_effect = read_at
    with pytest.raises(ValueError, match=error):
        with verify():
            pytest.fail('Inexact byte stream was admitted')

    assert len(staging.released) == 2


def test_second_stage_failure_cleans_up_first_object(setup):
    plan, _, staging, verify = setup

    def stage(source, target, limit):
        if target == plan.request.content_path:
            raise OSError('Mock staging failure')
        return staging.stage(source, target, limit)

    staging.run.stage.side_effect = stage
    with pytest.raises(OSError, match='Mock staging failure'):
        with verify():
            pytest.fail('Partial stage was admitted')

    staging.run.observe.assert_not_called()
    assert staging.released == ['object-1']


def test_rejects_worker_paths_as_host_sources(setup):
    plan, _, staging, verify = setup
    with pytest.raises(ValueError, match='Separate explicit'):
        with verify(core_file=plan.request.core_path):
            pytest.fail('Worker path was accepted as host source')
    staging.backend.open_run.assert_not_called()


@pytest.fixture
def profiled_setup(tmp_path):
    core_file = str(tmp_path / 'snes9x_libretro.so')
    edition_file = str(tmp_path / 'diagnostic.sfc')
    library_archive = str(tmp_path / 'library.7z')
    core_bytes, content_bytes = b'profiled test core' * 5000, b'profiled test cartridge'
    sources = {core_file: core_bytes, edition_file: content_bytes}
    for path in tmp_path / 'snes9x_libretro.so', tmp_path / 'diagnostic.sfc':
        path.write_bytes(sources[str(path)])
    core = PinnedCoreArtifact('snes9x_libretro.so', len(core_bytes), sha256(core_bytes).hexdigest())
    content = ResolvedContent(library_archive, 'diagnostic.sfc', edition_file, sha256(content_bytes).hexdigest())
    candidate = select_direct_candidate(
        'platform.nintendo.snes', {'local_file_id': 'local-file:diagnostic', 'rom': library_archive},
        content, core, archive_member='diagnostic.sfc',
    )
    request = ProfiledCoreRequest(
        'profiled-test', candidate.platform_id, core, CoreBuildPin(core, candidate.profile.source_commit, 'a' * 64),
        '/d1/core/snes9x_libretro.so', '/d1/content/resolved.sfc', content.sha256, '1.62.3-test', (),
    )
    plan = candidate.bind_profiled_plan(request, runtime_tree_sha256='b' * 64,
                                        worker_source_sha256='c' * 64, admission_receipt_sha256='d' * 64)
    staging = MockStaging(sources)

    def verify(**overrides):
        values = {'plan': plan, 'candidate': candidate, 'core_file': core_file,
                  'expected_plan_sha256': plan.sha256, 'backend': staging.backend}
        return verified_profiled_staging_run(**(values | overrides))

    return plan, candidate, core_file, staging, verify


def test_profiled_stage_binds_exact_selected_edition_and_backing_scope(profiled_setup):
    plan, candidate, core_file, staging, verify = profiled_setup
    with verify() as (run, receipt):
        assert run is staging.run
        assert plan.candidate_sha256 == candidate.sha256
        assert receipt.plan_sha256 == plan.sha256
        assert receipt.run_id == plan.request.run_id
        assert receipt.core.backing.size == candidate.core.size
        assert receipt.content.sha256 == candidate.content.sha256
        assert receipt.core.backing.sealed and receipt.content.backing.sealed
        assert not staging.released
    assert staging.released == ['object-1', 'object-2']
    assert not staging.objects
    assert staging.run.stage.call_args_list == [
        call(core_file, plan.request.core_path, candidate.core.size),
        call(candidate.content.path, plan.request.content_path, 16 * 1024 * 1024),
    ]
    assert staging.run.observe.call_count == 4
    staging.backend.open_run.assert_called_once_with(plan.request.run_id, plan.sha256)


@pytest.mark.parametrize('field', ('runtime_tree_sha256', 'worker_source_sha256', 'admission_receipt_sha256'))
def test_profiled_stage_rejects_plan_drift_before_opening_backend(profiled_setup, field):
    plan, _, _, staging, verify = profiled_setup
    with pytest.raises(ValueError, match='independent pin'):
        with verify(plan=replace(plan, **{field: '1' * 64})):
            pytest.fail('Changed plan was staged')
    staging.backend.open_run.assert_not_called()


def test_profiled_stage_rejects_unbound_or_substituted_edition(profiled_setup):
    plan, candidate, _, staging, verify = profiled_setup
    with pytest.raises(ValueError, match='selected edition pin'):
        with verify(candidate=replace(candidate, local_file_id='same-bytes-other-edition')):
            pytest.fail('Different edition was staged')
    moved = replace(candidate.content, path='/other/diagnostic.sfc')
    with pytest.raises(ValueError, match='selected edition pin'):
        with verify(candidate=replace(candidate, content=moved)):
            pytest.fail('Different resolved path was staged')
    unbound = replace(plan, candidate_sha256=None)
    with pytest.raises(ValueError, match='selected edition pin'):
        with verify(plan=unbound, expected_plan_sha256=unbound.sha256):
            pytest.fail('Unbound plan was staged')
    staging.backend.open_run.assert_not_called()


def test_profiled_stage_checks_request_even_with_a_matching_complete_pin(profiled_setup):
    plan, candidate, _, staging, verify = profiled_setup
    core = replace(candidate.core, size=candidate.core.size - 1)
    bad_core = replace(plan.request, selected_core=core, approved_build=replace(plan.request.approved_build, artifact=core))
    for request in (bad_core, replace(plan.request, content_sha256='1' * 64),
                    replace(plan.request, content_path='/d1/content/resolved.smc')):
        changed = replace(plan, request=request)
        with pytest.raises(ValueError, match='selected platform, content or core'):
            with verify(plan=changed, expected_plan_sha256=changed.sha256):
                pytest.fail('A mismatched private request was staged')
    staging.backend.open_run.assert_not_called()


@pytest.mark.parametrize('fault', ('short-size', 'missing-seal', 'foreign-path'))
def test_profiled_stage_rejects_wrong_backing_before_readback(profiled_setup, fault):
    _, _, _, staging, verify = profiled_setup

    def bad_stage(*args):
        backing = staging.stage(*args)
        if fault == 'short-size':
            return replace(backing, size=backing.size - 1)
        if fault == 'missing-seal':
            return replace(backing, sealed=False)
        return replace(backing, worker_path='/d1/core/foreign_libretro.so')

    staging.run.stage.side_effect = bad_stage
    with pytest.raises(ValueError, match='Invalid staged core backing object'):
        with verify():
            pytest.fail('Invalid profiled backing was admitted')
    staging.run.read_at.assert_not_called()
    assert staging.released == ['object-1']


def test_profiled_stage_preserves_candidate_and_readback_failure_cleanup(profiled_setup):
    plan, candidate, _, staging, verify = profiled_setup
    with pytest.raises(ValueError, match='explicit host sources'):
        with verify(core_file=plan.request.core_path):
            pytest.fail('A worker destination was used as a host path')
    staging.backend.open_run.assert_not_called()
    original = staging.sources[candidate.content.path]
    staging.sources[candidate.content.path] = b'x' * len(original)
    with pytest.raises(ValueError, match='Staged content SHA-256 does not match'):
        with verify():
            pytest.fail('Content substitution was admitted')
    assert staging.released == ['object-1', 'object-2']
    assert not staging.objects


def test_profiled_linux_backing_owns_exact_paths_and_lends_sealed_bytes(profiled_setup):
    plan, candidate, core_file, staging, verify = profiled_setup
    backend = LinuxStagingBackend(core_file=core_file, edition_file=candidate.content.path, profiled_plan=plan)
    with pytest.raises(ValueError, match='differs from its selected plan'):
        with backend.open_run(plan.request.run_id, '0' * 64):
            pytest.fail('Foreign profiled run was opened')
    with backend.open_run(plan.request.run_id, plan.sha256) as run:
        with pytest.raises(ValueError, match='outside the approved staging pair'):
            run.stage(candidate.content.path, '/d1/content/other.sfc', 16 * 1024 * 1024)
        with pytest.raises(ValueError, match='Invalid limit'):
            run.stage(core_file, plan.request.core_path, candidate.core.size - 1)

    with verify(backend=backend) as (run, receipt):
        with run.open_verified_source(receipt.core.backing) as descriptor:
            assert os.pread(descriptor, candidate.core.size, 0) == staging.sources[core_file]
        with run.open_verified_source(receipt.content.backing) as descriptor:
            assert os.pread(descriptor, receipt.content.backing.size, 0) == staging.sources[candidate.content.path]
    with pytest.raises(RuntimeError, match='run is closed'):
        run.observe(plan.request.core_path)
