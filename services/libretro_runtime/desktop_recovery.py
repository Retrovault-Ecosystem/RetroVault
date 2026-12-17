"""Recover only a known inactive desktop trial on the next explicit edition launch."""
from dataclasses import asdict
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import stat
from time import monotonic_ns
from uuid import UUID

from services import file_guard as guard
from . import desktop_sandbox
from .desktop_sandbox import TrialTicket
from .launch_boundary import digest, hex_digest
from .library_admission import canonical, document, identifier
from .library_lease import EditionLease, _archive, _read, _write
from .library_runtime import ManagedSaveFinalization, ManagedSaveLeaseReceipt
from .library_stream import remaining
from .save_storage import _edition_directory, _root_directory
from .worker_persistence import SaveBinding


_TICKET = 'trial-ticket.json'
_HELD = 'trial-held.sha256'
_RECOVERY = 'trial-recovery.json'


def _check_ticket(ticket, candidate):
    if (type(ticket) is not TrialTicket or not identifier(ticket.run_id) or ticket.mode != 'play'
            or type(ticket.boot) is not str or str(UUID(ticket.boot)) != ticket.boot or not UUID(ticket.boot).int
            or ticket.candidate_sha256 != candidate.sha256
            or not all(hex_digest(value) for key, value in asdict(ticket).items() if key.endswith('_sha256'))):
        raise ValueError('Expected one exact desktop trial ticket for this cartridge')


def _record(directory, name, *, links=1):
    """Read a lease at the interrupted hard-link or partial-write boundary."""
    info = guard.info_at(directory, name)
    if info is None:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
            or info.st_nlink != links or info.st_size > 4096):
        raise ValueError('Unsafe desktop trial lease evidence')
    with guard.regular(directory, name, expected=info, single=False) as (source, _):
        raw = source.read(4097)
        if len(raw) != info.st_size:
            raise ValueError('Desktop trial lease evidence changed')
    return raw


def _held(folder, ticket, candidate, *, first=False):
    raw = _read(folder, 'held.json')
    held = document(raw)
    pid = held.get('pid')
    if (type(pid) is not int or not 1 < pid < 2**31 or not identifier(held.get('invocation'))
            or not hex_digest(held.get('plan')) or held != dict(
                ticket=ticket.sha256, pid=pid, unit=desktop_sandbox.unit_name(ticket.run_id),
                invocation=held['invocation'], plan=held['plan'], platform=candidate.platform_id,
                content=candidate.content.sha256, core=candidate.core.sha256)):
        raise ValueError('Desktop held worker differs from its ticket or cartridge')
    pin = (sha256(raw).hexdigest() + '\n').encode('ascii')
    if first:
        _write(folder, _HELD, pin)
    if _read(folder, _HELD) != pin:
        raise ValueError('Desktop held worker identity changed')
    return held


def _finalization(folder, ticket, held):
    raw = _read(folder, 'finalization.json')
    row = document(raw)
    try:
        fields = row['verdict'].copy()
        binding = SaveBinding(**fields.pop('binding'))
        verdict = ManagedSaveFinalization(binding=binding, **fields)
    except (TypeError, AttributeError, KeyError) as exc:
        raise ValueError('Malformed desktop trial finalization') from exc
    if (binding.run_id != ticket.run_id or binding.plan_sha256 != held['plan'] or verdict.worker_pid != held['pid']
            or raw != canonical(dict(ticket=ticket.sha256, verdict=asdict(verdict), sha256=verdict.sha256))):
        raise ValueError('Desktop finalization belongs to another trial')
    receipt = ManagedSaveLeaseReceipt(binding, verdict.worker_pid, verdict.sha256, sha256(raw).hexdigest())
    return verdict, receipt


def _recovery_record(folder, directory, ticket, intent, held):
    """A prefix of a known finalization is retained as an interrupted release."""
    done = _record(directory, ticket.run_id + '.done')
    release_record, publication, evidence = 'ABSENT', 'UNKNOWN', None
    if guard.info_at(folder, 'finalization.json') is not None:
        verdict, receipt = _finalization(folder, ticket, held)
        publication = verdict.publication
        evidence = receipt.release_evidence_sha256
        expected = canonical(dict(intent=intent, verdict=asdict(verdict), receipt=asdict(receipt)))
        if done == expected:
            release_record = 'VERIFIED'
        elif done is not None:
            if not expected.startswith(done):
                raise ValueError('Conflicting desktop release evidence')
            release_record = 'PARTIAL'
    elif done is not None:
        raise ValueError('Desktop release has no matching finalization')
    return dict(intent=intent, inactive=True, status='INCOMPLETE', release_record=release_record,
                publication=publication,
                finalization_sha256=evidence, done_sha256=sha256(done).hexdigest() if done is not None else None)


def _recover(sessions, directory, edition, candidate, successor, deadline, root):
    active = guard.info_at(directory, 'active')
    if active is None:
        return None
    linked = active.st_nlink == 2
    raw = _record(directory, 'active', links=2 if linked else 1)
    intent = document(raw)
    run = intent.get('run_id')
    if not identifier(run) or run == successor.run_id or intent.get('edition') != edition:
        raise ValueError('Unrecognized or repeated desktop trial intent')
    name = run + '.intent'
    archive = guard.info_at(directory, name)
    if linked != (archive is not None) or linked and not os.path.samestat(active, archive):
        raise ValueError('Conflicting archived trial intent')

    with _edition_directory(sessions, run, writing=False) as folder:
        if folder is None or guard.info_at(folder, _TICKET) is None:
            raise RuntimeError('Unresolved non-trial Library lease. Desktop recovery refused.')
        # Never reconcile a live publisher, even after its worker exited.
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        session = guard.Directory(folder, root / 'sessions' / run)
        leases = guard.Directory(directory, root / 'leases' / edition)
        pins = {item: session.info(item) for item in (
            _TICKET, 'held.json', _HELD, 'finalization.json', _RECOVERY)}
        done = leases.info(run + '.done')

        def check():
            session.check()
            leases.check()
            for item, expected in pins.items():
                session.verify(item, expected)
            leases.verify(run + '.done', done)

        copy = _read(folder, _TICKET)
        try:
            prior = TrialTicket(**document(copy))
        except TypeError as exc:
            raise ValueError('Malformed prior trial ticket') from exc
        _check_ticket(prior, candidate)
        if (prior.run_id != run or raw != canonical(dict(run_id=run, edition=edition, ticket=prior.sha256))
                or copy != canonical(asdict(prior))):
            raise ValueError('Active lease differs from the retained desktop ticket')
        held = _held(folder, prior, candidate)
        evidence = _recovery_record(folder, directory, prior, intent, held)
        remaining(deadline)
        if desktop_sandbox.inactive(run, deadline) is not True:
            raise RuntimeError('The previous desktop worker has not been confirmed inactive')
        remaining(deadline)
        check()
        if pins[_RECOVERY] is None:
            pins[_RECOVERY] = _write(folder, _RECOVERY, canonical(evidence))
        if (_read(folder, _RECOVERY) != canonical(evidence) or _read(folder, _TICKET) != copy
                or _held(folder, prior, candidate) != held
                or _recovery_record(folder, directory, prior, intent, held) != evidence
                or guard.identity(active) != guard.identity(guard.info_at(directory, 'active'))):
            raise ValueError('Conflicting or changed desktop recovery evidence')
        _archive(directory, name, active, raw, linked=linked, check=check)
        return evidence


class TrialLease:
    """Keep the session directory locked through independent release readback.

    Per-edition mutations use the same exclusive directory lock as EditionLease.
    A system manager's lease never has a matching desktop ticket.
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        if self.root.anchor != '/' or '..' in self.root.parts:
            raise ValueError('Use an absolute desktop data root')
        self._lease = EditionLease(self.root / 'leases')
        self._folder = self._ticket = self._candidate = self.recovered = None

    def acquire(self, candidate, ticket, deadline_ns=None):
        if self._ticket is not None:
            raise RuntimeError('This desktop trial lease was already attempted')
        _check_ticket(ticket, candidate)
        deadline = monotonic_ns() + 2_000_000_000 if deadline_ns is None else deadline_ns
        remaining(deadline)
        self._ticket = ticket
        self._candidate = candidate
        edition = digest(dict(domain='library-save-lease-v1', edition=candidate.local_file_id,
                              content=candidate.content.sha256, core=candidate.core.sha256))
        try:
            with _root_directory(self.root / 'sessions') as sessions, _root_directory(self.root / 'leases') as leases:
                with _edition_directory(sessions, ticket.run_id, writing=False) as folder:
                    if folder is None or guard.info_at(folder, _TICKET) is not None:
                        raise ValueError('Expected a fresh desktop session directory')
                    fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self._folder = os.dup(folder)
                    os.fsync(sessions)
                    _held(folder, ticket, candidate, first=True)
                    with _edition_directory(leases, edition, writing=True) as directory:
                        if any(guard.info_at(directory, ticket.run_id + ext) for ext in ('.intent', '.done')):
                            raise ValueError('The desktop run identity is already closed')
                        os.fsync(leases)
                        self.recovered = _recover(sessions, directory, edition, candidate, ticket, deadline, self.root)
                    _write(folder, _TICKET, canonical(asdict(ticket)))
            remaining(deadline)
            self._lease.acquire(candidate, ticket)
        except BaseException:
            self.close()
            raise

    def release(self, ticket, verdict, receipt):
        if (self._folder is None or ticket != self._ticket
                or _read(self._folder, _TICKET) != canonical(asdict(ticket))
                or _finalization(self._folder, ticket, _held(self._folder, ticket, self._candidate))
                != (verdict, receipt)):
            raise ValueError('The desktop trial release is not independently bound')
        guard.Directory(self._folder, self.root / 'sessions' / ticket.run_id).check()
        self._lease.release(ticket, verdict, receipt)
        self.read_back(ticket, receipt)

    def read_back(self, ticket, receipt):
        if ticket != self._ticket:
            raise ValueError('Foreign desktop trial release')
        verified = self._lease.read_back(ticket, receipt)
        if verified is not None:
            self.close()
        return verified

    def close(self):
        """Drop the advisory lock after a confirmed release or independently settled abort."""
        if self._folder is not None:
            fd, self._folder = self._folder, None
            os.close(fd)
