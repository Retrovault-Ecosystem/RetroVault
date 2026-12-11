from dataclasses import replace
from unittest.mock import Mock

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.profiled_request import ProfiledCoreRequest
from services.libretro_runtime.save_storage import (
    DirectSaveBinding, DirectSaveSession, DirectSaveStore, SavePublicationUncertain,
)


SNES = 'platform.nintendo.snes'
EDITION = 'local-file:explicit-edition'


def selection(*, member='', cache='/cache/first'):
    source = '/library/selected.7z' if member else '/library/game.sfc'
    path = f'{cache}/{member}' if member else source
    content = ResolvedContent(source, member, path, 'a' * 64)
    core = PinnedCoreArtifact('snes9x_libretro.so', 1024, 'b' * 64)
    return select_direct_candidate(
        SNES, {'rom': source, 'local_file_id': EDITION}, content, core, archive_member=member,
    )


def plan_for(candidate, *, run_id='first-run', admission='d' * 64):
    request = ProfiledCoreRequest(
        run_id=run_id, platform_id=candidate.platform_id, selected_core=candidate.core,
        approved_build=CoreBuildPin(candidate.core, candidate.profile.source_commit, 'c' * 64),
        core_path=f'/d1/core/{candidate.core.filename}', content_path='/d1/content/fixture.sfc',
        content_sha256=candidate.content.sha256, expected_library_version='fixture-version',
        expected_options=(('fixture-option', 'enabled'), ('fixture-audio', 'enabled')),
    )
    return candidate.bind_profiled_plan(
        request, runtime_tree_sha256='e' * 64, worker_source_sha256='f' * 64,
        admission_receipt_sha256=admission,
    )


def binding(candidate, plan):
    return DirectSaveBinding.from_profiled_plan(candidate, plan, expected_plan_sha256=plan.sha256)


def test_save_bytes_round_trip_across_runs_and_archive_cache_paths(tmp_path):
    root = tmp_path / 'host-exclusive'
    root.mkdir(mode=0o700)
    store = DirectSaveStore(root)
    candidate = selection(member='Edition B/game.sfc')
    first_plan = plan_for(candidate)
    first = DirectSaveSession(store, candidate, first_plan, expected_plan_sha256=first_plan.sha256)
    first_scope = {'run_id': first_plan.request.run_id, 'plan_sha256': first_plan.sha256}
    assert first.load(kind='sram', **first_scope) is None
    assert not list(root.iterdir())
    first.publish(b'sram bytes', kind='sram', **first_scope)
    first.publish(b'state bytes', kind='state', slot=7, **first_scope)

    relocated = selection(member='Edition B/game.sfc', cache='/cache/next')
    second_plan = plan_for(relocated, run_id='second-run', admission='9' * 64)
    second = DirectSaveSession(store, relocated, second_plan, expected_plan_sha256=second_plan.sha256)
    second_scope = {'run_id': second_plan.request.run_id, 'plan_sha256': second_plan.sha256}
    assert first_plan.sha256 != second_plan.sha256
    assert candidate.sha256 != relocated.sha256
    assert second.load(kind='sram', **second_scope) == b'sram bytes'
    assert second.load(kind='state', slot=7, **second_scope) == b'state bytes'
    assert second.load(kind='state', slot=8, **second_scope) is None


@pytest.mark.parametrize('expected', ['', None, '0' * 64])
def test_rejects_unpinned_plan_before_store_access(expected):
    candidate = selection()
    store = Mock(spec=DirectSaveStore)
    with pytest.raises(ValueError, match='independently approved'):
        DirectSaveSession(store, candidate, plan_for(candidate), expected_plan_sha256=expected)
    assert not store.mock_calls


@pytest.mark.parametrize('candidate_sha256', [None, '0' * 64])
def test_rejects_unbound_or_different_candidate_even_with_matching_plan_digest(candidate_sha256):
    candidate = selection()
    plan = replace(plan_for(candidate), candidate_sha256=candidate_sha256)
    with pytest.raises(ValueError, match='does not bind the selected candidate'):
        binding(candidate, plan)


@pytest.mark.parametrize('field', ['core', 'content', 'suffix'])
def test_rejects_conflicting_request_even_when_plan_and_candidate_digests_match(field):
    candidate = selection()
    plan = plan_for(candidate)
    request = plan.request
    if field == 'core':
        artifact = replace(request.selected_core, sha256='0' * 64)
        request = replace(request, selected_core=artifact,
                          approved_build=replace(request.approved_build, artifact=artifact))
    elif field == 'content':
        request = replace(request, content_sha256='0' * 64)
    else:
        request = replace(request, content_path='/d1/content/fixture.smc')
    with pytest.raises(ValueError, match='differs from the selected platform, content or core'):
        binding(candidate, replace(plan, request=request))


def test_save_compatibility_tracks_selected_archive_member_runtime_build_and_options():
    candidate = selection(member='Edition B/game.sfc')
    plan = plan_for(candidate)
    original = binding(candidate, plan)
    same_options = replace(plan.request, expected_options=tuple(reversed(plan.request.expected_options)))
    assert binding(candidate, replace(plan, request=same_options)) == original
    changes = (
        replace(plan, runtime_tree_sha256='9' * 64),
        replace(plan, worker_source_sha256='9' * 64),
        replace(plan, request=replace(plan.request, approved_build=replace(
            plan.request.approved_build, manifest_sha256='9' * 64,
        ))),
        replace(plan, request=replace(plan.request, expected_library_version='other-version')),
        replace(plan, request=replace(plan.request, expected_options=(('fixture-option', 'disabled'),))),
    )
    assert all(binding(candidate, changed) != original for changed in changes)
    another = selection(member='Edition A/game.sfc')
    assert binding(another, plan_for(another)) != original


@pytest.mark.parametrize(('run_id', 'plan_sha256'), [('wrong-run', None), (None, '0' * 64)])
def test_wrong_live_scope_cannot_reach_store(run_id, plan_sha256):
    candidate = selection()
    plan = plan_for(candidate)
    store = Mock(spec=DirectSaveStore)
    session = DirectSaveSession(store, candidate, plan, expected_plan_sha256=plan.sha256)
    scope = {'run_id': run_id or plan.request.run_id, 'plan_sha256': plan_sha256 or plan.sha256}
    with pytest.raises(ValueError, match='does not match the admitted'):
        session.load(kind='state', slot=4, **scope)
    with pytest.raises(ValueError, match='does not match the admitted'):
        session.publish(b'forged state', kind='state', slot=4, **scope)
    assert not store.mock_calls


def test_ambiguous_publication_propagates_without_an_automatic_retry():
    candidate = selection()
    plan = plan_for(candidate)
    store = Mock(spec=DirectSaveStore)
    failure = SavePublicationUncertain('sync outcome unknown')
    store.store.side_effect = failure
    session = DirectSaveSession(store, candidate, plan, expected_plan_sha256=plan.sha256)
    with pytest.raises(SavePublicationUncertain) as observed:
        session.publish(b'new state', run_id=plan.request.run_id, plan_sha256=plan.sha256, kind='sram')
    assert observed.value is failure
    store.store.assert_called_once_with(binding(candidate, plan), 'sram', b'new state', slot=None)
