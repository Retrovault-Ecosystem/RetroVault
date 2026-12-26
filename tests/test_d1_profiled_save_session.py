from dataclasses import replace
from hashlib import sha256
from unittest.mock import Mock

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.profiled_request import ProfiledCoreRequest
from services.libretro_runtime.save_storage import (
    _DESKTOP_SAVE_PREDECESSORS,
    DirectSaveBinding, DirectSaveSession, DirectSaveStore, SaveIntegrityError, SavePublicationUncertain,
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


@pytest.mark.parametrize('kind,slot', [('sram', None), ('state', 7)])
def test_desktop_playtime_update_reads_exact_predecessor_without_overwriting_it(tmp_path, kind, slot):
    from services.libretro_runtime import desktop_sandbox

    candidate = selection()
    plan = plan_for(candidate)
    old = replace(plan, runtime_tree_sha256='12505eeaf551e1369ec0e53a5ac65d6624f0ce00e598ee73041b7ca041627b5d',
                  worker_source_sha256='fdce145960c9f9bf95731ec4898ea8b6f3e91613a120299b27d996e28bdf1048')
    current = replace(plan, runtime_tree_sha256=sha256(desktop_sandbox._runtime()).hexdigest(),
                      worker_source_sha256=sha256((desktop_sandbox._ROOT / 'desktop_worker.py').read_bytes()).hexdigest())
    root = tmp_path/'private'
    root.mkdir(mode=0o700)
    store = DirectSaveStore(root)
    original = binding(candidate, old)
    assert original != binding(candidate, current)
    store.store(original, kind, b'old', slot=slot)
    original_path, = root.glob('*/*.bin')
    original_bytes = original_path.read_bytes()

    def session(p):
        return DirectSaveSession(store, candidate, p, expected_plan_sha256=p.sha256)

    def scope(p):
        return dict(run_id=p.request.run_id, plan_sha256=p.sha256, kind=kind, slot=slot)

    for other in (replace(current, runtime_tree_sha256=old.runtime_tree_sha256),
                  replace(current, worker_source_sha256=old.worker_source_sha256),
                  replace(current, request=replace(current.request, expected_options=(('changed', 'yes'),)))):
        assert session(other).load(**scope(other)) is None
    updated = session(current)
    with pytest.raises(ValueError, match='admitted'):
        updated.load(**scope(old))
    assert updated.load(**scope(current)) == b'old'
    assert list(root.glob('*/*.bin')) == [original_path]
    updated.publish(b'new', **scope(current))
    assert session(current).load(**scope(current)) == b'new'
    assert store.load(original, kind, slot=slot) == b'old'
    assert original_path.read_bytes() == original_bytes
    fresh, = set(root.glob('*/*.bin')) - {original_path}
    fresh.write_bytes(b'corrupt')
    with pytest.raises(SaveIntegrityError):
        updated.load(**scope(current))


@pytest.mark.parametrize('existed', [True, False])
@pytest.mark.parametrize('kind,slot', [('sram', None), ('state', 7)])
@pytest.mark.parametrize('pair', _DESKTOP_SAVE_PREDECESSORS)
def test_first_write_cannot_shadow_later_predecessor_progress(tmp_path, existed, kind, slot, pair):
    from services.libretro_runtime import save_storage

    candidate = selection()
    plan = plan_for(candidate)
    tree, worker = pair
    current = replace(plan, runtime_tree_sha256=tree, worker_source_sha256=worker)
    prior_tree, prior_worker = save_storage._DESKTOP_SAVE_PREDECESSORS[tree, worker]
    prior = binding(candidate, replace(plan, runtime_tree_sha256=prior_tree, worker_source_sha256=prior_worker))
    root = tmp_path/'private'
    root.mkdir(mode=0o700)
    store = DirectSaveStore(root)
    if existed:
        store.store(prior, kind, b'initial', slot=slot)
    active = DirectSaveSession(store, candidate, current, expected_plan_sha256=current.sha256)
    scope = dict(run_id=current.request.run_id, plan_sha256=current.sha256, kind=kind, slot=slot)
    if slot is None:
        assert active.load(**scope) == (b'initial' if existed else None)
    else:
        active.prepare_state(**scope)
    store.store(prior, kind, b'newest', slot=slot)
    with pytest.raises(SaveIntegrityError, match='another session'):
        active.publish(b'older', **scope)
    assert store.load(binding(candidate, current), kind, slot=slot) is None
    assert store.load(prior, kind, slot=slot) == b'newest'
    assert not list(root.rglob('*.partial'))


@pytest.mark.parametrize('kind,slot', [('sram', None), ('state', 3)])
def test_empty_intermediate_slot_created_after_old_save_is_read(tmp_path, kind, slot):
    from services.libretro_runtime import desktop_sandbox

    candidate = selection()
    tree = sha256(desktop_sandbox._runtime()).hexdigest()
    worker = sha256((desktop_sandbox._ROOT / 'desktop_worker.py').read_bytes()).hexdigest()
    pairs = [(tree, worker)]
    while pairs[-1] in _DESKTOP_SAVE_PREDECESSORS:
        previous = _DESKTOP_SAVE_PREDECESSORS[pairs[-1]]
        assert previous not in pairs
        pairs.append(previous)
    assert len(pairs) >= 3
    plans = [replace(plan_for(candidate), runtime_tree_sha256=t, worker_source_sha256=s) for t, s in pairs]
    current = plans[0]
    root = tmp_path/'private'
    root.mkdir(mode=0o700)
    store = DirectSaveStore(root)
    original = binding(candidate, plans[-1])
    middle = binding(candidate, plans[1])
    store.store(original, kind, b'original', slot=slot)
    active = DirectSaveSession(store, candidate, current, expected_plan_sha256=current.sha256)
    scope = dict(run_id=current.request.run_id, plan_sha256=current.sha256, kind=kind, slot=slot)
    assert active.load(**scope) == b'original'
    store.store(middle, kind, b'newer', slot=slot)
    with pytest.raises(SaveIntegrityError, match='another session'):
        active.publish(b'older', **scope)
    assert store.load(binding(candidate, current), kind, slot=slot) is None
    assert store.load(middle, kind, slot=slot) == b'newer'
    assert store.load(original, kind, slot=slot) == b'original'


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
