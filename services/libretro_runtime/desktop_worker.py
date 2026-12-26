"""D1 worker loop for a pre-admitted desktop cartridge.

The manager authenticates the isolated process and its artifacts before
STARTUP. Only CoreClock calls the native session. Display and audio devices,
save paths and user input devices stay on the desktop side of the wire.
"""
from io import BytesIO
import math
from queue import Empty, Queue
import time

from .core import CoreSession
from .library_admission import SUPPORTED
from .library_supervisor import result_record
from .models import Limits
from .profiled_protocol import ProfiledTranscript, validate
from .worker_clock import CoreClock, DESKTOP_PLAY
from .worker_persistence import (
    SaveBinding, SavePayload, StartupSram, StartupSramReceipt, StateCommand, WorkerSaveSession,
)


_LIMITS = Limits()
_SHUTDOWN_NS = _LIMITS.shutdown_seconds * 1_000_000_000
_SAVE_NS = 3_000_000_000
_FRAME_WRITE_NS = 250_000_000


def _check(deadline):
    if time.monotonic_ns() >= deadline:
        raise TimeoutError('Desktop worker deadline expired')


class _SavePort:
    """Single pending operation. The clock thread never waits on the desktop."""

    def __init__(self, startup):
        self.startup = startup
        self.expected = StartupSramReceipt.from_record(startup)
        self.receipt = None
        self.commands = Queue(maxsize=1)
        self.results = Queue(maxsize=1)
        self.sequence = 0

    def startup_sram(self, binding):
        return self.startup

    def publish_startup(self, receipt):
        if self.receipt is not None or receipt != self.expected:
            raise ValueError('Unexpected startup SRAM receipt')
        self.receipt = receipt
        self.startup = None
        return receipt.sha256

    def receive_state(self, binding):
        try:
            return self.commands.get_nowait()
        except Empty:
            return None

    def publish_save(self, result):
        digest = result.sha256
        self.results.put_nowait(result)
        return digest

    def dispatch(self, fields, data):
        if fields.keys() != {'sequence', 'operation', 'slot', 'request_sha256'}:
            raise ValueError('Unexpected state command fields')
        command = StateCommand(self.expected.binding, fields['sequence'], fields['operation'],
                               fields['slot'], SavePayload.from_bytes(data) if data else None)
        pin = command.sha256
        if pin != fields['request_sha256'] or command.sequence != self.sequence + 1:
            raise ValueError('Foreign or repeated state command')
        self.sequence = command.sequence
        self.commands.put_nowait(command)
        return pin

    def result(self, request=None):
        try:
            result = self.results.get_nowait()
        except Empty:
            if request is not None:
                return None
            raise RuntimeError('Missing final SRAM receipt') from None
        final = request is None
        if (result.binding != self.expected.binding or result.sequence != self.sequence + int(final)
                or result.request_sha256 != request or (result.operation == 'FINAL_SRAM') != final):
            raise ValueError('Unexpected worker save result')
        return result


def _frame(wire, clock, snapshot, previous, deadline):
    if snapshot.picture is None:
        raise ValueError('The core did not produce video')
    w, h, rgb = snapshot.picture
    if (not 0 < w <= _LIMITS.width or not 0 < h <= _LIMITS.height or len(rgb) != w * h * 3
            or not math.isfinite(snapshot.aspect) or snapshot.aspect < 0):
        raise ValueError('Invalid desktop video geometry')
    aspect = float(snapshot.aspect or w / h)
    if snapshot.picture == previous:
        w, h, rgb = 0, 0, b''
    audio = BytesIO()
    clock.audio.drain(audio, clock.audio.capacity)
    pcm = audio.getvalue()
    fields = dict(frame=snapshot.frames, width=w, height=h, aspect=aspect, pcm=len(pcm))
    wire.send('FRAME', fields, deadline, rgb + pcm)
    _check(deadline)


def _stream(wire, clock, port, startup_deadline):
    """Keep one latest picture. Never replay commands or partially sent media."""
    clock.start_at = time.monotonic_ns() / 1_000_000_000
    frame, picture = 0, None
    pending, operation_end = None, None
    while True:
        if not frame:
            _check(startup_deadline)
        if clock.outcome is not None:
            raise RuntimeError('; '.join(clock.outcome.failures) or 'Worker ended before an owned stop')
        if pending is not None:
            _check(operation_end)
            result = port.result(pending)
            if result is not None:
                wire.send('RESULT', result_record(result), operation_end,
                          result.payload.data if result.payload else b'')
                _check(operation_end)
                pending, operation_end = None, None

        if clock.primed and clock.frame.frames > frame:
            snapshot = clock.frame
            cutoff = time.monotonic_ns() + _FRAME_WRITE_NS if frame else startup_deadline
            _frame(wire, clock, snapshot, picture, cutoff)
            if not frame:
                clock.audio_started_at = time.monotonic()
            frame, picture = snapshot.frames, snapshot.picture

        if frame and wire.ready():
            now = time.monotonic_ns()
            deadline = now + _SAVE_NS
            if pending is not None:
                deadline = min(operation_end, deadline)
            kind, fields, data = wire.receive(deadline)
            _check(deadline)
            if kind == 'STOP' and not fields and not data and pending is None:
                return now + _SHUTDOWN_NS
            if kind == 'STATE' and pending is None:
                pending = port.dispatch(fields, data)
                operation_end = deadline
            elif (kind == 'INPUT' and not data and 'buttons' in fields
                  and type(fields['buttons']) is int and 0 <= fields['buttons'] <= 0xffff):
                if getattr(clock, 'stick_enabled', False):
                    if fields.keys() != {'buttons', 'stick'}:
                        raise ValueError('Missing analog controls')
                    clock.queue_stick(fields['buttons'], fields['stick'])
                    continue
                stylus = getattr(clock, 'touch_enabled', False)
                if fields.keys() != ({'buttons', 'touch'} if stylus else {'buttons'}):
                    raise ValueError('Unexpected controls for this system')
                if stylus:
                    clock.queue_touch(fields['touch'])
                clock.buttons = fields['buttons']
            else:
                raise ValueError('Unexpected desktop command or unresolved state operation')
        else:
            time.sleep(0.001)


def _stop(clock, deadline, *, retain):
    # An owner failure can precede detection by the transport thread.
    if clock.outcome is not None:
        deadline = min(deadline, int(clock.outcome.decided_at * 1_000_000_000) + _SHUTDOWN_NS)
    clock.stop(retain_sram=retain)
    while clock.terminal is None:
        _check(deadline)
        time.sleep(0.001)
    _check(deadline)
    terminal = clock.terminal
    if terminal.failures or terminal.cleanup:
        raise RuntimeError('; '.join((*terminal.failures, *terminal.cleanup)))
    if retain and clock.outcome.primary != 'STOPPED':
        raise RuntimeError('Missing owned desktop stop')


def play(wire, plan, startup_deadline_ns, *, session_factory=CoreSession):
    """Consume one authenticated STARTUP and run through one owned stop."""
    if (type(startup_deadline_ns) is not int or
            not 0 < startup_deadline_ns - time.monotonic_ns() <= _LIMITS.startup_seconds * 1_000_000_000):
        raise TimeoutError('Invalid desktop worker startup deadline')
    transcript = ProfiledTranscript(plan, plan.sha256)
    if plan.candidate_sha256 is None or plan.request.platform_id not in SUPPORTED:
        raise ValueError('An approved managed Library edition is required')
    kind, fields, data = wire.receive(startup_deadline_ns)
    if kind != 'STARTUP' or fields != {'plan': transcript.plan_sha256} or type(data) is not bytes:
        raise ValueError('Unexpected desktop startup record')
    binding = SaveBinding(plan.request.run_id, transcript.plan_sha256)
    port = _SavePort(StartupSram(binding, SavePayload.from_bytes(data) if data else None))
    del data

    def check_startup():
        _check(startup_deadline_ns)

    def make_session(request):
        return session_factory(request, startup_deadline_ns=startup_deadline_ns)

    clock = CoreClock(make_session, plan.request, check_startup,
                      persistence=WorkerSaveSession(binding, port), session_seconds=DESKTOP_PLAY)
    check_startup()
    clock.start()
    try:
        while clock.ready is None:
            if clock.outcome is not None:
                raise RuntimeError('; '.join(clock.outcome.failures) or 'Worker ended before READY')
            check_startup()
            time.sleep(0.001)
        check_startup()
        ready = transcript.ready_payload(**clock.ready._asdict())
        validate(dict(version=2, type='READY', run_id=binding.run_id, sequence=1, payload=ready))
        if port.receipt != port.expected:
            raise RuntimeError('Missing startup SRAM receipt')
        wire.send('READY', dict(ready=ready, startup_sha256=port.receipt.sha256), startup_deadline_ns)
        if wire.receive(startup_deadline_ns) != ('START', {}, b''):
            raise ValueError('Expected one desktop START')
        check_startup()
        deadline = _stream(wire, clock, port, startup_deadline_ns)
    except BaseException as error:
        try:
            _stop(clock, time.monotonic_ns() + _SHUTDOWN_NS, retain=False)
        except Exception as secondary:
            error.add_note(f'Desktop worker cleanup: {secondary}')
        raise
    _stop(clock, deadline, retain=True)
    sram = port.result()
    wire.send('CLOSED', dict(frames=clock.frame.frames, sram=result_record(sram)), deadline,
              sram.payload.data if sram.payload else b'')
    _check(deadline)
