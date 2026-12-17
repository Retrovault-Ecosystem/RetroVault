"""Host ownership and persistence for an admitted, managed Library session."""

from dataclasses import dataclass
from threading import RLock
from time import monotonic_ns
from typing import Protocol

from .core_acquisition import PinnedCoreArtifact
from .core_profiles import core_profile_for
from .core_selection import DirectCoreCandidate
from .launch_boundary import digest, hex_digest
from .profiled_request import ProfiledWorkerPlan
from .save_storage import DirectSaveSession, DirectSaveStore, MAX_STATE_SLOT, SavePublicationUncertain
from .worker_persistence import SaveBinding, SavePayload, SaveResult, StartupSram, StartupSramReceipt, StateCommand


_UNAVAILABLE = 'The managed Libretro runtime is unavailable. An equipped runtime is required for direct play.'
_START_NS = 15_000_000_000
_STOP_NS = 5_000_000_000
_SAVE_NS = 3_000_000_000


class ManagedReservationUncertain(OSError):
    """The manager cannot establish ownership or absence of a reserved run."""


@dataclass(frozen=True, slots=True)
class ManagedStart:
    """The manager independently observed this admitted worker start playing."""

    binding: SaveBinding
    worker_pid: int
    evidence_sha256: str
    restored_sram_sha256: str | None
    startup_sram_receipt_sha256: str


@dataclass(frozen=True, slots=True)
class ManagedSaveResult:
    """A worker result and its independently verified receipt digest."""

    result: SaveResult
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class ManagedTerminal:
    """Independent terminal and owned cleanup observations from the manager."""

    binding: SaveBinding
    worker_pid: int
    outcome: str
    exit_status: int
    frames: int
    cleanup: tuple[str, ...]
    owned_cleanup: bool
    evidence_sha256: str
    sram: ManagedSaveResult | None


@dataclass(frozen=True, slots=True)
class ManagedSaveFinalization:
    """The one host save verdict eligible to release this run's save lease."""

    binding: SaveBinding
    worker_pid: int
    terminal_sha256: str
    publication: str
    save_receipt_sha256: str | None

    def __post_init__(self) -> None:
        if (type(self.binding) is not SaveBinding or type(self.worker_pid) is not int
                or not 1 < self.worker_pid < 2**31 or not hex_digest(self.terminal_sha256)
                or self.publication not in ('PUBLISHED', 'UNAVAILABLE', 'WITHHELD', 'UNCERTAIN')
                or (self.save_receipt_sha256 is None and self.publication != 'WITHHELD')
                or (self.save_receipt_sha256 is not None and not hex_digest(self.save_receipt_sha256))):
            raise ValueError('Invalid managed save finalization binding or publication verdict.')

    @property
    def sha256(self) -> str:
        return digest({
            'domain': 'retrovault-managed-save-finalization-v1',
            'run_id': self.binding.run_id,
            'plan_sha256': self.binding.plan_sha256,
            'worker_pid': self.worker_pid,
            'terminal_sha256': self.terminal_sha256,
            'publication': self.publication,
            'save_receipt_sha256': self.save_receipt_sha256,
        })


@dataclass(frozen=True, slots=True)
class ManagedSaveLeaseReceipt:
    """The manager independently retained this save lease release."""

    binding: SaveBinding
    worker_pid: int
    finalization_sha256: str
    release_evidence_sha256: str


class ManagedLibraryRun(Protocol):
    """Owned handle whose manager enforces each absolute deadline and peer binding."""

    plan: ProfiledWorkerPlan
    plan_sha256: str
    worker_pid: int

    def start(self, sram: StartupSram, deadline_ns: int) -> ManagedStart: ...

    def command(self, request: StateCommand, deadline_ns: int) -> ManagedSaveResult: ...

    def request_stop(self, deadline_ns: int) -> bool: ...

    def terminal(self, deadline_ns: int | None = None) -> ManagedTerminal | None:
        """Return no record while pending. A call without a deadline does not block."""
        ...

    def finalize_save(self, verdict: ManagedSaveFinalization, deadline_ns: int) -> ManagedSaveLeaseReceipt:
        """Record the one durable verdict and release only its admitted save lease."""
        ...

    def read_save_finalization(self, deadline_ns: int | None = None) -> ManagedSaveLeaseReceipt | None:
        """Read back an existing lease release without any mutation or resend."""
        ...


class ManagedLibraryAuthority(Protocol):
    """Trusted installation adapter, supplied by the application's composition root."""

    def approved_core(self, platform_id: str) -> PinnedCoreArtifact | None:
        """Return the exact installed and verified core pin without acquiring content."""
        ...

    def reserve(self, candidate: DirectCoreCandidate, deadline_ns: int) -> ManagedLibraryRun:
        """Reserve one held worker before any native load and pin its admission independently.

        The manager controls lifetime, serialization across runs for a selected
        save identity, artifact admission, grant, authenticated protocol, and
        independent readback. It retains the save lease past worker exit until
        the one host save verdict or until an independent recovery resolves it.
        If the reservation cannot be safely reconciled, it
        reports ManagedReservationUncertain and continues to own recovery.
        """
        ...


class ManagedLibraryRuntime:
    """Adapt an independently managed Libretro process to the Library lifecycle."""

    def __init__(self, authority: ManagedLibraryAuthority | None = None,
                 *, save_store: DirectSaveStore | None = None):
        self._authority = authority
        self._store = save_store
        self._lock = RLock()
        self._run: ManagedLibraryRun | None = None
        self._binding: SaveBinding | None = None
        self._save: DirectSaveSession | None = None
        self._worker_pid: int | None = None
        self._restored_sram_sha256: str | None = None
        self._reservation_uncertain = False
        self._started = False
        self._stop_requested = False
        self._stop_accepted = False
        self._settled = False
        self._sequence = 0
        self._command_uncertain = False
        self._command_error: Exception | None = None
        self._finalization: ManagedSaveFinalization | None = None
        self._terminal_seen = False
        self._lease_uncertain = False
        self._last_before_lease_error: str | None = None
        self._terminal_error: Exception | None = None
        self.last_error: str | None = None

    def approved_core(self, platform_id: str) -> PinnedCoreArtifact:
        profile = core_profile_for(platform_id)
        if self._authority is None:
            raise ValueError(_UNAVAILABLE)
        artifact = self._authority.approved_core(platform_id)
        if artifact is None:
            raise ValueError(f'{profile.library_name} is unavailable. Request the optional core before playing.')
        if type(artifact) is not PinnedCoreArtifact or artifact.filename != profile.filename:
            raise ValueError('The installed core approval differs from the selected Library platform.')
        return artifact

    @property
    def active_process(self) -> ManagedLibraryRun | None:
        return self._run

    def _failure(self, error) -> dict:
        self.last_error = str(error)
        return {'success': False, 'backend': 'libretro_direct', 'error': self.last_error, 'operational': False}

    def launch(self, candidate: DirectCoreCandidate) -> dict:
        with self._lock:
            if self.process_running():
                return self._failure('A managed Libretro session is running or awaiting owned cleanup.')
            if self._authority is None or self._store is None:
                return self._failure(_UNAVAILABLE)
            self.clear_exited_process()
            self.last_error = None
            try:
                if type(candidate) is not DirectCoreCandidate or self.approved_core(candidate.platform_id) != candidate.core:
                    raise ValueError('The selected Library edition requires the exact approved core.')
                deadline = monotonic_ns() + _START_NS
                run = self._authority.reserve(candidate, deadline)
                if run is None:
                    raise ManagedReservationUncertain('The manager could not establish a reserved worker.')
                self._run = run
                if type(getattr(run, 'plan', None)) is not ProfiledWorkerPlan:
                    raise ValueError('The managed reservation has no exact profiled worker plan.')
                self._binding = SaveBinding(run.plan.request.run_id, run.plan_sha256)
                self._worker_pid = run.worker_pid
                if type(self._worker_pid) is not int or not 1 < self._worker_pid < 2**31:
                    raise ValueError('The managed reservation has no independently pinned worker PID.')
                self._save = DirectSaveSession(self._store, candidate, run.plan, expected_plan_sha256=run.plan_sha256)
                payload = self._save.load(run_id=self._binding.run_id, plan_sha256=self._binding.plan_sha256, kind='sram')
                save = None if payload is None else SavePayload.from_bytes(payload)
                prepared = StartupSram(self._binding, save)
                expected_receipt = StartupSramReceipt.from_record(prepared)
                if monotonic_ns() >= deadline:
                    raise TimeoutError('Managed Libretro startup deadline expired before release.')
                started = run.start(prepared, deadline)
                if (type(started) is not ManagedStart or started.binding != self._binding
                        or type(started.worker_pid) is not int or started.worker_pid != self._worker_pid
                        or started.restored_sram_sha256 != expected_receipt.restored_sram_sha256
                        or started.startup_sram_receipt_sha256 != expected_receipt.sha256
                        or not hex_digest(started.evidence_sha256) or monotonic_ns() >= deadline):
                    raise ValueError('The manager could not confirm the worker and startup SRAM within its deadline.')
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                if isinstance(error, ManagedReservationUncertain) and self._run is None:
                    self._reservation_uncertain = True
                if self._run is not None:
                    try:
                        self.stop()
                    except (OSError, ValueError, RuntimeError) as cleanup:
                        return self._failure(f'{error}. Owned stop request: {cleanup}')
                return self._failure(error)
            self._restored_sram_sha256 = expected_receipt.restored_sram_sha256
            self._started = True
            return {'success': True, 'backend': 'libretro_direct', 'operational': True, 'pid': self._worker_pid}

    @staticmethod
    def _verify_result(observed, binding, sequence, operation, slot, request_pin):
        if type(observed) is not ManagedSaveResult or type(observed.result) is not SaveResult:
            raise ValueError('The managed worker save receipt is missing.')
        result = observed.result
        if (result.binding != binding or result.sequence != sequence or result.operation != operation
                or result.slot != slot or result.request_sha256 != request_pin
                or result.sha256 != observed.receipt_sha256):
            raise ValueError('The authenticated worker save receipt differs from the requested operation.')
        return result

    def _save_state(self, operation: str, slot: int) -> bool:
        if type(slot) is not int or not 0 <= slot <= MAX_STATE_SLOT:
            raise ValueError('Use a save-state slot from 0 through 99.')
        with self._lock:
            if (not self.process_running() or not self._started or self._stop_requested
                    or self._command_uncertain or self._terminal_seen):
                raise ValueError('A healthy managed Libretro session is required for save states.')
            binding = self._binding
            key = {'run_id': binding.run_id, 'plan_sha256': binding.plan_sha256, 'kind': 'state', 'slot': slot}
            payload = None
            if operation == 'LOAD_STATE':
                payload = self._save.load(**key)
                if payload is None:
                    return False
                payload = SavePayload.from_bytes(payload)
            else:
                self._save.prepare_state(**key)
            command = StateCommand(binding, self._sequence + 1, operation, slot, payload)
            request_pin = command.sha256
            self._sequence = command.sequence
            self._command_uncertain = True
            deadline = monotonic_ns() + _SAVE_NS
            try:
                observed = self._run.command(command, deadline)
                if monotonic_ns() >= deadline:
                    raise TimeoutError('The managed save-state result exceeded its operation deadline.')
                result = self._verify_result(observed, binding, command.sequence, operation, slot, request_pin)
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                self._command_error = error
                self.last_error = f'Save-state operation unresolved. Final cartridge save withheld. {error}'
                raise
            self._command_uncertain = False
            if result.status == 'UNAVAILABLE':
                return False
            if operation == 'SAVE_STATE':
                try:
                    self._save.publish(result.payload.data, **key)
                except (OSError, ValueError) as error:
                    self.last_error = str(error)
                    raise
            return True

    def save_state(self, slot: int) -> bool:
        return self._save_state('SAVE_STATE', slot)

    def load_state(self, slot: int) -> bool:
        return self._save_state('LOAD_STATE', slot)

    def _settle(self, terminal: ManagedTerminal) -> None:
        if (type(terminal) is not ManagedTerminal or terminal.binding != self._binding
                or type(terminal.worker_pid) is not int or terminal.worker_pid != self._worker_pid
                or type(terminal.exit_status) is not int or type(terminal.frames) is not int
                or not 0 <= terminal.frames < 2**31 or type(terminal.cleanup) is not tuple
                or not hex_digest(terminal.evidence_sha256) or terminal.owned_cleanup is not True):
            raise ValueError('The managed worker terminal identity or owned cleanup is incomplete.')
        publication = 'WITHHELD'
        save_receipt = None
        try:
            if terminal.outcome not in ('STOPPED', 'COMPLETED') or terminal.exit_status != 0 or terminal.cleanup:
                raise ValueError('The managed Libretro session ended without a clean worker terminal result.')
            if self._command_uncertain:
                raise RuntimeError(f'Final cartridge save withheld after unresolved save-state operation. {self._command_error}')
            if self._started:
                if terminal.frames == 0:
                    raise ValueError('No gameplay frames were independently observed before terminal save collection.')
                result = self._verify_result(terminal.sram, self._binding, self._sequence + 1, 'FINAL_SRAM', None, None)
                save_receipt = terminal.sram.receipt_sha256
                if result.status == 'OK':
                    self._save.publish(result.payload.data, run_id=self._binding.run_id,
                                       plan_sha256=self._binding.plan_sha256, kind='sram')
                    publication = 'PUBLISHED'
                else:
                    publication = 'UNAVAILABLE'
                    if self._restored_sram_sha256 is not None:
                        self._terminal_error = RuntimeError('Final cartridge save unavailable after startup restore. The previous save was preserved.')
        except SavePublicationUncertain as error:
            publication = 'UNCERTAIN'
            self._terminal_error = error
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            self._terminal_error = error

        self._finalization = ManagedSaveFinalization(self._binding, self._worker_pid, terminal.evidence_sha256,
                                                     publication, save_receipt)
        # Storing the proposed verdict first prevents either publication or the
        # release request from being repeated after an ambiguous completion.
        deadline = monotonic_ns() + _SAVE_NS
        released = self._run.finalize_save(self._finalization, deadline)
        if monotonic_ns() >= deadline:
            raise TimeoutError('Managed save lease finalization exceeded its deadline.')
        self._confirm_save_lease(released)

    def _confirm_save_lease(self, receipt: ManagedSaveLeaseReceipt) -> None:
        if (type(receipt) is not ManagedSaveLeaseReceipt or receipt.binding != self._binding
                or type(receipt.worker_pid) is not int or receipt.worker_pid != self._worker_pid
                or receipt.finalization_sha256 != self._finalization.sha256
                or not hex_digest(receipt.release_evidence_sha256)):
            raise ValueError('The managed save lease release receipt differs from finalization.')
        self._settled = True
        if self._terminal_error is not None:
            self.last_error = str(self._terminal_error)
        elif self._lease_uncertain:
            self.last_error = self._last_before_lease_error
        self._lease_uncertain = False

    def _observe_terminal(self, deadline_ns: int | None = None) -> None:
        try:
            if self._finalization is None:
                observed = self._run.terminal(deadline_ns)
                if observed is not None:
                    self._terminal_seen = True
                    self._settle(observed)
            else:
                released = self._run.read_save_finalization(deadline_ns)
                if released is not None:
                    self._confirm_save_lease(released)
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            if self._finalization is None:
                self.last_error = str(error)
            else:
                if not self._lease_uncertain:
                    self._last_before_lease_error = self.last_error
                self._lease_uncertain = True
                self.last_error = f'Managed save lease remains owned pending independent confirmation. {error}'
            if self._terminal_error is not None:
                self.last_error += f' {self._terminal_error}'

    def process_running(self) -> bool:
        with self._lock:
            if self._run is not None and not self._settled:
                self._observe_terminal()
            return self._reservation_uncertain or (self._run is not None and not self._settled)

    def clear_exited_process(self) -> None:
        with self._lock:
            if self.process_running():
                return
            self._run = self._binding = self._save = self._worker_pid = None
            self._restored_sram_sha256 = None
            self._started = self._stop_requested = self._stop_accepted = self._settled = self._command_uncertain = False
            self._sequence = 0
            self._command_error = None
            self._finalization = None
            self._terminal_seen = False
            self._lease_uncertain = False
            self._last_before_lease_error = None
            self._terminal_error = None

    def stop(self) -> bool:
        with self._lock:
            if not self.process_running() or self._run is None or self._finalization is not None:
                return False
            if not self._stop_requested:
                self._stop_requested = True
                self._stop_accepted = self._run.request_stop(monotonic_ns() + _STOP_NS) is True
                if not self._stop_accepted:
                    self.last_error = 'The managed Libretro stop request was not acknowledged.'
            return self._stop_accepted

    def shutdown(self) -> None:
        with self._lock:
            stop_error = None
            if self.process_running():
                if self._run is not None:
                    try:
                        self.stop()
                    except (OSError, ValueError, RuntimeError) as error:
                        stop_error = error
                    self._observe_terminal(monotonic_ns() + _STOP_NS)
                if self.process_running():
                    raise RuntimeError(self.last_error or 'Managed Libretro still requires owned cleanup.') from stop_error
            terminal_error = self._terminal_error
            self.clear_exited_process()
            if isinstance(terminal_error, OSError):
                raise terminal_error
            if terminal_error is not None:
                raise RuntimeError(str(terminal_error)) from terminal_error
