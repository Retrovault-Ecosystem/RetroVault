"""Single-installation Library client for the externally managed D1 launcher."""

from dataclasses import asdict
from time import monotonic_ns

from .core_selection import DirectCoreCandidate
from .launch_boundary import hex_digest
from .library_admission import CartridgeTemplate, LibraryTicket, canonical, save_identity
from .library_runtime import (
    ManagedReservationUncertain, ManagedSaveFinalization, ManagedSaveLeaseReceipt, ManagedSaveResult,
    ManagedStart, ManagedTerminal,
)
from .library_stream import LibraryStream, remaining
from .linux_backing_store import observe_cartridge_sha256
from .worker_persistence import SaveBinding, SaveResult, StartupSramReceipt, StateCommand


def _require(condition, detail):
    if not condition:
        raise ValueError(detail)


class AdmittedLibraryAuthority:
    """Accept a single, independently staged cartridge from the physical Library.

    The trusted launcher supplies the ticket, authenticated stream factory and
    edition lease. A configuration file cannot nominate a manager or executable.
    Only reserve() may open the stream. Any attempted dispatch spends this object.
    """

    def __init__(self, ticket, template, *, connect, lease):
        if type(ticket) is not LibraryTicket or type(template) is not CartridgeTemplate:
            raise TypeError('Expected installed Library controls')
        ticket.verify_template(template)
        self.ticket = ticket
        self.template = template
        self._connect = connect
        self._lease = lease
        self._spent = False

    def approved_core(self, platform_id):
        if platform_id == self.template.request.platform_id:
            return self.template.request.selected_core
        return None

    def reserve(self, candidate, deadline_ns):
        _require(not self._spent, 'This installation already attempted Library admission')
        _require(type(candidate) is DirectCoreCandidate and candidate.sha256 == self.ticket.candidate_sha256
                 and not candidate.content.archive_member, 'Unexpected Library cartridge or physical edition')
        candidate.verify_profiled_request(self.template.request)
        _require(observe_cartridge_sha256(candidate.content.path) == self.template.request.content_sha256,
                 'Library cartridge changed before admission')
        remaining(deadline_ns)
        self._spent = True
        self._lease.acquire(candidate, self.ticket)
        try:
            stream = self._connect(self.ticket, deadline_ns)
            _require(type(stream) is LibraryStream and stream.ticket == self.ticket.sha256,
                     'Manager stream belongs to a different approval')
            stream.send('RESERVE', {'candidate_sha256': candidate.sha256}, deadline_ns)
            _, fields, _ = stream.receive({'BOUND'}, deadline_ns)
            _require(fields.keys() == {'binding', 'admission_sha256'}, 'Invalid manager reservation')
            bound = fields['binding']
            plan = self.ticket.verify_binding(self.template, bound, fields['admission_sha256'])
            return AdmittedLibraryRun(self.ticket, plan, bound, stream, self._lease)
        except Exception as exc:
            raise ManagedReservationUncertain(f'Library admission requires reconciliation. {exc}') from exc


class AdmittedLibraryRun:
    """Manage ordered requests and externally verified terminal save evidence."""

    def __init__(self, ticket, plan, bound, stream, lease):
        self.ticket = ticket
        self.plan = plan
        self.plan_sha256 = plan.sha256
        self.worker_pid = bound['worker_pid']
        self.bound = bound.copy()
        self._identity = save_identity(plan, self.worker_pid)
        self._stream = stream
        self._lease = lease
        self._binding = SaveBinding(plan.request.run_id, self.plan_sha256)
        self._started = self._stop_sent = self._finalize_sent = False
        self._start_attempted = False
        self._sequence = 0
        self._terminal = None
        self._release = None

    def start(self, sram, deadline_ns):
        expected = StartupSramReceipt.from_record(sram)
        _require(not self._start_attempted and not self._stop_sent and sram.binding == self._binding,
                 'Duplicate or foreign startup SRAM')
        self._start_attempted = True
        self._stream.send('STARTUP', self._identity, deadline_ns, sram.payload)
        _, fields, _ = self._stream.receive({'PLAYING'}, deadline_ns)
        pin = fields.get('evidence_sha256')
        _require(hex_digest(pin) and canonical(fields) == canonical({
            **self._identity, 'startup_sha256': expected.sha256,
            'restored_sha256': expected.restored_sram_sha256, 'evidence_sha256': pin,
        }), 'Worker startup acknowledgment differs')
        self._started = True
        return ManagedStart(self._binding, self.worker_pid, pin, expected.restored_sram_sha256, expected.sha256)

    def _verified_result(self, fields, payload):
        _require(type(fields) is dict and fields.keys() == {'sequence', 'operation', 'slot', 'status',
                 'request_sha256', 'receipt_sha256'}, 'Invalid manager result fields')
        row = fields.copy()
        pin = row.pop('receipt_sha256')
        record = SaveResult(self._binding, payload=payload, **row)
        _require(record.sequence == self._sequence and record.sha256 == pin, 'Manager result binding differs')
        return ManagedSaveResult(record, pin)

    def command(self, request, deadline_ns):
        _require(self._started and not self._stop_sent and self._terminal is None
                 and type(request) is StateCommand and request.binding == self._binding
                 and request.sequence == self._sequence + 1, 'Foreign or repeated state command')
        fields = {**self._identity, 'operation': request.operation, 'slot': request.slot,
                  'sequence': request.sequence, 'request_sha256': request.sha256}
        self._sequence += 1
        self._stream.send('STATE', fields, deadline_ns, request.payload)
        _, response, data = self._stream.receive({'RESULT'}, deadline_ns)
        result = self._verified_result(response, data)
        _require((result.result.operation, result.result.slot, result.result.request_sha256)
                 == (request.operation, request.slot, request.sha256), 'Unexpected save command receipt')
        return result

    def request_stop(self, deadline_ns):
        if self._stop_sent or self._terminal is not None:
            return False
        self._stop_sent = True
        self._stream.send('STOP', self._identity, deadline_ns)
        _, reply, _ = self._stream.receive({'STOPPING'}, deadline_ns)
        _require(canonical(reply) == canonical(self._identity), 'Stop acknowledgment belongs to another worker')
        return True

    def terminal(self, deadline_ns=None):
        if self._terminal is not None:
            return self._terminal
        if not self._stop_sent and not self._stream.ready():
            return None
        if deadline_ns is None:
            if not self._stream.ready():
                return None
            deadline_ns = monotonic_ns() + 3_000_000_000
        _, row, data = self._stream.receive({'TERMINAL'}, deadline_ns)
        _require(self._stop_sent and row.keys() == {'binding', 'frames', 'status', 'evidence_sha256', 'sram'}
                 and canonical(row['binding']) == canonical(self.bound)
                 and row['status'] == 'STOPPED_CLEAN' and hex_digest(row['evidence_sha256'])
                 and type(row['frames']) is int and 0 < row['frames'] < 2**31,
                 'Missing or mismatched managed shutdown evidence')
        self._sequence += 1
        sram = self._verified_result(row['sram'], data)
        _require(sram.result.operation == 'FINAL_SRAM', 'Final save receipt was not SRAM')
        self._terminal = ManagedTerminal(self._binding, self.worker_pid, 'STOPPED', 0, row['frames'], (),
                                         True, row['evidence_sha256'], sram)
        return self._terminal

    def finalize_save(self, verdict, deadline_ns):
        _require(self._terminal is not None and not self._finalize_sent
                 and type(verdict) is ManagedSaveFinalization and verdict.binding == self._binding
                 and verdict.worker_pid == self.worker_pid
                 and verdict.terminal_sha256 == self._terminal.evidence_sha256
                 and (verdict.save_receipt_sha256 == self._terminal.sram.receipt_sha256
                      or verdict.publication == 'WITHHELD' and verdict.save_receipt_sha256 is None),
                 'Save publication is not owned by this terminal')
        self._finalize_sent = True
        self._stream.send('FINALIZE', asdict(verdict), deadline_ns)
        _, fields, _ = self._stream.receive({'RELEASED'}, deadline_ns)
        pin = fields.get('release_evidence_sha256')
        _require(hex_digest(pin) and canonical(fields) == canonical({
            **self._identity, 'finalization_sha256': verdict.sha256, 'release_evidence_sha256': pin,
        }), 'Unexpected manager release proof')
        self._release = ManagedSaveLeaseReceipt(self._binding, self.worker_pid, verdict.sha256, pin)
        self._lease.release(self.ticket, verdict, self._release)
        return self.read_save_finalization(deadline_ns)

    def read_save_finalization(self, deadline_ns=None):
        if deadline_ns is not None:
            remaining(deadline_ns)
        if self._release is None:
            return None
        return self._lease.read_back(self.ticket, self._release)
