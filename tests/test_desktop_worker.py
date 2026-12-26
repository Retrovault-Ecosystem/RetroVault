"""Desktop worker with the real D1 clock and entirely synthetic RGB, PCM and saves."""
from collections import deque
from dataclasses import replace
from threading import get_ident
from time import monotonic_ns
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.libretro_runtime import desktop_worker as worker
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for
from services.libretro_runtime.harmless_backend import HarmlessQtSession
from services.libretro_runtime.input import Joypad
from services.libretro_runtime.library_supervisor import result_record
from services.libretro_runtime.pcm_resample import JAGUAR_NTSC_FPS
from services.libretro_runtime.profiled_request import ProfiledCoreRequest, ProfiledWorkerPlan
from services.libretro_runtime.worker_persistence import (
    SaveBinding, SavePayload, SaveResult, StartupSram, StartupSramReceipt, StateCommand,
)


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'


def _plan(platform=NES):
    profile = core_profile_for(platform)
    pin = PinnedCoreArtifact(profile.filename, 100, '1' * 64)
    request = ProfiledCoreRequest(
        'fixture', platform, pin, CoreBuildPin(pin, profile.source_commit, '2'*64),
        '/d1/core/' + profile.filename, '/d1/content/game' + sorted(profile.content_suffixes)[0],
        '3'*64, 'fixture-1', (('example', 'enabled'),),
    )
    return ProfiledWorkerPlan(request, '4'*64, '5'*64, '6'*64, candidate_sha256='7'*64)


class SyntheticCore(HarmlessQtSession):
    def __init__(self, request, *, startup_deadline_ns):
        assert startup_deadline_ns > monotonic_ns()
        super().__init__(request)
        self.av.timing.sample_rate = request.profile.sample_rate_hz
        if request.profile.core_id == 'parallel_n64':
            self.av.timing.fps = 48681812 / (525 * (48681812 // 60 // 525))
        if request.profile.core_id == 'virtualjaguar':
            self.av.timing.fps = JAGUAR_NTSC_FPS
        self.input = Joypad()
        self.options = dict(request.expected_options)
        self.threads = {get_ident()}
        self.events = []
        self.cleanup = ()

    def prepare(self):
        self.phase = 'prepared'
        return super().prepare()

    def effective_options(self):
        return self.options

    def run_frame(self):
        self.threads.add(get_ident())
        self.input.poll()
        self.events.append(('frame', self.input.polled_mask()))
        super().run_frame()

    def restore_sram(self, raw):
        self.threads.add(get_ident())
        self.events.append(('restore', raw))

    def serialize_state(self):
        self.threads.add(get_ident())
        self.events.append(('save', self.frames))
        return b'state'

    def unserialize_state(self, raw):
        self.threads.add(get_ident())
        self.events.append(('load', raw))

    def snapshot_sram(self):
        self.threads.add(get_ident())
        self.events.append(('sram', self.frames))
        return b'new'

    def close(self):
        self.threads.add(get_ident())
        self.events.append(('close', self.frames))
        super().close()
        return self.cleanup


class Desktop:
    def __init__(self, platform=NES, initial=b'old'):
        self.plan = _plan(platform)
        self.binding = SaveBinding(self.plan.request.run_id, self.plan.sha256)
        self.inbox = deque([('STARTUP', {'plan': self.plan.sha256}, initial)])
        self.deadline = monotonic_ns() + 2_000_000_000
        self.outbox = []
        self.core = None
        self.fail_at = None

    def make_session(self, request, **kwargs):
        assert self.core is None
        self.core = SyntheticCore(request, **kwargs)
        return self.core

    def ready(self):
        return bool(self.inbox)

    def receive(self, deadline_ns):
        assert monotonic_ns() < deadline_ns
        return self.inbox.popleft()

    def send(self, kind, fields, deadline_ns, payload=b''):
        assert monotonic_ns() < deadline_ns
        self.outbox.append((kind, fields, deadline_ns, payload))
        if self.fail_at == kind:
            raise BrokenPipeError('uncertain delivery')
        if kind == 'READY':
            self.inbox.append(('START', {}, b''))
        if kind == 'CLOSED':
            assert self.core.closed

    def state(self, sequence, data=b''):
        op = 'LOAD_STATE' if data else 'SAVE_STATE'
        command = StateCommand(self.binding, sequence, op, 4, SavePayload.from_bytes(data) if data else None)
        fields = dict(sequence=sequence, slot=4, operation=op, request_sha256=command.sha256)
        return 'STATE', fields, data

    def run(self):
        worker.play(self, self.plan, self.deadline, session_factory=self.make_session)


@pytest.mark.parametrize('platform', worker.SUPPORTED)
def test_interactive_clock_transfer_and_save_order(platform):
    desktop = Desktop(platform)
    packets = []

    def respond(kind, fields, deadline, payload=b''):
        Desktop.send(desktop, kind, fields, deadline, payload)
        if kind == 'FRAME':
            packets.append(fields['frame'])
            size = fields['pcm']
            assert size % 4 == 0
            if len(packets) == 1:
                assert deadline == desktop.deadline
                assert payload[:-size] == desktop.core.picture[2]
                assert size >= 9600
                controls = {'buttons': 256}
                if platform == 'platform.nintendo.n64':
                    controls['stick'] = [0, 0]
                if platform == 'platform.nintendo.ds':
                    controls['touch'] = None
                desktop.inbox.append(('INPUT', controls, b''))
            else:
                assert 0 < deadline - monotonic_ns() <= 250_000_000
                assert fields['width'] == fields['height'] == 0 and len(payload) == size
                if len(packets) == 3:
                    desktop.inbox.append(desktop.state(1))
        elif kind == 'RESULT':
            if fields['sequence'] == 1:
                assert payload == b'state'
                desktop.inbox.append(desktop.state(2, payload))
            else:
                assert fields['sequence'] == 2 and not payload
                desktop.inbox.append(('STOP', {}, b''))

    desktop.send = respond
    desktop.run()
    core = desktop.core
    assert get_ident() not in core.threads and len(core.threads) == 1
    assert core.events[0] == ('restore', b'old')
    assert ('frame', 256) in core.events
    assert ('load', b'state') in core.events
    assert core.events[-2:] == [('sram', core.frames), ('close', core.frames)]
    assert len(packets) >= 3 and packets == sorted(set(packets))
    ready, fields, deadline, _ = desktop.outbox[0]
    assert ready == 'READY' and deadline == desktop.deadline
    assert fields['ready']['plan_sha256'] == desktop.plan.sha256
    assert fields['ready']['source_sample_rate'] == desktop.plan.request.profile.sample_rate_hz
    assert fields['startup_sha256'] == StartupSramReceipt.from_record(
        StartupSram(desktop.binding, SavePayload.from_bytes(b'old'))).sha256
    closed, fields, deadline, data = desktop.outbox[-1]
    assert closed == 'CLOSED' and deadline - monotonic_ns() <= 3_000_000_000
    final = SaveResult(desktop.binding, 3, 'FINAL_SRAM', None, 'OK', SavePayload.from_bytes(b'new'))
    assert fields == {'frames': core.frames, 'sram': result_record(final)} and data == b'new'


@pytest.mark.parametrize('case', ['missing-candidate', 'foreign-plan', 'extra-field', 'oversized', 'expired',
                                  'extended', 'wrong-kind'])
def test_reject_before_session(case):
    desktop = Desktop()
    kind, fields, data = desktop.inbox.pop()
    if case == 'missing-candidate':
        desktop.plan = replace(desktop.plan, candidate_sha256=None)
        fields['plan'] = desktop.plan.sha256
    if case == 'foreign-plan':
        fields['plan'] = '9'*64
    if case == 'extra-field':
        fields['untrusted'] = True
    if case == 'oversized':
        data = b'h' * (8 * 1024 * 1024 + 1)
    if case == 'expired':
        desktop.deadline = monotonic_ns() - 1
    if case == 'extended':
        desktop.deadline = monotonic_ns() + 16_000_000_000
    if case == 'wrong-kind':
        kind = 'START'
    desktop.inbox.append((kind, fields, data))
    with pytest.raises((ValueError, TimeoutError)):
        desktop.run()
    assert desktop.core is None and not desktop.outbox


def test_ready_mismatch_closes_core_without_play():
    desktop = Desktop()

    def wrong(request, **kwargs):
        core = Desktop.make_session(desktop, request, **kwargs)
        core.options.clear()
        return core

    desktop.make_session = wrong
    with pytest.raises(ValueError, match='observations'):
        desktop.run()
    assert desktop.core.closed and desktop.core.frames == 0
    assert not desktop.outbox


@pytest.mark.parametrize('case', ['replayed-state', 'wrong-receipt', 'bad-buttons', 'unexpected-payload',
                                  'duplicate-start', 'bad-stop'])
def test_invalid_command_no_final_sram(case):
    desktop = Desktop()

    def respond(kind, fields, deadline, payload=b''):
        Desktop.send(desktop, kind, fields, deadline, payload)
        if kind != 'FRAME' or len(desktop.outbox) > 2:
            return
        packet = desktop.state(1)
        if case == 'wrong-receipt':
            packet[1]['request_sha256'] = '3'*64
        if case == 'replayed-state':
            desktop.inbox.append(packet)
        desktop.inbox.append({
            'bad-buttons': ('INPUT', {'buttons': True}, b''),
            'unexpected-payload': ('INPUT', {'buttons': 123}, b'extra'),
            'duplicate-start': ('START', {}, b''),
            'bad-stop': ('STOP', {'additional': 1}, b''),
        }.get(case, packet))

    desktop.send = respond
    with pytest.raises(ValueError):
        desktop.run()
    assert desktop.core.closed
    assert not any(row[0] == 'CLOSED' for row in desktop.outbox)
    assert not any(event[0] == 'sram' for event in desktop.core.events)
    assert sum(event[0] == 'save' for event in desktop.core.events) <= 1


@pytest.mark.parametrize('failure', ['FRAME', 'RESULT', 'CLOSED', 'cleanup'])
def test_uncertain_writes_never_retried_and_cleanup_failure_withholds_closed(failure):
    desktop = Desktop(initial=b'')
    desktop.fail_at = failure

    def respond(kind, fields, deadline, payload=b''):
        Desktop.send(desktop, kind, fields, deadline, payload)
        if kind == 'FRAME' and len(desktop.outbox) == 2:
            if failure == 'cleanup':
                desktop.core.cleanup = ('unload failed',)
            desktop.inbox.append(desktop.state(1) if failure == 'RESULT' else ('STOP', {}, b''))

    desktop.send = respond
    if failure == 'cleanup':
        with pytest.raises(RuntimeError, match='unload failed'):
            desktop.run()
        assert all(row[0] != 'CLOSED' for row in desktop.outbox)
    else:
        with pytest.raises(BrokenPipeError):
            desktop.run()
        assert sum(row[0] == failure for row in desktop.outbox) == 1
    assert desktop.core.closed
    assert all(event[0] != 'restore' for event in desktop.core.events)


def test_startup_wait_cannot_move_first_frame_deadline(monkeypatch):
    desktop = Desktop()
    start = monotonic_ns()
    wall = Mock(return_value=start)
    monkeypatch.setattr(worker, 'time', Mock(monotonic_ns=wall, monotonic=lambda: start / 1e9,
                                           sleep=worker.time.sleep))

    def late(kind, fields, deadline, payload=b''):
        Desktop.send(desktop, kind, fields, deadline, payload)
        if kind == 'FRAME':
            wall.return_value = deadline

    desktop.send = late
    with pytest.raises(TimeoutError):
        desktop.run()
    assert desktop.core.closed and desktop.outbox[-1][0] == 'FRAME'


def test_owner_failure_cannot_restart_cleanup_deadline():
    clock = Mock(terminal=None, outcome=SimpleNamespace(decided_at=worker.time.monotonic() - 4))
    with pytest.raises(TimeoutError):
        worker._stop(clock, monotonic_ns() + 3_000_000_000, retain=False)
    clock.stop.assert_called_once_with(retain_sram=False)


def test_desktop_clock_crosses_four_hours_without_extending_frame_deadlines(monkeypatch):
    from services.libretro_runtime import worker_clock

    # Drive real clock dispatch with virtual ticks and no native code or sleeps.
    now = 100.0
    clock = worker.CoreClock(None, None, None, session_seconds=worker.DESKTOP_PLAY)
    clock.start_at = clock.audio_started_at = now
    clock._prime = lambda *_: True
    period = 1 / 60
    core = SimpleNamespace(audio=SimpleNamespace(capacity=65536, bytes=0),
                           frames=0, environment=SimpleNamespace(stop_requested=False))

    def advance(_target):
        nonlocal now
        now += period

    def frame(core):
        core.frames += 1
        if now >= clock.start_at + 14460:
            clock.stop(retain_sram=True)
        return True

    clock._wait_for_tick = advance
    clock._produce = frame
    monkeypatch.setattr(worker_clock, 'time', SimpleNamespace(monotonic=lambda: now))
    assert clock._play(core, 60, None) == 'STOPPED'
    assert core.frames >= 14460 * 60 and clock._retain_sram
    assert worker.CoreClock(None, None, None)._session_seconds == worker_clock.LIMITS.session_seconds
    for invalid in (True, 0, -1, 14401, float('inf'), 'infinity'):
        with pytest.raises(ValueError):
            worker.CoreClock(None, None, None, session_seconds=invalid)


@pytest.mark.parametrize('failure', [None, 'late-frame', 'late-save'])
def test_long_desktop_stream_keeps_per_operation_deadlines(monkeypatch, failure):
    now = 10**9
    start_deadline = now + 10**9
    frame = SimpleNamespace(frames=1, picture=(1, 1, b'abc'), aspect=1.0)
    clock = SimpleNamespace(primed=True, frame=frame, audio=Mock(capacity=10), outcome=None)
    wire, port = Mock(), Mock()
    pending = failure == 'late-save'
    commands = deque([('INPUT', {'buttons': 8}, b'')])
    port.result.return_value = None

    def send(kind, fields, deadline, payload):
        nonlocal now
        assert kind == 'FRAME'
        if fields['frame'] == 1:
            assert deadline == start_deadline
        else:
            assert deadline == now + 250_000_000
            if failure == 'late-frame':
                now = deadline

    def receive(deadline):
        assert deadline == now + 3_000_000_000
        return commands.popleft()

    def advance(_):
        nonlocal now
        if frame.frames == 1:
            now += 24 * 3600 * 10**9
            frame.frames += 1
            commands.append(('STATE' if pending else 'STOP', {}, b''))
        else:
            assert pending and not commands
            now += 3_000_000_000

    wire.ready.side_effect = lambda: bool(commands)
    wire.receive.side_effect = receive
    wire.send.side_effect = send
    monkeypatch.setattr(worker, 'time', SimpleNamespace(
        monotonic_ns=lambda: now, monotonic=lambda: now / 1e9, sleep=advance))
    if failure:
        with pytest.raises(TimeoutError):
            worker._stream(wire, clock, port, start_deadline)
    else:
        assert worker._stream(wire, clock, port, start_deadline) == now + worker._SHUTDOWN_NS
    assert wire.send.call_count == 2 and clock.buttons == 8
    assert port.dispatch.call_count == int(pending)


@pytest.mark.parametrize('mode,reported', [('play', '4h 30s'), ('check', 'infinity')])
def test_service_rejects_another_modes_runtime_limit(monkeypatch, mode, reported):
    from services.libretro_runtime import desktop_sandbox as sandbox

    unit = sandbox.unit_name('a' * 32)
    uid = sandbox.os.getuid()
    group = f'/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/{unit}'
    row = dict(LoadState='loaded', ActiveState='active', ControlGroup=group, MainPID='123',
               KillMode='control-group', NoNewPrivileges='yes', RuntimeMaxUSec=reported,
               InvocationID='b' * 32)
    monkeypatch.setattr(sandbox, '_show', lambda *_: row)
    with pytest.raises(RuntimeError, match='desktop constraints'):
        sandbox._inspect(unit, 1, mode)


def test_cartridge_without_battery_publishes_unavailable_without_payload():
    desktop = Desktop(initial=b'')

    def respond(kind, fields, deadline, payload=b''):
        Desktop.send(desktop, kind, fields, deadline, payload)
        if kind == 'FRAME' and len(desktop.outbox) == 2:
            desktop.core.snapshot_sram = Mock(side_effect=NotImplementedError)
            desktop.inbox.append(('STOP', {}, b''))

    desktop.send = respond
    desktop.run()
    closed, fields, _, data = desktop.outbox[-1]
    assert closed == 'CLOSED' and data == b''
    result = SaveResult(desktop.binding, 1, 'FINAL_SRAM', None, 'UNAVAILABLE', None)
    assert fields['sram'] == result_record(result)
