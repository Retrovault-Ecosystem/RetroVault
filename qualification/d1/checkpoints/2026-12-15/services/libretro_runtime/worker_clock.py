"""Single owner for native calls and frame pacing in the Qt worker."""

import math
from threading import Event, Lock, Thread
import time
from typing import NamedTuple

from .models import Limits


LIMITS = Limits()


class CoreReady(NamedTuple):
    options: dict
    fps: float
    source_rate: float | None
    width: int
    height: int


class CoreFrame(NamedTuple):
    frames: int = 0
    audio_frames: int = 0
    video_frames: int = 0
    picture: tuple | None = None
    aspect: float = 0.0


class CoreOutcome(NamedTuple):
    primary: str
    failures: tuple
    decided_at: float


class CoreEnd(NamedTuple):
    failures: tuple
    cleanup: tuple
    finished_at: float


class CoreClock:
    """One latest picture, one bounded PCM queue and scalar control signals.

    Qt reads published snapshots. Only this thread calls the session. PCMQueue
    permits its sole consumer to perform device writes outside the queue lock.
    """

    def __init__(self, make_session, request, check_startup, *, persistence=None):
        self.ready = self.audio = self.outcome = self.terminal = None
        self.frame = CoreFrame()
        self.primed = False
        self.start_at = self.audio_started_at = self.sink_free = None
        self.buttons = 0
        self._applied_buttons = 0
        self._cancel = Event()
        self._dispatch = Lock()
        self._persistence = persistence
        self.observations = None
        self._retain_sram = False
        self._thread = Thread(target=self._run, args=(make_session, request, check_startup),
                              name='d1-core-clock', daemon=True)

    def start(self):
        self._thread.start()

    def stop(self, *, retain_sram=False):
        with self._dispatch:
            self._retain_sram = retain_sram and (self._retain_sram or not self._cancel.is_set())
            self._cancel.set()

    def _claim(self):
        # Cancellation closes dispatch. One already claimed call can finish
        # before cleanup, and neither caller holds this lock during native code.
        with self._dispatch:
            return not self._cancel.is_set()

    def _produce(self, core):
        if not self._claim():
            return False
        buttons = self.buttons
        changes = buttons ^ self._applied_buttons
        while changes:
            button = (changes & -changes).bit_length() - 1
            mask = 1 << button
            core.input.set_button(button, bool(buttons & mask))
            changes ^= mask
        self._applied_buttons = buttons
        core.run_frame()
        if self.observations is not None:
            self.observations.frame(core, self)
        self.frame = CoreFrame(core.frames, core.audio.accepted_frames, core.video.count,
                               core.video.frame, core.av.geometry.aspect_ratio)
        return True

    def _prime(self, core, cutoff, check_startup, reserve):
        for number in range(8):
            if self._cancel.is_set() or core.environment.stop_requested:
                return False
            check_startup()
            if time.monotonic() >= cutoff:
                raise RuntimeError('Audio prefill deadline')
            if core.audio.capacity - core.audio.bytes < reserve:
                raise RuntimeError('Audio prefill budget exhausted')
            if not self._produce(core):
                return False
            check_startup()
            if time.monotonic() >= cutoff:
                raise RuntimeError('Audio prefill deadline')
            if core.environment.stop_requested:
                return False
            if core.audio.bytes >= 2400 * 4:
                self.primed = True
                return True
            if number % 2 == 1:
                self._cancel.wait(0.002)
        if self._cancel.is_set():
            return False
        raise RuntimeError('Audio prefill budget exhausted')

    def _check_lateness(self, lag, period, phase, core, reserve):
        if self.observations is not None:
            self.observations.timing(lag, phase)
        if lag > 4 * period:
            queued = core.audio.bytes
            failure = RuntimeError(
                f'Frame scheduling lateness exceeded ({phase}, lag_us={int(lag * 1_000_000)}, '
                f'frames={core.frames}, pcm_bytes={queued}, pcm_free={core.audio.capacity - queued}, '
                f'pcm_reserve={reserve}, sink_free={self.sink_free})')
            # A closing Qt window can race the observer's read of FAILURE.
            # Keep the same cause in the diagnostic worker's teardown record.
            report = getattr(self.observations, 'deadline_missed', None)
            if report is not None:
                try:
                    report(phase, core.frames, lag, 4 * period, queued, reserve, self.sink_free)
                except Exception as exc:
                    raise failure from exc
            raise failure

    def _play(self, core, fps, check_startup):
        period = 1.0 / fps
        reserve = 2 * math.ceil(48000 / fps) * 4
        deadline = self.start_at + LIMITS.session_seconds
        if not self._prime(core, self.start_at + 2, check_startup, reserve):
            return 'STOPPED'
        while self.audio_started_at is None:
            if self._cancel.wait(0.002):
                return 'STOPPED'
            check_startup()
        next_frame = self.audio_started_at + period
        trace = self.observations
        while not self._cancel.is_set() and not core.environment.stop_requested:
            # Keep the schedule anchored even if audio backpressure delays it.
            for attempt in range(2):
                if self._cancel.is_set() or core.environment.stop_requested:
                    return 'STOPPED'
                now = time.monotonic()
                if now >= deadline:
                    return 'COMPLETED'
                self._check_lateness(now - next_frame, period, 'before-frame', core, reserve)
                if attempt == 0 and self._persistence is not None and self._claim():
                    if trace is not None:
                        poll_start = time.monotonic_ns()
                    handled = self._persistence.service(core)
                    if trace is not None:
                        trace.poll_returned(poll_start, time.monotonic_ns())
                        if handled:
                            trace.state_boundary(core)
                    # Even an empty nonblocking poll can span a deschedule.
                    # Recheck the original target before waiting or dispatching.
                    now = time.monotonic()
                    phase = 'save-operation' if handled else 'save-poll'
                    self._check_lateness(now - next_frame, period, phase, core, reserve)
                    if now >= deadline:
                        return 'COMPLETED'
                if now < next_frame or core.audio.capacity - core.audio.bytes < reserve:
                    break
                if not self._produce(core):
                    return 'STOPPED'
                next_frame += period
                self._check_lateness(time.monotonic() - next_frame, period, 'after-frame', core, reserve)
            if trace is not None:
                wait_start = time.monotonic_ns()
            self._cancel.wait(0.002)
            if trace is not None:
                trace.wait_returned(wait_start, time.monotonic_ns())
        return 'STOPPED'

    def _run(self, make_session, request, check_startup):
        core = None
        primary = 'STOPPED'
        failures, cleanup = [], []
        try:
            if self._cancel.is_set():
                return
            check_startup()
            core = make_session(request)
            check_startup()
            if not self._claim():
                return
            av = core.prepare()
            if self._cancel.is_set():
                return
            check_startup()
            if self._persistence is not None:
                if not self._claim():
                    return
                self._persistence.start(core)
                check_startup()
            self.audio = core.audio
            self.ready = CoreReady(core.environment.effective_options(), float(av.timing.fps),
                                   getattr(av.timing, 'sample_rate', None),
                                   av.geometry.base_width, av.geometry.base_height)
            while self.start_at is None:
                if self._cancel.wait(0.002):
                    return
                check_startup()
            primary = self._play(core, self.ready.fps, check_startup)
            if (self._persistence is not None and self.audio_started_at is not None
                    and core.frames and not core.failure):
                with self._dispatch:
                    retain = self._retain_sram or not self._cancel.is_set()
                if retain:
                    self._persistence.finish(core)
        except BaseException as exc:
            failures.append(f'{type(exc).__name__}: {exc}'[:1024])
        finally:
            if core is not None and core.failure and core.failure not in failures:
                failures.insert(0, core.failure)
            self.outcome = CoreOutcome('FAILED' if failures else primary, tuple(failures), time.monotonic())
            if core is not None:
                try:
                    cleanup.extend(core.close())
                except BaseException as exc:
                    cleanup.append(f'core close: {type(exc).__name__}: {exc}'[:512])
                if core.failure and core.failure not in failures:
                    failures.append(core.failure)
                if self.observations is not None:
                    try:
                        self.observations.closed(core)
                    except BaseException as exc:
                        cleanup.append(f'Lifecycle retention: {exc}'[:512])
            self.terminal = CoreEnd(tuple(failures), tuple(cleanup), time.monotonic())
