"""Local desktop authority shared by RetroVault and the Desktop Trial.

The user manager owns one transient service per game. Core bytes stay in a
read-only mount inside that service. Only the desktop process touches Qt and
the edition's durable save store. No connection to an external listener.
"""
from dataclasses import asdict
from functools import partial
from hashlib import sha256
import math
import os
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic_ns

from config.paths import data_home
from .models import GENESIS, MASTER_SYSTEM, N64, NDS
from services.libretro_runtime.core_selection import DirectCoreCandidate
from services.libretro_runtime.desktop_catalog import entry, install_core, selected_template, verified_core
from services.libretro_runtime.desktop_link import Cartridge
from services.libretro_runtime.desktop_sandbox import Sandbox, environment
from services.libretro_runtime.library_admission import canonical
from services.libretro_runtime.library_runtime import (
    ManagedLibraryRuntime, ManagedReservationUncertain, ManagedSaveLeaseReceipt,
    ManagedSaveResult, ManagedStart, ManagedTerminal,
)
from services.libretro_runtime.library_stream import remaining
from services.libretro_runtime.models import Limits
from services.libretro_runtime.profiled_protocol import ProfiledTranscript
from services.libretro_runtime.save_storage import DirectSaveStore
from services.libretro_runtime.worker_persistence import (
    SaveBinding, SavePayload, SaveResult, StartupSramReceipt,
)

from .managed_desktop import _cartridge, _private_tree


_LIMIT = Limits()
_SECOND = 1_000_000_000


def _retain(folder, name, row):
    raw = canonical(row)
    path = folder / (name + '.json')
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, 'wb') as out:
        if out.write(raw) != len(raw):
            raise OSError('Short desktop evidence write')
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    if path.read_bytes() != raw:
        raise OSError('Desktop evidence readback differs')
    return sha256(raw).hexdigest()


class _Media:
    """Reader coalesces video independently of the Qt event loop. PCM is bounded."""

    def __init__(self):
        self.lock = Lock()
        self.picture = self.aspect = None
        self.pcm = bytearray()
        self.frame = self.packets = self.samples = 0
        self.peak = self.dropped = 0

    def ingest(self, fields, data):
        if fields.keys() != {'frame', 'width', 'height', 'aspect', 'pcm'}:
            raise ValueError('Unexpected video record')
        index, w, h, aspect, count = (fields[k] for k in ('frame', 'width', 'height', 'aspect', 'pcm'))
        if (any(type(n) is not int for n in (index, w, h, count)) or not self.frame < index < 2**31
                or type(aspect) not in (float, int) or not 1/1024 <= aspect <= 1024
                or not math.isfinite(aspect) or count % 4 or not 0 <= count <= 4 * _LIMIT.audio_frames
                or not ((w == h == 0 and self.frame) or (1 <= w <= _LIMIT.width and 1 <= h <= _LIMIT.height))
                or len(data) != w*h*3 + count):
            raise ValueError('Malformed or out-of-order desktop media')
        with self.lock:
            if len(self.pcm) + count > _LIMIT.audio_frames * 4:
                # The wire record is valid. A slow device switch must not block
                # the reader or make a later state/save receipt unreachable.
                self.dropped += len(self.pcm)
                self.pcm.clear()
            if w:
                self.picture = w, h, data[:w*h*3]
            self.aspect = aspect
            self.pcm.extend(data[w*h*3:])
            self.peak = max(self.peak, len(self.pcm))
            self.samples += count // 4
            self.frame = index
            self.packets += 1

    def take(self):
        with self.lock:
            result = self.picture, self.aspect, bytes(self.pcm)
            self.picture = None
            self.pcm.clear()
            return result


def _result(binding, fields, data, sequence, operation, slot=None, request_pin=None):
    payload = SavePayload.from_bytes(data) if data else None
    if type(fields) is not dict or fields.keys() != {
        'sequence', 'operation', 'slot', 'status', 'request_sha256', 'receipt_sha256'
    }:
        raise ValueError('Malformed desktop save receipt')
    value = SaveResult(binding, sequence, operation, slot, fields['status'], payload, request_pin)
    if (fields['receipt_sha256'] != value.sha256 or canonical(fields) != canonical(
            dict(sequence=sequence, operation=operation, slot=slot, status=value.status,
                 request_sha256=request_pin, receipt_sha256=value.sha256))):
        raise ValueError('Desktop save result substitution')
    return ManagedSaveResult(value, value.sha256)


class _Run:
    def __init__(self, box, folder, lease, player_factory, on_stop):
        self.box, self.folder, self.lease = box, folder, lease
        self.plan, self.worker_pid = box.plan, box.worker_pid
        self.plan_sha256 = self.plan.sha256
        self.binding = SaveBinding(box.ticket.run_id, self.plan_sha256)
        self.player_factory, self.on_stop = player_factory, on_stop
        self.wire = box.wire
        self.media = _Media()
        self.reader = self.timer = self.player = None
        self.results = Queue(maxsize=1)
        self.finished = Event()
        self.attempted = self.stopping = self.finalizing = False
        self.fault = self.closed = self.terminal_record = self.release = None
        self.sequence = self.mask = self.input_edges = 0
        self._touch = self._stick = None
        self.stop_deadline = 0
        self.underruns_at_stop = None
        self.stop_source = None
        self.last_request = None

    def _read(self):
        try:
            while True:
                kind, fields, data = self.wire.receive(monotonic_ns()+3*_SECOND)
                if kind == 'FRAME':
                    self.media.ingest(fields, data)
                elif kind == 'RESULT' and self.last_request and fields.get('request_sha256') == self.last_request:
                    self.results.put_nowait((fields, data))
                elif kind == 'CLOSED' and self.stopping:
                    self.closed = fields, data
                    return
                elif kind == 'FAULT':
                    raise RuntimeError(str(fields.get('error', 'Worker error'))[:512])
                else:
                    raise ValueError('Unexpected desktop worker record')
        except (ValueError, OSError, RuntimeError, Full) as error:
            self.fault = str(error) or 'Unexpected desktop worker shutdown'
        finally:
            self.finished.set()

    def _tick(self):
        if self.stopping or self.terminal_record is not None:
            return
        try:
            if self.finished.is_set():
                self.stop_source = 'worker_finished'
                self.on_stop()
                return
            buttons = self.player.buttons()
            dual = getattr(self.player, 'platform_id', None) == NDS
            touch = self.player.stylus() if dual else None
            stick = self.player.stick() if getattr(self.player, 'platform_id', None) == N64 else None
            if buttons != self.mask or touch != self._touch or stick != self._stick:
                fields = {'buttons': buttons}
                if stick is not None:
                    fields['stick'] = list(stick)
                if dual:
                    fields['touch'] = list(touch) if touch is not None else None
                self.wire.send('INPUT', fields, monotonic_ns()+50_000_000)
                self._touch, self._stick = touch, stick
                self.mask = buttons
                self.input_edges += 1
            picture, aspect, pcm = self.media.take()
            if picture is not None or pcm:
                self.player.present(picture, aspect, pcm)
        except (RuntimeError, ValueError, OSError) as exc:
            self.fault = str(exc)
            self.on_stop()

    def _packet(self, expected, deadline):
        kind, fields, data = self.wire.receive(deadline)
        if kind == 'FAULT':
            raise RuntimeError(str(fields.get('error', 'Worker error'))[:512])
        if kind != expected:
            raise ValueError('Expected desktop worker ' + expected)
        return fields, data

    def start(self, sram, deadline_ns):
        from PyQt6.QtCore import Qt, QTimer
        if self.attempted or self.stopping or sram.binding != self.binding:
            raise ValueError('Foreign or repeated desktop startup')
        self.attempted = True
        try:
            expected = StartupSramReceipt.from_record(sram)
            self.player = self.player_factory(title=self.plan.request.profile.library_name,
                                              on_stop=lambda: QTimer.singleShot(0, self._window_stop))
            self.player.open()
            self.box.confirm(deadline_ns)
            grant = _retain(self.folder, 'start-intent', dict(
                ticket=self.box.ticket.sha256, plan=self.plan_sha256, invocation=self.box.invocation,
                worker_pid=self.worker_pid, startup_sha256=expected.sha256, deadline_ns=deadline_ns))
            # After this one send the worker can enter CDLL. Never resend it.
            self.wire.send('STARTUP', {'plan': self.plan_sha256}, deadline_ns,
                           sram.payload.data if sram.payload else b'')
            reply, data = self._packet('READY', deadline_ns)
            if (data or reply.keys() != {'ready', 'startup_sha256'} or
                    reply['startup_sha256'] != expected.sha256):
                raise ValueError('Startup save readback differs')
            transcript = ProfiledTranscript(self.plan, self.plan_sha256)
            for direction, kind, payload in (
                ('parent', 'CONFIGURE', {'plan_sha256': self.plan_sha256}),
                ('worker', 'READY', reply['ready']),
                ('parent', 'START', {}),
            ):
                transcript.observe(direction, dict(version=2, run_id=self.binding.run_id, type=kind,
                                                  sequence=2 if kind == 'START' else 1, payload=payload))
            self.wire.send('START', {}, deadline_ns)
            self.media.ingest(*self._packet('FRAME', deadline_ns))
            reader = Thread(target=self._read, name='D1 desktop media', daemon=True)
            reader.start()
            self.reader = reader
            self.player.present(*self.media.take())
            self.timer = QTimer(self.player)
            self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.timeout.connect(self._tick)
            self.timer.start(4)
            proof = _retain(self.folder, 'playing', dict(grant=grant, worker=reply, first_frame=self.media.frame))
            remaining(deadline_ns)
            return ManagedStart(self.binding, self.worker_pid, proof, expected.restored_sram_sha256, expected.sha256)
        except (RuntimeError, ValueError, OSError, TypeError) as exc:
            self.fault = str(exc)
            raise

    def _window_stop(self):
        if not self.stopping and self.terminal_record is None:
            if self.player.error:
                self.fault = self.player.error
            self.on_stop()

    def command(self, request, deadline_ns):
        if (self.stopping or self.finished.is_set() or request.binding != self.binding
                or request.sequence != self.sequence + 1 or self.fault):
            raise ValueError('Foreign, repeated or inactive save command.')
        self.sequence = request.sequence
        self.last_request = request.sha256
        fields = dict(operation=request.operation, sequence=request.sequence, slot=request.slot,
                      request_sha256=request.sha256)
        self.wire.send('STATE', fields, deadline_ns, request.payload.data if request.payload else b'')
        try:
            row, payload = self.results.get(timeout=remaining(deadline_ns))
        except Empty as exc:
            raise TimeoutError(self.fault or 'Missing save-state acknowledgment') from exc
        self.last_request = None
        observed = _result(self.binding, row, payload, self.sequence, request.operation, request.slot,
                           request.sha256)
        _retain(self.folder, f'state-{self.sequence}', row)
        return observed

    def request_stop(self, deadline_ns):
        if self.stopping:
            return False
        self.stopping = True
        self.stop_source = (self.stop_source or getattr(self.player, 'exit_source', None)
                            or ('runtime_fault' if self.fault else 'manager_stop'))
        self.underruns_at_stop = getattr(self.player, 'underruns', None)
        self.stop_deadline = deadline_ns
        if self.timer is not None:
            self.timer.stop()
        if self.reader is not None and not self.finished.is_set():
            try:
                self.wire.send('STOP', {}, deadline_ns)
            except (ValueError, OSError) as error:
                self.fault = str(error)
        return True

    def terminal(self, deadline_ns=None):
        if self.terminal_record is not None:
            return self.terminal_record
        if not self.stopping and not self.finished.is_set() and not self.fault:
            return None
        if not self.stopping:
            self.request_stop(monotonic_ns()+5*_SECOND)
        if self.reader is not None and not self.finished.is_set():
            if deadline_ns is None and monotonic_ns() < self.stop_deadline:
                return None
            if deadline_ns is not None:
                self.finished.wait(max(0, (min(self.stop_deadline, deadline_ns)-monotonic_ns())/_SECOND))
            if not self.finished.is_set():
                self.fault = self.fault or 'Worker stop acknowledgment expired'
        if self.player:
            self.player.finish()
        # An overdue close still owns cleanup; it cannot turn into a clean termination.
        deadline = deadline_ns or self.stop_deadline
        if monotonic_ns() >= deadline:
            self.fault = self.fault or 'Desktop cleanup deadline expired'
            deadline = monotonic_ns()+3*_SECOND
        status = self.box.close(deadline, abort=self.closed is None)
        if self.reader is not None:
            self.reader.join(remaining(deadline))
            if self.reader.is_alive():
                raise RuntimeError('Desktop stream cleanup pending')
        error = self.fault or self.box.diagnostic_error
        sram = None
        try:
            if status != 0 or self.box.overflow or not self.closed or not self.results.empty():
                raise ValueError('Missing clean desktop worker exit')
            row, data = self.closed
            if (row.keys() != {'frames', 'sram'} or type(row['frames']) is not int
                    or not 0 < self.media.frame <= row['frames'] < 2**31):
                raise ValueError('Invalid final frame counter')
            sram = _result(self.binding, row['sram'], data, self.sequence+1, 'FINAL_SRAM')
        except (TypeError, ValueError) as exc:
            error = error or str(exc)
        evidence = dict(plan=self.plan_sha256, worker=self.worker_pid, invocation=self.box.invocation,
                        exit=status, frames=self.media.frame, packets=self.media.packets, pcm=self.media.samples,
                        input_edges=self.input_edges, error=error, clean_unit=self.box.closed,
                        stderr=self.box.stderr.decode('utf8', 'replace'), overflow=self.box.overflow,
                        diagnostic_error=self.box.diagnostic_error, underruns_at_stop=self.underruns_at_stop,
                        stop_source=self.stop_source,
                        sram=sram.receipt_sha256 if sram else None,
                        media_dropped_bytes=self.media.dropped,
                        desktop={key: getattr(self.player, key, None) for key in
                                 ('audio_device', 'audio_bytes', 'audio_dropped', 'underruns', 'paints',
                                  'audio_muted', 'audio_error', 'audio_cleanup_error',
                                  'audio_interruptions', 'audio_recoveries')})
        pin = _retain(self.folder, 'terminal', evidence)
        self.terminal_record = ManagedTerminal(
            self.binding, self.worker_pid, 'FAILED' if error else 'STOPPED', status,
            self.media.frame, (error,) if error else (), True, pin, sram)
        return self.terminal_record

    def finalize_save(self, verdict, deadline_ns):
        if (self.finalizing or self.terminal_record is None or verdict.binding != self.binding
                or verdict.worker_pid != self.worker_pid or verdict.terminal_sha256 != self.terminal_record.evidence_sha256
                or not self.box.closed):
            raise ValueError('Invalid desktop finalization')
        remaining(deadline_ns)
        self.finalizing = True
        pin = _retain(self.folder, 'finalization', dict(ticket=self.box.ticket.sha256,
                                                       verdict=asdict(verdict), sha256=verdict.sha256))
        release = ManagedSaveLeaseReceipt(self.binding, self.worker_pid, verdict.sha256, pin)
        # Retain the expected receipt even if the first read after publication fails.
        # Only a matching independent readback settles the lease.
        self.release = release
        self.lease.release(self.box.ticket, verdict, release)
        return self.read_save_finalization(deadline_ns)

    def read_save_finalization(self, deadline_ns=None):
        if deadline_ns:
            remaining(deadline_ns)
        if self.release is None:
            return None
        return self.lease.read_back(self.box.ticket, self.release)


class _Authority:
    def __init__(self, root, on_stop, player_factory):
        self.root = root
        self.on_stop = on_stop
        self.player_factory = player_factory

    def approved_core(self, platform_id):
        environment()
        pin = entry(platform_id)
        try:
            verified_core(self.root/'cores', platform_id)
        except FileNotFoundError as exc:
            raise ValueError('Import the verified local core for this console to enable direct play.') from exc
        return pin.artifact

    def reserve(self, candidate, deadline_ns):
        from .core_manager import verified_for_direct_play
        from services.libretro_runtime.desktop_recovery import TrialLease

        platform = candidate.platform_id
        route = candidate.route
        if not verified_for_direct_play(route):
            raise ValueError('This desktop player has not passed gameplay verification.')
        core = verified_core(self.root/'cores', route)
        if candidate.content.archive_member:
            from .managed_archive import verified_member
            data = verified_member(candidate, deadline_ns)
            cart = Cartridge(candidate.sha256, os.path.splitext(candidate.content.path)[1].lower(), data)
        else:
            cart = _cartridge(candidate)
        template = selected_template(route, entry(route), cart)
        candidate.verify_profiled_request(template.request)
        for folder in ('', 'sessions', 'saves', 'leases'):
            _private_tree(self.root/folder)
        box = Sandbox(template, core, cart.data)
        folder = self.root/'sessions'/box.ticket.run_id
        folder.mkdir(mode=0o700)
        lease = TrialLease(self.root)
        try:
            box.start(deadline_ns)
            _retain(folder, 'held', dict(ticket=box.ticket.sha256, pid=box.worker_pid, unit=box.unit,
                                         invocation=box.invocation, plan=box.plan.sha256,
                                         platform=platform, content=template.request.content_sha256,
                                         core=template.request.core_sha256))
            lease.acquire(candidate, box.ticket, deadline_ns)
            player = partial(self.player_factory, edition=candidate.local_file_id)
            return _Run(box, folder, lease, player, self.on_stop)
        except Exception as error:
            try:
                if box.proc is not None:
                    box.close(monotonic_ns()+5*_SECOND, abort=True)
            except (ValueError, OSError, RuntimeError) as cleanup:
                raise ManagedReservationUncertain(f'{error}. Unconfirmed service shutdown: {cleanup}') from error
            lease.close()
            _retain(folder, 'refusal', dict(error=str(error), stderr=box.stderr.decode('utf8', 'replace'),
                                           closed=box.closed))
            raise


class TrialRuntime(ManagedLibraryRuntime):
    """Run a sandboxed player per game using the existing desktop save store."""

    supports_archives = True

    def __init__(self):
        self._desktop_frames = {}
        self._fullscreen = set()
        self._display_provider = self._prepared_display = None
        self.root = data_home()/'retrovault/libretro'
        super().__init__(_Authority(self.root, self._request_end, self._create_player),
                         save_store=DirectSaveStore(self.root/'saves'))

    def core_installed(self, platform):
        """Inspect only our own pinned bytes, independently of service readiness."""
        try:
            verified_core(self.root/'cores', platform)
        except FileNotFoundError:
            return False
        return True

    def import_core(self, platform, path):
        """An explicit choice in Core Manager. No automatic search or overwrite."""
        with self._lock:
            if self.process_running():
                raise ValueError('Close the running game before importing a core.')
            root = self.root/'cores'
            _private_tree(root)
            installed = install_core(root, platform, path)
            verified_core(root, platform)
            return installed

    def set_desktop_frame(self, platform, frame):
        """Use only an already prepared decoration on the next desktop window."""
        if frame is None:
            self._desktop_frames.pop(platform, None)
        else:
            self._desktop_frames[platform] = frame

    def set_desktop_fullscreen(self, platform, enabled):
        """An app-side preference for future windows, never a worker request."""
        if enabled is True:
            self._fullscreen.add(platform)
        else:
            self._fullscreen.discard(platform)

    def set_desktop_display_provider(self, provider):
        self._display_provider = provider

    def launch(self, candidate):
        # Prepare optional local artwork before the managed startup clock begins.
        # Never send display settings or paths to the sandbox or the save store.
        if self._display_provider is None or type(candidate) is not DirectCoreCandidate:
            return super().launch(candidate)
        with self._lock:
            key = candidate.platform_id, candidate.local_file_id
            defaults = self._desktop_frames.get(key[0]), key[0] in self._fullscreen
            try:
                display = self._display_provider(*key, *defaults)
            except (OSError, ValueError, RuntimeError):
                display = defaults
            self._prepared_display = key, display
            try:
                return super().launch(candidate)
            finally:
                self._prepared_display = None

    def _save_state(self, operation, slot):
        with self._lock:
            player = getattr(self.active_process, 'player', None)
            invoke = super()._save_state
            if player is not None and (player.platform_id in (GENESIS, MASTER_SYSTEM)
                                       or player.core_id in ('desmume', 'desmume2015',
                                                            'mupen64plus_next', 'puae2021')):
                return player.during_state_transfer(operation, slot, invoke)
            return invoke(operation, slot)

    def _create_player(self, *, title, on_stop, edition=None):
        from .desktop_player import DesktopPlayer

        # Bind the window to its original run, even if a later game uses the same slot.
        owner = self.active_process

        def on_state(action, slot):
            with self._lock:
                if (owner is None or self.active_process is not owner or owner.stopping
                        or owner.finished.is_set() or owner.fault):
                    raise ValueError('The original desktop game is no longer active.')
                if action == 'save':
                    return self.save_state(slot)
                if action == 'load':
                    return self.load_state(slot)
                raise ValueError('Unknown state action.')

        player = DesktopPlayer(title=title, on_stop=on_stop, on_state=on_state)
        if owner is not None:
            platform = owner.plan.request.platform_id
            player.platform_id = platform
            player.core_id = owner.plan.request.profile.core_id
            decoration = self._desktop_frames.get(platform)
            fullscreen = platform in self._fullscreen
            if self._prepared_display and self._prepared_display[0] == (platform, edition):
                decoration, fullscreen = self._prepared_display[1]
            player.start_fullscreen = fullscreen is True
            if decoration is not None:
                player.set_desktop_frame(decoration)
        return player

    def _request_end(self):
        try:
            self.stop()
        except (OSError, RuntimeError, ValueError) as exc:
            self.last_error = f'Unable to confirm desktop stop. {exc}'
