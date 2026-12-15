"""Bridge a single authenticated Library stream to one pidfd-bound worker.

This adapter has no process creation or filesystem authority. The surrounding
manager verifies the invocation, controls the stop, and retains terminal proof.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
import select
import socket
import time

from .library_admission import canonical, live_binding, save_identity
from .library_stream import LibraryStream, result_fields
from .worker_persistence import SaveBinding, StateCommand, StartupSram, StartupSramReceipt
from .worker_save_transport import SaveSocketTransport, SupervisorSocketSavePort


_startup_observer = ContextVar('library_startup_observer', default=None)


@contextmanager
def observe_startup(callback):
    """Scope the manager's optional observation to this one synchronous exchange."""
    token = _startup_observer.set(callback)
    try:
        yield
    finally:
        _startup_observer.reset(token)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def result_record(record):
    return {**result_fields(record), 'receipt_sha256': record.sha256}


class LibrarySupervisor:
    def __init__(self, stream, ticket, template, binding, plan, sock, *, verify_peer, guards):
        bound = live_binding(asdict(binding))
        checked = ticket.verify_binding(template, bound, plan.admission_receipt_sha256)
        _require(checked == plan and type(stream) is LibraryStream and stream.ticket == ticket.sha256
                 and stream.received == 1 and stream.sent == 0, 'Library and admitted plan differ')
        self.stream = stream
        self.binding = SaveBinding(plan.request.run_id, plan.sha256)
        self.identity = save_identity(plan, binding.worker_pid)
        self.bound = bound
        self._admission = plan.admission_receipt_sha256
        self._confirm = verify_peer
        self._guards = tuple(guards)
        self._attempted = False
        self._started = False
        self._stop = False
        self._final = False
        self._startup = None
        self._sequence = 0
        self._sock = sock
        self.transport = SaveSocketTransport(sock, self.binding, (binding.worker_pid, 60321, 60321),
                                             role='supervisor')
        self.worker = SupervisorSocketSavePort(self.transport)
        self.confirm()

    def confirm(self):
        self._confirm()
        self.transport._check_peer()

    def _receive(self, method, deadline, *, terminal=False):
        # A final result may already be queued when the original worker exits.
        # No re-accept or replacement is possible on this connected socket.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Expired worker save operation')
        if not terminal:
            self.confirm()
        readers = [self._sock] if terminal else [self._sock, *self._guards]
        _require(select.select(readers, [], [], remaining)[0] == [self._sock],
                 'Unsettled worker save operation or independent stop')
        record = method()
        _require(record is not None and time.monotonic() < deadline, 'Missing or late worker save record')
        if not terminal:
            self.confirm()
        return record

    def reserve(self, deadline):
        _require(not self._attempted, 'Worker save admission already attempted')
        self._attempted = True
        self.confirm()
        self.stream.send('BOUND', {'binding': self.bound, 'admission_sha256': self._admission}, deadline)
        _, fields, payload = self.stream.receive({'STARTUP'}, deadline)
        _require(canonical(fields) == canonical(self.identity), 'Startup save target differs')
        self._startup = StartupSram(self.binding, payload)
        return self._startup

    def queue_startup(self):
        _require(self._startup is not None, 'No verified startup offer')
        self.confirm()
        self.worker.send_startup(self._startup)

    def startup_receipt(self, deadline):
        actual = self._receive(self.worker.receive_startup, deadline)
        _require(actual == StartupSramReceipt.from_record(self._startup), 'Startup receipt differs')
        # READY and the authenticated save handshake both precede START.
        # The observer cannot supply a receipt or move the startup deadline.
        observe = _startup_observer.get()
        if observe is not None:
            observe(dict(self.bound), deadline)
            _require(time.monotonic() < deadline, 'Startup observation crossed the deadline')
        return actual

    def playing(self, receipt, evidence_sha256, deadline):
        _require(not self._started and receipt == StartupSramReceipt.from_record(self._startup),
                 'Unexpected startup publication')
        self.confirm()
        self._started = True
        self.stream.send('PLAYING', {**self.identity, 'startup_sha256': receipt.sha256,
                         'restored_sha256': receipt.restored_sram_sha256, 'evidence_sha256': evidence_sha256},
                         deadline)

    def receive_command(self, deadline):
        _require(self._started and not self._stop, 'State command outside an active session')
        _, fields, payload = self.stream.receive({'STATE'}, deadline)
        command = StateCommand(self.binding, self._sequence + 1, fields.get('operation'), fields.get('slot'), payload)
        _require(canonical(fields) == canonical({**self.identity, 'sequence': command.sequence,
                 'operation': command.operation, 'slot': command.slot, 'request_sha256': command.sha256}),
                 'Foreign, altered, or repeated save command')
        return command

    def dispatch(self, command, deadline):
        _require(self._started and not self._stop and command.binding == self.binding
                 and command.sequence == self._sequence + 1 and time.monotonic() < deadline,
                 'State dispatch outside its owner, deadline or sequence')
        self.confirm()
        self._sequence = command.sequence
        self.worker.send_state(command)
        return self._receive(self.worker.receive_result, deadline)

    def publish(self, result, deadline):
        _require(result.sequence == self._sequence and result.binding == self.binding and not self._stop,
                 'Unexpected state result')
        self.stream.send('RESULT', result_record(result), deadline, result.payload)

    def request_stop(self, deadline):
        _require(self._started and not self._stop, 'Repeated stop')
        self._stop = True
        _, fields, _ = self.stream.receive({'STOP'}, deadline)
        _require(canonical(fields) == canonical(self.identity), 'Unexpected stop target')
        self.confirm()
        self.stream.send('STOPPING', self.identity, deadline)

    def final_sram(self, deadline):
        _require(self._stop and not self._final, 'Unexpected or repeated final SRAM')
        self._final = True
        record = self._receive(self.worker.receive_result, deadline, terminal=True)
        _require(record.operation == 'FINAL_SRAM' and record.sequence == self._sequence + 1,
                 'Expected the final cartridge SRAM record')
        _require(select.select([self._sock], [], [], max(0, deadline - time.monotonic()))[0]
                 and self._sock.recv(1, socket.MSG_PEEK) == b'' and time.monotonic() < deadline,
                 'Missing save-channel close or extra packets after final SRAM')
        return record
