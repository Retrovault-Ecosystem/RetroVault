"""Offline checks for Library frame dispatch and bounded teardown telemetry."""

from importlib.util import module_from_spec, spec_from_file_location
import json
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.libretro_runtime import worker_clock
from services.libretro_runtime.worker_clock import CoreClock


# The assembler installs this source into the worker package.
_PATH = Path(__file__).resolve().parents[1] / 'qualification/d1/library-sessions/library_trace.py'
_SPEC = spec_from_file_location('services.libretro_runtime.library_trace', _PATH)
trace_module = module_from_spec(_SPEC)
_SPEC.loader.exec_module(trace_module)


def worker():
    request = SimpleNamespace(run_id='1' * 32, content_sha256='2' * 64, core_sha256='3' * 64,
                              approved_build=SimpleNamespace(manifest_sha256='4' * 64))
    plan = SimpleNamespace(request=request, sha256='5' * 64)
    trace = trace_module.Trace(plan, None)
    clock = CoreClock(None, request, None)
    clock.observations = trace
    clock.sink_free = 24792
    core = SimpleNamespace(frames=48, audio=SimpleNamespace(bytes=0, capacity=48000),
                           video=SimpleNamespace(count=48), video_callback=(2, 256, 224, 1440),
                           native_steps=[[op, 'returned'] for op in
                                         ('cdll', 'init', 'load_game', 'unload_game', 'deinit')])
    return clock, core, trace


def retained(trace, core):
    trace.closed(core)
    with patch.object(trace_module.os, 'write', side_effect=lambda fd, raw: len(raw)) as write:
        trace.retain()
        write.assert_called_once()
    fd, raw = write.call_args.args
    assert fd == 1 and len(raw) <= 2048 and raw.startswith(b'D1_LIBRARY_LIFECYCLE ')
    return json.loads(raw.split(b' ', 1)[1])


@pytest.mark.parametrize('phase', ['before-frame', 'after-frame', 'save-operation', 'save-poll'])
def test_overrun_survives_lost_transport_without_moving_the_schedule(phase):
    clock, core, trace = worker()
    period = 1 / 59.92274340431231
    with (patch.object(trace_module.time, 'monotonic_ns', side_effect=[100, 81000100]),
          patch.object(trace_module.time, 'thread_time_ns', side_effect=[70, 170]),
          patch.object(trace_module.time, 'process_time_ns', side_effect=[80, 380])):
        clock._check_lateness(-0.0005, period, 'before-frame', core, 6416)
        with pytest.raises(RuntimeError, match='Frame scheduling lateness exceeded'):
            clock._check_lateness(0.08045987299629331, period, phase, core, 6416)
    trace.edges = [[i, i, 256] for i in range(400, 409)]
    trace.boundaries = [[410, 410]]
    receipt = retained(trace, core)
    assert receipt['deadline_missed'] == {
        'phase': phase, 'frame': 48, 'lag_ns': 80459872, 'limit_ns': int(period * 4e9),
        'previous_phase': 'before-frame', 'checked_ns': 81000100, 'poll_ns': None, 'wait_ns': None,
        'qt_tick': None, 'pcm_bytes': 0, 'pcm_reserve': 6416, 'sink_free': 24792,
        'interval_ns': {'elapsed': 81000000, 'owner_cpu': 100, 'process_cpu': 300},
    }
    with pytest.raises(ValueError, match='Duplicate'):
        trace.deadline_missed(phase, 49, 0.1, period * 4, 0, 6416, 24792)
    assert retained(trace, core) == receipt


@pytest.mark.parametrize('fps', [1008307711 / 16777215, 53693175 / 262 / 3420, 60])
def test_exact_deadline_retains_the_original_success_schema(fps):
    clock, core, trace = worker()
    limit = 4 / fps
    trace.qt_tick(1.25, 47)
    clock._check_lateness(limit, 1 / fps, 'before-frame', core, 6400)
    clean = retained(trace, core)
    assert clean['max_lag'] == limit
    assert set(clean) == {'run_id', 'plan_sha256', 'core_sha256', 'content_sha256', 'manifest_sha256',
                          'frames', 'video_callbacks', 'video_callback', 'steps', 'edges', 'boundaries', 'max_lag'}
    with pytest.raises(RuntimeError, match='save-poll'):
        clock._check_lateness(math.nextafter(limit, math.inf), 1 / fps, 'save-poll', core, 6400)


def test_qt_tick_is_the_pair_seen_at_the_failed_check(monkeypatch):
    clock, core, trace = worker()
    core.frames = core.video.count = 64
    trace.wait_returned(52_477_426_849, 52_614_423_088)
    # These Qt times are synthetic. A tick may present the same snapshot again.
    trace.qt_tick(52.47, 63)
    trace.qt_tick(52.48, 64)
    trace.qt_tick(52.504410233, 64)

    def during_sample():
        # The Qt thread resumes between the owner's timestamp and failure delivery.
        trace.qt_tick(52.615, 65)
        return 120

    monkeypatch.setattr(trace_module, 'time', SimpleNamespace(
        monotonic_ns=lambda: 52_614_431_000, thread_time_ns=during_sample, process_time_ns=lambda: 300))
    with pytest.raises(RuntimeError, match='before-frame'):
        clock._check_lateness(.131598542, 16777215 / 1008307711, 'before-frame', core, 6400)
    trace.qt_tick(52.63, 66)
    missed = retained(trace, core)['deadline_missed']
    assert missed['qt_tick'] == {'at_ns': 52_504_410_233, 'frame': 64}
    assert missed['wait_ns'][0] < missed['qt_tick']['at_ns'] < missed['wait_ns'][1] < missed['checked_ns']


def test_first_qt_tick_after_failure_cannot_fill_missing_evidence():
    clock, core, trace = worker()
    with pytest.raises(RuntimeError, match='before-frame'):
        clock._check_lateness(.1, 1 / 60, 'before-frame', core, 6400)
    trace.qt_tick(1.25, 48)
    assert retained(trace, core)['deadline_missed']['qt_tick'] is None


def test_first_tick_cannot_invent_an_interval_or_hide_a_failure():
    clock, core, trace = worker()
    with pytest.raises(RuntimeError, match='before-frame'):
        clock._check_lateness(0.3535975297240981, 1 / 60, 'before-frame', core, 6400)
    assert retained(trace, core)['deadline_missed']['interval_ns'] is None
    with patch.object(trace, 'deadline_missed', side_effect=OSError('receipt failure')):
        with pytest.raises(RuntimeError, match='save-operation') as error:
            clock._check_lateness(0.09, 1 / 60, 'save-operation', core, 6400)
        assert isinstance(error.value.__cause__, OSError)


def simulated(monkeypatch, fps, *, due_ns=0, poll_ns=0, wait_ns=2_000_000, handled=False):
    """Advance time only in the stubbed persistence service or event wait."""
    clock, core, trace = worker()
    core.environment = SimpleNamespace(stop_requested=False)
    core.input = SimpleNamespace(polled_mask=lambda: 0)
    now = SimpleNamespace(ns=1_000_000_000)
    ticks = SimpleNamespace(monotonic=lambda: now.ns / 1e9, monotonic_ns=lambda: now.ns,
                            thread_time_ns=lambda: 100, process_time_ns=lambda: 200)
    monkeypatch.setattr(worker_clock, 'time', ticks)
    monkeypatch.setattr(trace_module, 'time', ticks)

    def poll(target):
        assert target is core
        now.ns += poll_ns
        return handled

    def wait(timeout):
        assert timeout == .002 and clock._cancel.wait.call_count <= 10
        now.ns += wait_ns
        return False

    clock._prime = lambda *_: True
    clock.start_at = 0
    clock.audio_started_at = (now.ns + due_ns) / 1e9 - 1 / fps
    clock._persistence = SimpleNamespace(service=Mock(side_effect=poll))
    clock._cancel.wait = Mock(side_effect=wait)
    # Stop at the first dispatch request. No native session, input or frame.
    clock._produce = Mock(return_value=False)
    return clock, core, trace


# Build 3 intervals. Inject each delay at either boundary, without assuming
# which cause applied to the real attempts.
DELAYS = [
    pytest.param(1008307711 / 16777215, 9, 96_930_789, 84_849_620, id='nes'),
    pytest.param(53693175 / 262 / 3420, 166, 73_660_989, 72_958_313, id='genesis'),
]


@pytest.mark.parametrize('fps,frames,elapsed,lag', DELAYS)
@pytest.mark.parametrize('where', ['empty-poll', 'command', 'wake'])
def test_stalls_reject_without_redispatch(monkeypatch, fps, frames, elapsed, lag, where):
    # Target inside the recorded nanosecond bin (the receipt truncates).
    wake = where == 'wake'
    clock, core, trace = simulated(monkeypatch, fps, due_ns=elapsed - lag - .25,
                                   poll_ns=0 if wake else elapsed, wait_ns=elapsed,
                                   handled=where == 'command')
    core.frames = core.video.count = frames
    phase = {'empty-poll': 'save-poll', 'command': 'save-operation', 'wake': 'before-frame'}[where]
    with pytest.raises(RuntimeError, match=phase):
        clock._play(core, fps, None)
    clock._produce.assert_not_called()
    clock._persistence.service.assert_called_once_with(core)
    assert clock._cancel.wait.call_count == int(wake)
    missed = retained(trace, core)['deadline_missed']
    assert missed['phase'] == phase and missed['frame'] == frames
    assert missed['previous_phase'] == ('save-poll' if wake else 'before-frame')
    assert missed['lag_ns'] == lag and missed['limit_ns'] == int(4e9 / fps)
    assert missed['interval_ns'] == dict(elapsed=elapsed, owner_cpu=0, process_cpu=0)
    start, end = 1_000_000_000, 1_000_000_000 + elapsed
    assert missed['checked_ns'] == end
    assert missed['poll_ns'] == [start, start if wake else end]
    assert missed['wait_ns'] == ([start, end] if wake else None)
    assert trace.boundaries == ([[frames, frames]] if where == 'command' else [])


@pytest.mark.parametrize('fps,frames,elapsed,lag', DELAYS)
@pytest.mark.parametrize('tracing', [True, False])
def test_already_due_frame_never_uses_pre_poll_time(monkeypatch, fps, frames, elapsed, lag, tracing):
    clock, core, trace = simulated(monkeypatch, fps, poll_ns=elapsed - 2_000_000)
    core.frames = frames
    if not tracing:
        clock.observations = None
    with pytest.raises(RuntimeError, match='save-poll'):
        clock._play(core, fps, None)
    clock._produce.assert_not_called()
    clock._cancel.wait.assert_not_called()
    clock._persistence.service.assert_called_once_with(core)
    assert not trace.boundaries and not trace.edges


@pytest.mark.parametrize('handled', [True, False])
def test_poll_crossing_target_dispatches_once_without_extra_wait(monkeypatch, handled):
    clock, core, trace = simulated(monkeypatch, 60, due_ns=500_000, poll_ns=750_000, handled=handled)
    assert clock._play(core, 60, None) == 'STOPPED'
    clock._produce.assert_called_once_with(core)
    clock._persistence.service.assert_called_once_with(core)
    clock._cancel.wait.assert_not_called()
    assert trace.boundaries == ([[48, 48]] if handled else [])
    assert trace.max_lag == pytest.approx(.00025)
    assert 'deadline_missed' not in retained(trace, core)


def test_poll_return_at_session_cutoff_never_dispatches(monkeypatch):
    clock, core, trace = simulated(monkeypatch, 60, poll_ns=15_625_000)
    clock.start_at = 1.015625 - worker_clock.LIMITS.session_seconds
    assert clock._play(core, 60, None) == 'COMPLETED'
    clock._produce.assert_not_called()
    clock._cancel.wait.assert_not_called()
    assert not trace.boundaries and trace.overrun is None


@pytest.mark.parametrize('fps', [1008307711 / 16777215, 21477272 / 357366, 53693175 / 262 / 3420])
@pytest.mark.parametrize('stop', ['session', 'late', 'abort', 'early', 'twice', 'session-first'])
def test_wake_crossing_session_end_only_finalizes_clean_play(monkeypatch, fps, stop):
    clock, core, trace = simulated(monkeypatch, fps, due_ns=3_000_000, wait_ns=137_000_000)
    # One wait crosses the frame and session deadlines. Swap their order
    # in the last case. A stop before expiry also closes the active interval.
    clock.start_at = (1.010 if stop == 'session-first' else 1.100) - worker_clock.LIMITS.session_seconds
    advance = clock._cancel.wait.side_effect

    def delayed(timeout):
        if stop in ('early', 'twice'):
            clock.stop(retain_sram=True)
        advance(timeout)
        if stop in ('late', 'twice', 'abort'):
            clock.stop(retain_sram=stop != 'abort')
        return clock._cancel.is_set()

    clock._cancel.wait.side_effect = delayed
    clock._persistence.start = Mock()
    clock._persistence.finish = Mock()
    core.prepare = Mock(return_value=SimpleNamespace(
        timing=SimpleNamespace(fps=fps), geometry=SimpleNamespace(base_width=256, base_height=224)))
    core.environment.effective_options = lambda: {}
    core.failure = None
    core.close = Mock(return_value=())
    clock._run(lambda _: core, None, lambda: None)
    clock._persistence.start.assert_called_once_with(core)
    clock._persistence.service.assert_called_once_with(core)
    clock._cancel.wait.assert_called_once_with(.002)
    clock._produce.assert_not_called()
    core.close.assert_called_once_with()
    assert not clock.terminal.cleanup
    if stop in ('early', 'twice', 'session-first'):
        assert clock.outcome.primary == ('COMPLETED' if stop == 'session-first' else 'STOPPED')
        assert not clock.terminal.failures and trace.overrun is None
        clock._persistence.finish.assert_called_once_with(core)
    else:
        assert clock.outcome.primary == 'FAILED'
        assert len(clock.terminal.failures) == 1 and 'Frame scheduling lateness' in clock.terminal.failures[0]
        assert trace.overrun['phase'] == 'before-frame'
        assert trace.overrun['wait_ns'] == (1_000_000_000, 1_137_000_000)
        assert trace.overrun['limit_ns'] == int(4e9 / fps)
        clock._persistence.finish.assert_not_called()


@pytest.mark.parametrize('late', [False, True])
def test_first_stop_at_frame_limit_or_next_float(monkeypatch, late):
    # A dyadic period makes the exact comparison representable.
    clock, core, trace = simulated(monkeypatch, 64, due_ns=3_906_250, wait_ns=125_000_000)
    at = clock.audio_started_at + 1 / 64 + 4 / 64
    advance = clock._cancel.wait.side_effect

    def delayed(timeout):
        with patch.object(worker_clock.time, 'monotonic', return_value=math.nextafter(at, math.inf) if late else at):
            clock.stop(retain_sram=True)
        advance(timeout)
        return True

    clock._cancel.wait.side_effect = delayed
    if late:
        with pytest.raises(RuntimeError, match='before-frame'):
            clock._play(core, 64, None)
    else:
        assert clock._play(core, 64, None) == 'STOPPED'
        assert trace.overrun is None
    clock._produce.assert_not_called()


@pytest.mark.parametrize('elapsed', [1_000_000, 137_000_000])
def test_stop_while_claiming_the_frame_checks_play_until_first_stop(monkeypatch, elapsed):
    clock, core, trace = simulated(monkeypatch, 60, wait_ns=elapsed)
    del clock._produce
    core.run_frame = Mock(side_effect=AssertionError('dispatch after cancellation'))
    # The owner can lose the CPU after checking the clock and before
    # claiming the frame. Cancellation wins the lock during that interval.
    advance = clock._cancel.wait.side_effect
    claim = clock._claim

    def before_dispatch():
        if clock._persistence.service.called:
            advance(.002)
            clock.stop(retain_sram=True)
        return claim()

    clock._claim = before_dispatch
    if elapsed > 4e9 / 60:
        with pytest.raises(RuntimeError, match='before-frame'):
            clock._play(core, 60, None)
        assert trace.overrun['lag_ns'] == elapsed
    else:
        assert clock._play(core, 60, None) == 'STOPPED'
        assert trace.overrun is None
    core.run_frame.assert_not_called()
    clock._persistence.service.assert_called_once_with(core)
    clock._cancel.wait.assert_not_called()


def test_cancellation_during_poll_closes_dispatch(monkeypatch):
    clock, core, trace = simulated(monkeypatch, 60)
    clock._persistence.service.side_effect = lambda _: clock.stop()
    del clock._produce  # exercise the real dispatch claim after cancellation
    core.run_frame = Mock(side_effect=AssertionError('dispatch after cancellation'))
    assert clock._play(core, 60, None) == 'STOPPED'
    core.run_frame.assert_not_called()
    clock._persistence.service.assert_called_once_with(core)
    assert trace.overrun is None


def test_failure_retains_only_latest_complete_pairs_inside_lifecycle_budget(monkeypatch):
    clock, core, trace = worker()
    end = 8_000_000_000_000_000_000
    ticks = Mock(side_effect=[end - 98_000_000, end])
    monkeypatch.setattr(trace_module, 'time', SimpleNamespace(
        monotonic_ns=ticks, thread_time_ns=lambda: 123, process_time_ns=lambda: 456))
    trace.edges = [[i, i, 256] for i in range(400, 409)]
    trace.boundaries = [[410, 410]]
    core.frames = core.video.count = 480
    for offset in range(100, 0, -1):
        trace.poll_returned(end - offset - 2, end - offset - 1)
        trace.wait_returned(end - offset - 1, end - offset)
        trace.qt_tick(end / 1e9 - offset, 480 - offset)
    clock._check_lateness(0, 1 / 60, 'save-poll', core, 6400)
    with pytest.raises(RuntimeError, match='before-frame'):
        clock._check_lateness(.098, 1 / 60, 'before-frame', core, 6400)
    missed = retained(trace, core)['deadline_missed']
    assert missed['poll_ns'] == [end - 3, end - 2] and missed['wait_ns'] == [end - 2, end - 1]
    assert missed['qt_tick'] == {'at_ns': end - 1_000_000_000, 'frame': 479}


@pytest.mark.parametrize('elapsed', [66_555_999, 66_556_000])
def test_x11_release_cutoff_and_single_send(monkeypatch, elapsed):
    clock, core, trace = worker()
    clock.buttons = 256
    core.input = SimpleNamespace(polled_mask=lambda: 256)
    trace.edges = [[1, 1, 0], [43, 43, 256]]
    ticks = Mock(side_effect=[1_000_000_000, 1_000_000_000 + elapsed])
    monkeypatch.setattr(trace_module, 'time', SimpleNamespace(monotonic_ns=ticks))

    def release(packet):
        clock.buttons = 0
        return len(packet)

    trace.channel = SimpleNamespace(send=Mock(side_effect=release))
    if elapsed == 66_556_000:
        with pytest.raises(TimeoutError, match='66.556 ms'):
            trace.frame(core, clock)
    else:
        trace.frame(core, clock)
    trace.channel.send.assert_called_once()
    raw, = trace.channel.send.call_args.args
    assert raw.startswith(b'D1_HELD ') and json.loads(raw[8:])['deadline_ns'] == 1_066_556_000


# NES-N reached the last wait with 997,228 to 1,008,621 ns left, depending
# on where the clock was read. These are synthetic injections at both bounds.
_NES_FPS = 1008307711 / 16777215
_WAIT_NS = 90_474_079


def paced_owner(monkeypatch, slack, *, platform='platform.nintendo.nes', saves=True):
    _, core, trace = worker()
    core.frames = core.video.count = 149
    core.environment = SimpleNamespace(stop_requested=False, effective_options=lambda: {})
    core.failure = None
    core.close = Mock(return_value=())
    core.prepare = lambda: SimpleNamespace(timing=SimpleNamespace(fps=_NES_FPS),
                                           geometry=SimpleNamespace(base_width=256, base_height=224))
    now = SimpleNamespace(ns=1_000_000_000, yields=[], parks=[], frames=[])
    ticks = SimpleNamespace(monotonic=lambda: now.ns / 1e9, monotonic_ns=lambda: now.ns,
                            thread_time_ns=lambda: 100, process_time_ns=lambda: 200)
    monkeypatch.setattr(worker_clock, 'time', ticks)
    monkeypatch.setattr(trace_module, 'time', ticks)

    def cooperate():
        now.yields.append(now.ns)
        now.ns += 50_100

    def park(timeout):
        now.parks.append(timeout)
        assert len(now.parks) == 1
        now.ns += _WAIT_NS
        return False

    def produce(target):
        assert target is core
        now.frames.append(now.ns)
        core.environment.stop_requested = True
        return True

    # Only substitute the worker module's scheduler reference.
    monkeypatch.setattr(worker_clock, 'os', SimpleNamespace(sched_yield=cooperate))
    port = SimpleNamespace(start=Mock(), service=Mock(return_value=False), finish=Mock())
    request = SimpleNamespace(platform_id=platform)
    clock = CoreClock(None, request, None, persistence=port if saves else None)
    clock._prime = lambda *_: True
    clock._produce = produce
    clock._cancel.wait = park
    clock.observations = trace
    clock.start_at = 1
    clock.audio_started_at = (now.ns + slack) / 1e9 - 1 / _NES_FPS
    return clock, core, now, port


@pytest.mark.parametrize('slack', [997_228, 1_008_621])
def test_nes_final_poll_interval_never_arms_the_late_timer(monkeypatch, slack):
    clock, core, now, port = paced_owner(monkeypatch, slack)
    target = clock.audio_started_at + 1 / _NES_FPS
    clock._run(lambda _: core, None, lambda: None)
    assert not now.parks and 0 < len(now.yields) <= 41
    assert len(now.frames) == 1 and target <= now.frames[0] / 1e9 < target + .000051
    assert clock.observations.wait_ns == (1_000_000_000, now.frames[0])
    assert clock.outcome.primary == 'STOPPED' and not clock.terminal.failures
    assert port.service.call_count == 2  # once per tick, never inside the yield loop
    port.finish.assert_called_once_with(core)
    core.close.assert_called_once_with()


@pytest.mark.parametrize('action', ['stalled', 'cancel-before', 'cancel-after'])
def test_nes_yield_does_not_rebase_or_hide_a_missed_frame(monkeypatch, action):
    clock, core, now, port = paced_owner(monkeypatch, 1_000_000)

    def interrupted():
        if action == 'cancel-before':
            clock.stop(retain_sram=True)
        now.ns += _WAIT_NS
        if action == 'cancel-after':
            clock.stop(retain_sram=True)

    clock._yield_cpu = Mock(side_effect=interrupted)
    clock._run(lambda _: core, None, lambda: None)
    clock._yield_cpu.assert_called_once_with()
    assert not now.parks and not now.frames
    port.service.assert_called_once_with(core)
    core.close.assert_called_once_with()
    if action == 'cancel-before':
        assert clock.outcome.primary == 'STOPPED' and not clock.terminal.failures
        port.finish.assert_called_once_with(core)
    else:
        assert clock.outcome.primary == 'FAILED' and len(clock.terminal.failures) == 1
        port.finish.assert_not_called()
        missed = retained(clock.observations, core)['deadline_missed']
        assert missed['phase'] == 'before-frame' and missed['frame'] == 149
        assert missed['wait_ns'] == [1_000_000_000, 1_000_000_000 + _WAIT_NS]
        assert missed['limit_ns'] == int(4e9 / _NES_FPS) < missed['lag_ns']


@pytest.mark.parametrize('path', ['snes', 'without-saves', 'full-queue', 'earlier', 'session-end'])
def test_only_a_dispatchable_imminent_nes_library_frame_can_yield(monkeypatch, path):
    clock, core, now, port = paced_owner(
        monkeypatch, 3_000_000 if path == 'earlier' else 1_000_000,
        platform='platform.nintendo.snes' if path == 'snes' else 'platform.nintendo.nes',
        saves=path != 'without-saves')
    if path == 'full-queue':
        core.audio.bytes = core.audio.capacity - 6_391
    if path == 'session-end':
        clock.start_at = 1.0005 - worker_clock.LIMITS.session_seconds
    clock._run(lambda _: core, None, lambda: None)
    assert now.parks == [.002] and not now.yields and not now.frames
    assert clock.outcome.primary == ('COMPLETED' if path == 'session-end' else 'FAILED')
    if path != 'session-end':
        port.finish.assert_not_called()


def test_nes_stalled_clock_caps_active_checks(monkeypatch):
    clock, core, now, port = paced_owner(monkeypatch, 1_000_000)
    clock._yield_cpu = Mock()
    clock._run(lambda _: core, None, lambda: None)
    clock._yield_cpu.assert_called_once_with()
    assert len(now.parks) == 1 and now.parks[0] == pytest.approx(.001)
    assert not now.frames and clock.outcome.primary == 'FAILED'
    port.finish.assert_not_called()
