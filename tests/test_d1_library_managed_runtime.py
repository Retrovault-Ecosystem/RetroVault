from dataclasses import replace
from hashlib import sha256
from pathlib import PurePosixPath

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.library_runtime import (
    ManagedLibraryRuntime, ManagedReservationUncertain, ManagedSaveLeaseReceipt, ManagedSaveResult,
    ManagedStart, ManagedTerminal,
)
from services.libretro_runtime.profiled_request import ProfiledCoreRequest
from services.libretro_runtime.save_storage import (
    DirectSaveBinding, DirectSaveStore, SaveIntegrityError, SavePublicationUncertain,
)
from services.libretro_runtime.worker_persistence import SaveBinding, SavePayload, SaveResult, StartupSramReceipt


SNES = 'platform.nintendo.snes'
PLATFORMS = (('platform.nintendo.nes', '.nes'), (SNES, '.sfc'), ('platform.sega.genesis', '.md'))


def selection(platform=SNES, suffix='.sfc'):
    profile = core_profile_for(platform)
    path = '/library/fixture' + suffix
    artifact = PinnedCoreArtifact(profile.filename, 1024, '1' * 64)
    content = ResolvedContent(path, '', path, '2' * 64)
    return select_direct_candidate(platform, {'rom': path, 'local_file_id': 'local-file:fixture'}, content, artifact)


def receipt(result):
    return ManagedSaveResult(result, result.sha256)


class FakeManagedRun:
    worker_pid = 12345

    def __init__(self, candidate, sequence):
        request = ProfiledCoreRequest(
            f'run-{sequence}', candidate.platform_id, candidate.core,
            CoreBuildPin(candidate.core, candidate.profile.source_commit, '3' * 64),
            f'/d1/core/{candidate.core.filename}', '/d1/content/fixture' + PurePosixPath(candidate.content.path).suffix,
            candidate.content.sha256, 'reviewed-1.0', (),
        )
        self.plan = candidate.bind_profiled_plan(
            request, runtime_tree_sha256='4' * 64, worker_source_sha256='5' * 64, admission_receipt_sha256='6' * 64,
        )
        self.plan_sha256 = self.plan.sha256
        self.binding = SaveBinding(request.run_id, self.plan_sha256)
        self.starts = []
        self.commands = []
        self.stop_calls = 0
        self.terminal_record = None
        self.finalizations = []
        self.lease_reads = 0
        self.lease_readback = None
        self.lose_lease_response = False
        self.substitute_request = False
        self.substitute_restore = False

    def start(self, sram, deadline_ns):
        self.starts.append(sram)
        expected = StartupSramReceipt.from_record(sram)
        return ManagedStart(self.binding, self.worker_pid, '7' * 64, expected.restored_sram_sha256,
                            '0' * 64 if self.substitute_restore else expected.sha256)

    def command(self, command, deadline_ns):
        self.commands.append(command)
        payload = SavePayload.from_bytes(b'state fixture') if command.operation == 'SAVE_STATE' else None
        request_pin = '8' * 64 if self.substitute_request else command.sha256
        return receipt(SaveResult(self.binding, command.sequence, command.operation, command.slot, 'OK', payload,
                                  request_pin))

    def request_stop(self, deadline_ns):
        self.stop_calls += 1
        return True

    def terminal(self, deadline_ns=None):
        return self.terminal_record

    def finalize_save(self, verdict, deadline):
        self.finalizations.append(verdict)
        if self.lose_lease_response:
            raise TimeoutError('Save release acknowledgment was lost.')
        return self.expected_release()

    def expected_release(self):
        return ManagedSaveLeaseReceipt(self.binding, self.worker_pid, self.finalizations[-1].sha256, '8' * 64)

    def read_save_finalization(self, deadline_ns=None):
        self.lease_reads += 1
        return self.lease_readback

    def finish(self, *, exit_status=0):
        sram = SaveResult(self.binding, len(self.commands) + 1, 'FINAL_SRAM', None, 'OK',
                          SavePayload.from_bytes(b'cartridge save'))
        self.terminal_record = ManagedTerminal(self.binding, self.worker_pid, 'STOPPED', exit_status, 16, (),
                                               True, '9' * 64, receipt(sram))


class FakeManagedAuthority:
    def __init__(self, candidate):
        self.artifact = candidate.core
        self.runs = []
        self.bad_plan = False
        self.reservation_uncertain = False
        self.bad_restore = False

    def approved_core(self, platform):
        return self.artifact

    def reserve(self, candidate, deadline_ns):
        if self.reservation_uncertain:
            raise ManagedReservationUncertain('Reservation ownership is ambiguous.')
        run = FakeManagedRun(candidate, len(self.runs) + 1)
        if self.bad_plan:
            run.plan_sha256 = '0' * 64
        run.substitute_restore = self.bad_restore
        self.runs.append(run)
        return run


@pytest.fixture
def store(tmp_path):
    path = tmp_path / 'private'
    path.mkdir(mode=0o700)
    return DirectSaveStore(path)


@pytest.mark.parametrize(('platform', 'suffix'), PLATFORMS)
def test_launch_state_and_sram_reuse_one_selected_run_identity(store, platform, suffix):
    candidate = selection(platform, suffix)
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.approved_core(platform) == candidate.core
    assert runtime.launch(candidate)['success'] is True
    first = authority.runs[0]
    assert runtime.active_process is first and runtime.process_running()
    assert first.starts[0].payload is None
    assert not runtime.load_state(2) and first.commands == []
    assert runtime.save_state(2) and runtime.load_state(2)
    assert [command.sequence for command in first.commands] == [1, 2]
    assert first.commands[1].payload.data == b'state fixture'
    assert first.commands[1].payload.sha256 == sha256(b'state fixture').hexdigest()
    assert runtime.stop() and runtime.stop() and first.stop_calls == 1
    first.finish()
    assert not runtime.process_running()
    assert first.finalizations[0].publication == 'PUBLISHED'
    assert first.finalizations[0].save_receipt_sha256 == first.terminal_record.sram.receipt_sha256
    runtime.clear_exited_process()
    assert runtime.active_process is None
    assert runtime.launch(candidate)['success'] is True
    second = authority.runs[1]
    assert second.starts[0].payload.data == b'cartridge save'
    assert second.binding.run_id != first.binding.run_id
    assert runtime.load_state(2) and second.commands[0].sequence == 1


def test_no_setup_or_core_download_when_authority_or_installed_pin_is_absent(store):
    candidate = selection()
    runtime = ManagedLibraryRuntime()
    assert runtime.launch(candidate)['success'] is False
    assert runtime.active_process is None
    refused = runtime.last_error
    runtime.shutdown()
    assert runtime.last_error == refused
    authority = FakeManagedAuthority(candidate)
    authority.artifact = None
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    with pytest.raises(ValueError, match='Request the optional core'):
        runtime.approved_core(candidate.platform_id)
    assert not runtime.launch(candidate)['success'] and authority.runs == []


def test_unpinned_admission_requests_owned_stop_before_core_start(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    authority.bad_plan = True
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    outcome = runtime.launch(candidate)
    assert not outcome['success'] and 'independently approved' in outcome['error']
    run = authority.runs[0]
    assert run.starts == [] and run.stop_calls == 1 and runtime.active_process is run
    assert not runtime.launch(candidate)['success'] and len(authority.runs) == 1


def test_ambiguous_reservation_does_not_dispatch_new_attempt(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    authority.reservation_uncertain = True
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert 'ambiguous' in runtime.launch(candidate)['error'] and runtime.process_running()
    authority.reservation_uncertain = False
    assert not runtime.launch(candidate)['success'] and authority.runs == []


def test_result_substitution_consumes_sequence_and_disables_final_sram(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    first = authority.runs[0]
    first.substitute_request = True
    with pytest.raises(ValueError, match='receipt differs'):
        runtime.save_state(0)
    with pytest.raises(ValueError, match='healthy managed'):
        runtime.save_state(0)
    assert len(first.commands) == 1
    first.finish()
    assert not runtime.process_running()
    assert first.finalizations[0].publication == 'WITHHELD'
    assert 'Final cartridge save withheld after unresolved save-state operation' in runtime.last_error
    assert runtime.launch(candidate)['success']
    assert authority.runs[1].starts[0].payload is None and not runtime.load_state(0)


def test_nonzero_exit_withholds_sram_after_owned_cleanup(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    first = authority.runs[0]
    first.finish(exit_status=1)
    assert not runtime.process_running() and 'clean worker terminal' in runtime.last_error
    assert first.finalizations[0].publication == 'WITHHELD'
    assert runtime.launch(candidate)['success']
    assert authority.runs[1].starts[0].payload is None


def test_other_workers_terminal_does_not_release_current_ownership(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    run = authority.runs[0]
    run.finish()
    exact = run.terminal_record
    run.terminal_record = replace(exact, worker_pid=run.worker_pid + 1)
    assert runtime.process_running() and runtime.active_process is run
    assert not runtime.launch(candidate)['success'] and len(authority.runs) == 1
    run.terminal_record = exact
    assert not runtime.process_running()


def test_missing_startup_sram_ack_stops_owned_worker_without_accepting_ready(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    authority.runs[0].finish()
    assert not runtime.process_running()
    authority.bad_restore = True
    result = runtime.launch(candidate)
    run = authority.runs[1]
    assert not result['success'] and 'startup SRAM' in result['error']
    assert run.starts[0].payload.data == b'cartridge save' and run.stop_calls == 1


def test_terminal_publication_uncertainty_surfaces_without_retry(store, monkeypatch):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    calls = []

    def fail(*args, **kwargs):
        calls.append(args)
        raise SavePublicationUncertain('durability unconfirmed')

    monkeypatch.setattr(store, 'store', fail)
    authority.runs[0].finish()
    assert not runtime.process_running() and not runtime.process_running()
    with pytest.raises(SavePublicationUncertain, match='durability unconfirmed'):
        runtime.shutdown()
    assert len(calls) == 1 and runtime.active_process is None and runtime.last_error == 'durability unconfirmed'
    assert authority.runs[0].finalizations[0].publication == 'UNCERTAIN'


@pytest.mark.parametrize('existing', [False, True])
def test_external_progress_during_play_is_not_overwritten_on_exit(store, existing):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    if existing:
        assert runtime.launch(candidate)['success']
        authority.runs[-1].finish()
        assert not runtime.process_running()
    assert runtime.launch(candidate)['success']
    run = authority.runs[-1]
    binding = DirectSaveBinding.from_profiled_plan(candidate, run.plan, expected_plan_sha256=run.plan_sha256)
    store.store(binding, 'sram', b'another game just saved')
    run.finish()
    assert not runtime.process_running()
    assert run.finalizations[0].publication == 'WITHHELD'
    assert 'changed' in runtime.last_error
    assert store.load(binding, 'sram') == b'another game just saved'


@pytest.mark.parametrize('existing', [False, True])
def test_concurrent_save_of_same_slot_while_waiting_for_worker(store, monkeypatch, existing):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    run = authority.runs[0]
    binding = DirectSaveBinding.from_profiled_plan(candidate, run.plan, expected_plan_sha256=run.plan_sha256)
    if existing:
        assert runtime.save_state(5)
    command = run.command

    def save_between_dispatch_and_response(*args):
        store.store(binding, 'state', b'another slot save', slot=5)
        return command(*args)

    with monkeypatch.context() as patch:
        patch.setattr(run, 'command', save_between_dispatch_and_response)
        with pytest.raises(SaveIntegrityError, match='changed'):
            runtime.save_state(5)
    assert store.load(binding, 'state', slot=5) == b'another slot save'
    assert runtime.load_state(5)
    assert run.commands[-1].payload.data == b'another slot save'
    assert runtime.save_state(5)
    run.finish()
    assert not runtime.process_running()
    assert run.finalizations[0].publication == 'PUBLISHED'


def test_lost_lease_response_blocks_relaunch_and_never_repeats_publication_or_finalization(store, monkeypatch):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    run = authority.runs[0]
    original = store.store
    publications = []

    def record(*args, **kwargs):
        publications.append(args)
        assert run.finalizations == []
        return original(*args, **kwargs)

    monkeypatch.setattr(store, 'store', record)
    run.lose_lease_response = True
    run.finish()
    assert runtime.process_running() and runtime.active_process is run
    assert 'save lease remains owned' in runtime.last_error
    with pytest.raises(ValueError, match='healthy managed'):
        runtime.save_state(0)
    assert run.commands == []
    assert not runtime.launch(candidate)['success'] and len(authority.runs) == 1
    assert not runtime.stop() and run.stop_calls == 0
    run.lease_readback = replace(run.expected_release(), finalization_sha256='0' * 64)
    assert runtime.process_running()
    run.lease_readback = run.expected_release()
    assert not runtime.process_running() and run.lease_reads > 0
    assert len(publications) == len(run.finalizations) == 1


def test_finalization_follows_explicit_unavailable_sram(store, monkeypatch):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    run = authority.runs[0]

    def unexpected_save(*args, **kwargs):
        pytest.fail('Unavailable cartridge SRAM was published')

    monkeypatch.setattr(store, 'store', unexpected_save)
    run.finish()
    unavailable = replace(run.terminal_record.sram.result, status='UNAVAILABLE', payload=None)
    run.terminal_record = replace(run.terminal_record, sram=receipt(unavailable))
    assert not runtime.process_running()
    assert run.finalizations[0].publication == 'UNAVAILABLE'
    assert run.finalizations[0].save_receipt_sha256 == unavailable.sha256


def test_missing_final_sram_after_restore_reports_and_preserves_previous_save(store):
    candidate = selection()
    authority = FakeManagedAuthority(candidate)
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    assert runtime.launch(candidate)['success']
    authority.runs[0].finish()
    assert not runtime.process_running()
    assert runtime.launch(candidate)['success']
    second = authority.runs[1]
    assert second.starts[0].payload.data == b'cartridge save'
    second.finish()
    unavailable = replace(second.terminal_record.sram.result, status='UNAVAILABLE', payload=None)
    second.terminal_record = replace(second.terminal_record, sram=receipt(unavailable))
    assert not runtime.process_running() and 'previous save was preserved' in runtime.last_error
    assert runtime.launch(candidate)['success']
    assert authority.runs[2].starts[0].payload.data == b'cartridge save'
