"""Bounded save messages over a separately admitted worker persistence port."""

from dataclasses import dataclass
from hashlib import sha256
from threading import get_ident
from typing import Protocol

from .core import MAX_SRAM_BYTES, MAX_STATE_BYTES
from .launch_boundary import digest, hex_digest
from .save_storage import MAX_STATE_SLOT


@dataclass(frozen=True, slots=True)
class SaveBinding:
    run_id: str
    plan_sha256: str

    def __post_init__(self):
        if (type(self.run_id) is not str or not 1 <= len(self.run_id) <= 64
                or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for char in self.run_id)
                or not hex_digest(self.plan_sha256)):
            raise ValueError('Expected the admitted run and plan digest for save operations.')


@dataclass(frozen=True, slots=True)
class SavePayload:
    data: bytes
    size: int
    sha256: str

    @classmethod
    def from_bytes(cls, data: bytes) -> 'SavePayload':
        if type(data) is not bytes or not 0 < len(data) <= MAX_STATE_BYTES:
            raise ValueError('Expected bounded immutable save bytes.')
        return cls(data, len(data), sha256(data).hexdigest())

    def validate(self, cap: int) -> None:
        if (type(self.data) is not bytes or type(self.size) is not int
                or not 0 < self.size == len(self.data) <= cap
                or not hex_digest(self.sha256) or sha256(self.data).hexdigest() != self.sha256):
            raise ValueError('Save payload size or SHA-256 differs.')


@dataclass(frozen=True, slots=True)
class StartupSram:
    binding: SaveBinding
    payload: SavePayload | None


@dataclass(frozen=True, slots=True)
class StartupSramReceipt:
    binding: SaveBinding
    status: str
    restored_sram_sha256: str | None

    @classmethod
    def from_record(cls, record: StartupSram) -> 'StartupSramReceipt':
        if type(record) is not StartupSram or type(record.binding) is not SaveBinding:
            raise ValueError('Expected the exact startup save binding.')
        if record.payload is None:
            return cls(record.binding, 'ABSENT', None)
        _validate_payload(record.payload, MAX_SRAM_BYTES)
        return cls(record.binding, 'RESTORED', record.payload.sha256)

    @property
    def sha256(self) -> str:
        if (type(self.binding) is not SaveBinding or type(self.status) is not str
                or not ((self.status == 'ABSENT' and self.restored_sram_sha256 is None)
                        or (self.status == 'RESTORED' and hex_digest(self.restored_sram_sha256)))):
            raise ValueError('Invalid startup SRAM receipt.')
        return digest({'domain': 'retrovault-worker-startup-sram-v1', 'run_id': self.binding.run_id,
                       'plan_sha256': self.binding.plan_sha256, 'status': self.status,
                       'restored_sram_sha256': self.restored_sram_sha256})


def _valid_sequence(value):
    return type(value) is int and 1 <= value <= (1 << 63) - 1


def _valid_slot(value):
    return type(value) is int and 0 <= value <= MAX_STATE_SLOT


def _validate_payload(payload, cap):
    if type(payload) is not SavePayload:
        raise ValueError('Expected a bounded save payload.')
    payload.validate(cap)


@dataclass(frozen=True, slots=True)
class StateCommand:
    binding: SaveBinding
    sequence: int
    operation: str
    slot: int
    payload: SavePayload | None

    def validate(self):
        if (type(self.binding) is not SaveBinding or not _valid_sequence(self.sequence)
                or not _valid_slot(self.slot) or type(self.operation) is not str):
            raise ValueError('Invalid save-state command identity.')
        if self.operation == 'LOAD_STATE':
            _validate_payload(self.payload, MAX_STATE_BYTES)
        elif self.operation != 'SAVE_STATE' or self.payload is not None:
            raise ValueError('Invalid save-state command payload.')

    @property
    def sha256(self) -> str:
        self.validate()
        return digest({
            'domain': 'retrovault-worker-save-command-v1', 'run_id': self.binding.run_id,
            'plan_sha256': self.binding.plan_sha256, 'sequence': self.sequence,
            'operation': self.operation, 'slot': self.slot,
            'size': self.payload.size if self.payload is not None else 0,
            'payload_sha256': self.payload.sha256 if self.payload is not None else None,
        })


@dataclass(frozen=True, slots=True)
class SaveResult:
    binding: SaveBinding
    sequence: int
    operation: str
    slot: int | None
    status: str
    payload: SavePayload | None
    request_sha256: str | None = None

    @property
    def sha256(self) -> str:
        if (type(self.binding) is not SaveBinding or not _valid_sequence(self.sequence)
                or type(self.operation) is not str or type(self.status) is not str
                or self.status not in ('OK', 'UNAVAILABLE')):
            raise ValueError('Invalid save result identity or status.')
        if self.operation == 'FINAL_SRAM':
            if self.slot is not None or self.request_sha256 is not None:
                raise ValueError('Final SRAM cannot reference a save-state command.')
            cap = MAX_SRAM_BYTES
        elif (self.operation in ('SAVE_STATE', 'LOAD_STATE') and _valid_slot(self.slot)
                and hex_digest(self.request_sha256)):
            cap = MAX_STATE_BYTES
        else:
            raise ValueError('Invalid save result operation or slot.')
        carries_bytes = self.status == 'OK' and self.operation != 'LOAD_STATE'
        if carries_bytes:
            _validate_payload(self.payload, cap)
        elif self.payload is not None:
            raise ValueError('Unexpected payload on a save result without bytes.')
        return digest({
            'domain': 'retrovault-worker-save-result-v1', 'run_id': self.binding.run_id,
            'plan_sha256': self.binding.plan_sha256, 'sequence': self.sequence,
            'operation': self.operation, 'slot': self.slot, 'status': self.status,
            'request_sha256': self.request_sha256,
            'size': self.payload.size if carries_bytes else 0,
            'payload_sha256': self.payload.sha256 if carries_bytes else None,
        })


class AuthenticatedSavePort(Protocol):
    """Port supplied after peer authentication and independent plan admission.

    These methods must be bounded and nonblocking on the core owner thread.
    The startup record must already be available. A return from publish_save
    identifies only an accepted handoff. The supervisor independently checks
    receipt and terminal evidence before durable publication.
    """

    def startup_sram(self, binding: SaveBinding) -> StartupSram: ...
    def publish_startup(self, receipt: StartupSramReceipt) -> str: ...
    def receive_state(self, binding: SaveBinding) -> StateCommand | None: ...
    def publish_save(self, result: SaveResult) -> str: ...


class WorkerSaveSession:
    """Apply save commands once on the same thread that owns native calls."""

    def __init__(self, binding: SaveBinding, port: AuthenticatedSavePort):
        if type(binding) is not SaveBinding:
            raise ValueError('Expected the authenticated save binding.')
        self.binding = binding
        self._port = port
        self._sequence = 0
        self._phase = 'NEW'
        self._owner = None

    def start(self, core) -> None:
        if self._phase != 'NEW' or core.phase != 'prepared' or core.frames != 0:
            raise RuntimeError('The initial SRAM handoff is single-use before the first frame.')
        self._owner = get_ident()
        self._phase = 'FAILED'
        record = self._port.startup_sram(self.binding)
        if type(record) is not StartupSram or type(record.binding) is not SaveBinding or record.binding != self.binding:
            raise ValueError('Initial SRAM does not match the admitted run and plan.')
        receipt = StartupSramReceipt.from_record(record)
        if record.payload is not None:
            core.restore_sram(record.payload.data)
        expected = receipt.sha256
        ack = self._port.publish_startup(receipt)
        if type(ack) is not str or ack != expected:
            raise RuntimeError('Startup SRAM receipt handoff is missing or inconsistent.')
        self._phase = 'READY'

    def _publish(self, operation, slot, status, payload, request_sha256=None):
        record = SaveResult(self.binding, self._sequence, operation, slot, status, payload, request_sha256)
        expected = record.sha256
        ack = self._port.publish_save(record)
        if type(ack) is not str or ack != expected:
            raise RuntimeError('Save result acknowledgment is missing or inconsistent.')

    def service(self, core) -> bool:
        """Process at most one command between frames."""
        if self._phase != 'READY' or get_ident() != self._owner:
            raise RuntimeError('Save commands require active persistence.')
        self._phase = 'FAILED'
        command = self._port.receive_state(self.binding)
        if command is None:
            self._phase = 'READY'
            return False
        if (type(command) is not StateCommand or type(command.binding) is not SaveBinding or command.binding != self.binding
                or command.sequence != self._sequence + 1):
            raise ValueError('Save-state command does not match the active run or next sequence.')
        request_sha256 = command.sha256
        self._sequence = command.sequence
        payload = None
        try:
            if command.operation == 'LOAD_STATE':
                core.unserialize_state(command.payload.data)
            else:
                payload = SavePayload.from_bytes(core.serialize_state())
        except NotImplementedError:
            self._publish(command.operation, command.slot, 'UNAVAILABLE', None, request_sha256)
        else:
            self._publish(command.operation, command.slot, 'OK', payload, request_sha256)
        self._phase = 'READY'
        return True

    def finish(self, core) -> None:
        if self._phase != 'READY' or get_ident() != self._owner:
            raise RuntimeError('Final SRAM requires a clean save session.')
        self._phase = 'FAILED'
        self._sequence += 1
        try:
            payload = SavePayload.from_bytes(core.snapshot_sram())
        except NotImplementedError:
            self._publish('FINAL_SRAM', None, 'UNAVAILABLE', None)
        else:
            self._publish('FINAL_SRAM', None, 'OK', payload)
        self._phase = 'FINISHED'
