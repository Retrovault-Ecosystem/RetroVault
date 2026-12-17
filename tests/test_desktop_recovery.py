"""Disposable stores and mocked unit observations only."""
from dataclasses import asdict, replace
import fcntl
from hashlib import sha256
import os
from time import monotonic_ns
from unittest.mock import Mock
from uuid import uuid4

import pytest

from services.libretro_runtime import desktop_recovery as recovery
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.desktop_sandbox import TrialTicket
from services.libretro_runtime.library_admission import LibraryTicket, canonical, document
from services.libretro_runtime.library_lease import EditionLease
from services.libretro_runtime.library_runtime import ManagedSaveFinalization, ManagedSaveLeaseReceipt
from services.libretro_runtime.worker_persistence import SaveBinding


def _create(path, data):
    with os.fdopen(os.open(path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600), 'wb') as stream:
        stream.write(data)


def _candidate(edition='local-file:001'):
    path = '/library/test.nes'
    return select_direct_candidate(
        'platform.nintendo.nes', dict(rom=path, local_file_id=edition),
        ResolvedContent(path, '', path, '1'*64), PinnedCoreArtifact('fceumm_libretro.so', 500, '2'*64),
    )


class Store:
    def __init__(self, root):
        self.root = root
        for name in ['sessions', 'leases', 'saves']:
            (root/name).mkdir(mode=0o700)
        self.existing = root/'saves'/'preserved-test'
        self.existing.write_bytes(b'battery')
        self.inode = self.existing.stat().st_ino
        self.inactive = Mock(return_value=True)
        self.candidate = _candidate()
        self.ticket = self.new_ticket()
        self.session = self.root/'sessions'/self.ticket.run_id
        self.owner = self.lease()
        self.leases = [self.owner]

    def lease(self):
        instance = recovery.TrialLease(self.root)
        if hasattr(self, 'leases'):
            self.leases.append(instance)
        return instance

    def new_ticket(self, candidate=None):
        selected = candidate or self.candidate
        ticket = TrialTicket(uuid4().hex, str(uuid4()), selected.sha256, '3'*64, '4'*64, '5'*64, 'play')
        session = self.root/'sessions'/ticket.run_id
        session.mkdir(mode=0o700)
        _create(session/'held.json', canonical(dict(
            ticket=ticket.sha256, pid=123, unit=recovery.desktop_sandbox.unit_name(ticket.run_id),
            invocation=uuid4().hex, plan='6'*64, platform=selected.platform_id, content=selected.content.sha256,
            core=selected.core.sha256)))
        return ticket

    def start(self):
        self.owner.acquire(self.candidate, self.ticket)
        self.active = next((self.root/'leases').glob('*/active'))
        self.intent = self.active.read_bytes()
        self.archive = self.active.with_name(self.ticket.run_id + '.intent')
        self.done = self.active.with_name(self.ticket.run_id + '.done')
        assert (self.session/'trial-ticket.json').read_bytes() == canonical(asdict(self.ticket))

    def interrupt(self):
        self.start()
        self.owner.close()

    def final(self, status='PUBLISHED'):
        bound = SaveBinding(self.ticket.run_id, '6'*64)
        verdict = ManagedSaveFinalization(bound, 123, '7'*64, status, '8'*64)
        raw = canonical(dict(ticket=self.ticket.sha256, verdict=asdict(verdict), sha256=verdict.sha256))
        _create(self.session/'finalization.json', raw)
        receipt = ManagedSaveLeaseReceipt(bound, 123, verdict.sha256, sha256(raw).hexdigest())
        self.release_bytes = canonical(dict(
            intent=document(self.intent), verdict=asdict(verdict), receipt=asdict(receipt)))
        return verdict, receipt

    def resume(self):
        successor = self.lease()
        ticket = self.new_ticket()
        deadline = monotonic_ns() + 1_000_000_000
        successor.acquire(self.candidate, ticket, deadline)
        self.inactive.assert_called_once_with(self.ticket.run_id, deadline)
        assert self.archive.read_bytes() == self.intent
        assert document(self.active.read_bytes())['ticket'] == ticket.sha256
        assert document((self.session/'trial-recovery.json').read_bytes()) == successor.recovered
        return successor.recovered


@pytest.fixture
def store(tmp_path, monkeypatch):
    result = Store(tmp_path)
    monkeypatch.setattr(recovery.desktop_sandbox, 'inactive', result.inactive)
    yield result
    for lease in result.leases:
        lease.close()
    assert result.existing.read_bytes() == b'battery' and result.existing.stat().st_ino == result.inode
    assert list((result.root/'saves').iterdir()) == [result.existing]


def test_release_unlocks_only_after_confirmed_readback(store):
    store.start()
    verdict, receipt = store.final()
    directory = os.open(store.session, os.O_DIRECTORY)
    try:
        with pytest.raises(BlockingIOError):
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError):
            store.owner.release(store.ticket, verdict, replace(receipt, release_evidence_sha256='9'*64))
        with pytest.raises(BlockingIOError):
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert not store.done.exists() and store.active.read_bytes() == store.intent
        store.owner.release(store.ticket, verdict, receipt)
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert store.owner.read_back(store.ticket, receipt) == receipt
        with pytest.raises(ValueError):
            store.owner.read_back(replace(store.ticket, boot=str(uuid4())), receipt)
    finally:
        os.close(directory)
    assert store.archive.read_bytes() == store.intent and store.done.read_bytes() == store.release_bytes
    assert not store.active.exists()
    store.lease().acquire(store.candidate, store.new_ticket())
    store.inactive.assert_not_called()


def test_active_publisher_cannot_be_recovered_even_if_worker_exited(store):
    store.start()
    with pytest.raises(BlockingIOError):
        store.lease().acquire(store.candidate, store.new_ticket())
    store.inactive.assert_not_called()
    assert store.active.read_bytes() == store.intent


def test_interrupted_session_held_until_next_explicit_launch_of_same_edition(store):
    store.interrupt()
    other = _candidate('local-file:002')
    store.lease().acquire(other, store.new_ticket(other))
    store.inactive.assert_not_called()
    assert store.active.read_bytes() == store.intent
    recovered = store.resume()
    assert recovered['status'] == 'INCOMPLETE' and recovered['publication'] == 'UNKNOWN'
    assert not store.done.exists()


@pytest.mark.parametrize('observation', [False, 1, None, TimeoutError(), RuntimeError()])
def test_active_or_ambiguous_service_fails_closed(store, observation):
    store.interrupt()
    if isinstance(observation, Exception):
        store.inactive.side_effect = observation
    else:
        store.inactive.return_value = observation
    with pytest.raises((RuntimeError, TimeoutError)):
        store.lease().acquire(store.candidate, store.new_ticket())
    assert store.active.read_bytes() == store.intent and not store.archive.exists()
    assert not (store.session/'trial-recovery.json').exists()


def test_system_manager_lease_is_never_recovered(store):
    system = LibraryTicket(uuid4().hex, str(uuid4()), str(uuid4()), '1'*64, '2'*64, '3'*64, '4'*64,
                           '5'*64, '6'*64, store.candidate.sha256, '7'*64)
    EditionLease(store.root/'leases').acquire(store.candidate, system)
    active = next((store.root/'leases').glob('*/active'))
    original = active.read_bytes()
    with pytest.raises(RuntimeError, match='non-trial'):
        store.owner.acquire(store.candidate, store.ticket)
    assert active.read_bytes() == original and not list(active.parent.glob('*.intent'))
    store.inactive.assert_not_called()


@pytest.mark.parametrize('point', ['before-done', 'empty', 'prefix', 'done', 'hardlinked'])
def test_interruption_at_each_publication_boundary(store, point):
    store.interrupt()
    store.final('UNCERTAIN')
    if point != 'before-done':
        length = {'empty': 0, 'prefix': 100}.get(point, len(store.release_bytes))
        original = store.release_bytes[:length]
        _create(store.done, original)
    if point == 'hardlinked':
        os.link(store.active, store.archive)
    recovered = store.resume()
    assert recovered['status'] == 'INCOMPLETE'
    expected = {'before-done': 'ABSENT', 'empty': 'PARTIAL', 'prefix': 'PARTIAL'}
    assert recovered['release_record'] == expected.get(point, 'VERIFIED')
    assert recovered['publication'] == 'UNCERTAIN'
    if point != 'before-done':
        assert store.done.read_bytes() == original
        assert recovered['done_sha256'] == sha256(original).hexdigest()
    else:
        assert not store.done.exists()


@pytest.mark.parametrize('fault', ['ticket', 'done', 'foreign-finalization', 'missing-finalization', 'archive',
                                  'unrelated-link', 'hardlink-ticket', 'symlink-ticket', 'old-recovery'])
def test_conflicting_or_untrusted_records_preserve_active_lease(store, fault):
    store.interrupt()
    copy = store.session/'trial-ticket.json'
    if fault == 'ticket':
        copy.write_bytes(canonical(asdict(replace(store.ticket, boot=str(uuid4())))))
    elif fault == 'done':
        store.final()
        _create(store.done, store.release_bytes[:80] + b'wrong')
    elif fault == 'foreign-finalization':
        store.final()
        path = store.session/'finalization.json'
        path.write_bytes(canonical({**document(path.read_bytes()), 'ticket': '1'*64}))
    elif fault == 'missing-finalization':
        _create(store.done, b'partial')
    elif fault == 'archive':
        _create(store.archive, store.intent)
    elif fault == 'unrelated-link':
        os.link(store.active, store.root/'unrelated')
    elif fault == 'hardlink-ticket':
        os.link(copy, store.root/'untrusted')
    elif fault == 'symlink-ticket':
        copy.rename(store.root/'elsewhere')
        copy.symlink_to(store.root/'elsewhere')
    elif fault == 'old-recovery':
        _create(store.session/'trial-recovery.json', b'{}\n')
    with pytest.raises((OSError, ValueError)):
        store.lease().acquire(store.candidate, store.new_ticket())
    assert store.active.read_bytes() == store.intent


def test_recovery_interruption_after_link_can_resume_without_replacing_marker(store, monkeypatch):
    store.interrupt()
    remove = os.unlink

    def interrupted(path, **kwargs):
        if path.startswith('.retiring-'):
            raise OSError('synthetic unlink error')
        return remove(path, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(recovery.os, 'unlink', interrupted)
        with pytest.raises(OSError, match='synthetic'):
            store.lease().acquire(store.candidate, store.new_ticket())
    marker = store.session/'trial-recovery.json'
    evidence = marker.read_bytes()
    inode = marker.stat().st_ino
    store.inactive.reset_mock()
    assert store.resume()['status'] == 'INCOMPLETE'
    assert marker.read_bytes() == evidence and marker.stat().st_ino == inode


@pytest.mark.parametrize('which', ['ticket', 'held', 'folder', 'lease'])
def test_same_byte_replacement_during_inactivity_query_never_clears_active(store, which):
    store.interrupt()

    def change(*args):
        if which == 'folder':
            store.session.rename(store.root/'original')
            store.session.mkdir(mode=0o700)
        else:
            file = {'ticket': store.session/'trial-ticket.json',
                    'held': store.session/'held.json', 'lease': store.active}[which]
            _create(store.root/'replacement', file.read_bytes())
            os.replace(store.root/'replacement', file)
        return True

    store.inactive.side_effect = change
    with pytest.raises(ValueError, match='changed'):
        store.lease().acquire(store.candidate, store.new_ticket())
    assert store.active.read_bytes() == store.intent and not store.archive.exists()


@pytest.mark.parametrize('recovery_path', [False, True])
def test_new_active_at_retirement_is_preserved(store, monkeypatch, recovery_path):
    store.start()
    if recovery_path:
        store.owner.close()
    else:
        verdict, receipt = store.final()
    rename = recovery.guard.rename

    def race(fd, source, parent, dest, flags):
        if source == 'active':
            _create(store.root/'replacement', b'new owner')
            os.replace(store.root/'replacement', store.active)
        return rename(fd, source, parent, dest, flags)

    monkeypatch.setattr(recovery.guard, 'rename', race)
    with pytest.raises(ValueError, match='changed'):
        if recovery_path:
            store.lease().acquire(store.candidate, store.new_ticket())
        else:
            store.owner.release(store.ticket, verdict, receipt)
    assert store.active.read_bytes() == b'new owner'
    assert store.archive.read_bytes() == store.intent


def test_deadline_and_ticket_substitution_do_not_start_recovery(store):
    store.interrupt()
    fresh = store.new_ticket()
    for invalid in (replace(fresh, run_id='../invalid'), replace(fresh, candidate_sha256='d'*64),
                    replace(fresh, mode='check'), store.ticket):
        with pytest.raises(ValueError):
            store.lease().acquire(store.candidate, invalid)
    with pytest.raises(TimeoutError):
        store.lease().acquire(store.candidate, fresh, monotonic_ns())
    store.inactive.assert_not_called()
    assert store.active.read_bytes() == store.intent


@pytest.mark.parametrize('field,value', [
    ('pid', 456), ('invocation', 'c'*32), ('plan', 'b'*64), ('ticket', '3'*64),
    ('unit', 'other.service'), ('platform', 'platform.nintendo.snes'),
    ('core', '4'*64), ('content', '0'*64), ('unexpected', 'test'),
])
def test_held_evidence_substitution_blocks_both_release_and_recovery(store, field, value):
    store.start()
    verdict, receipt = store.final()
    held = store.session/'held.json'
    held.write_bytes(canonical({**document(held.read_bytes()), field: value}))
    with pytest.raises(ValueError):
        store.owner.release(store.ticket, verdict, receipt)
    store.owner.close()
    with pytest.raises(ValueError):
        store.lease().acquire(store.candidate, store.new_ticket())
    assert store.active.read_bytes() == store.intent and not store.archive.exists()
    store.inactive.assert_not_called()


@pytest.mark.parametrize('swap', ['pid', 'plan'])
def test_self_consistent_release_for_another_worker_fails_closed(store, swap):
    store.start()
    binding = SaveBinding(store.ticket.run_id, ('c' if swap == 'plan' else '6')*64)
    pid = 789 if swap == 'pid' else 123
    verdict = ManagedSaveFinalization(binding, pid, '7'*64, 'PUBLISHED', '8'*64)
    raw = canonical(dict(ticket=store.ticket.sha256, verdict=asdict(verdict), sha256=verdict.sha256))
    _create(store.session/'finalization.json', raw)
    receipt = ManagedSaveLeaseReceipt(binding, pid, verdict.sha256, sha256(raw).hexdigest())
    with pytest.raises(ValueError):
        store.owner.release(store.ticket, verdict, receipt)
    assert store.active.read_bytes() == store.intent
