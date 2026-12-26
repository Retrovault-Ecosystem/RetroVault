"""Single owner for native calls and frame pacing in the Qt worker."""

import math
import os
from threading import Event, Lock, Thread
import time
from typing import NamedTuple

from .models import Limits


LIMITS = Limits()
# Only the interactive desktop worker opts in. No numeric or wire value
# (including None) can disable the timed session used by qualification.
DESKTOP_PLAY = object()
_POLL_SECONDS = 0.002
_YIELD_INTERVAL = 0.00005
_MAX_CLOCK_READS = 65_536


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

    def __init__(self, make_session, request, check_startup, *, persistence=None, session_seconds=None):
        if session_seconds is None:
            session_seconds = LIMITS.session_seconds
        if session_seconds is DESKTOP_PLAY:
            session_seconds = math.inf
        elif type(session_seconds) is not int or not 0 < session_seconds <= 14400:
            raise ValueError('Invalid bounded play time.')
        self._session_seconds = session_seconds
        self.ready = self.audio = self.outcome = self.terminal = None
        self.frame = CoreFrame()
        self.primed = False
        self.start_at = self.audio_started_at = self.sink_free = None
        self.buttons = 0
        self._track_vi = (getattr(getattr(request, 'selected_core', None), 'filename', None)
                          in ('parallel_n64_libretro.so', 'hatarib_libretro.so', 'hatari_libretro.so'))
        self.stick_enabled = getattr(request, 'platform_id', None) == 'platform.nintendo.n64'
        self._analog_pad = (0, (0, 0))
        self.touch_enabled = getattr(request, 'platform_id', None) == 'platform.nintendo.ds'
        self._touch_lock = Lock()
        self._pending_touch = []
        self._applied_buttons = 0
        self._cancel = Event()
        self._cancel_at = None
        self._dispatch = Lock()
        self._persistence = persistence
        # Keep the existing pacing for other profiles and non-Library sessions.
        self._yield_cpu = (getattr(os, 'sched_yield', None)
                           if persistence is not None and getattr(request, 'platform_id', None) == 'platform.nintendo.nes'
                           else None)
        self.observations = None
        self._retain_sram = False
        self._thread = Thread(target=self._run, args=(make_session, request, check_startup),
                              name='d1-core-clock', daemon=True)

    def start(self):
        self._thread.start()

    def stop(self, *, retain_sram=False):
        with self._dispatch:
            if not self._cancel.is_set():
                self._cancel_at = time.monotonic()
            self._retain_sram = retain_sram and (self._retain_sram or not self._cancel.is_set())
            self._cancel.set()

    def _claim(self):
        # Cancellation closes dispatch. One already claimed call can finish
        # before cleanup, and neither caller holds this lock during native code.
        with self._dispatch:
            return not self._cancel.is_set()

    def queue_stick(self, buttons, axes):
        if (not self.stick_enabled or type(buttons) is not int or not 0 <= buttons <= 65535
                or type(axes) is not list or len(axes) != 2
                or any(type(n) is not int or not -32768 <= n <= 32767 for n in axes)):
            raise ValueError('Invalid analog input')
        # One immutable snapshot prevents mixing the stick from one
        # desktop tick with buttons from a different tick.
        self._analog_pad = buttons, tuple(axes)

    def queue_touch(self, point):
        if not self.touch_enabled or (point is not None and (
                type(point) is not list or len(point) != 2
                or any(type(v) is not int for v in point)
                or not (0 <= point[0] < 256 and 0 <= point[1] < 192))):
            raise ValueError('Unexpected stylus input')
        with self._touch_lock:
            pending = self._pending_touch
            # Preserve both edges of a tap between native polls. Consecutive
            # drag updates need only the latest position before a frame.
            if pending and (point is None) == (pending[-1] is None):
                pending.pop()
            if len(pending) >= 8:
                raise ValueError('Too many stylus transitions')
            pending.append(None if point is None else tuple(point))

    def _produce(self, core):
        if not self._claim():
            return False
        buttons = self.buttons
        if self.stick_enabled:
            buttons, core.input.stick = self._analog_pad
        changes = buttons ^ self._applied_buttons
        while changes:
            button = (changes & -changes).bit_length() - 1
            mask = 1 << button
            core.input.set_button(button, bool(buttons & mask))
            changes ^= mask
        self._applied_buttons = buttons
        if self.touch_enabled:
            with self._touch_lock:
                if self._pending_touch:
                    core.input.touch = self._pending_touch.pop(0)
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

    def _end_play(self, core, next_frame, period, reserve, deadline):
        # A late wake or a lost dispatch claim can cross both cutoffs.
        # A missed frame during active play must block final SRAM. Time
        # spent shutting down after the first stop does not count as play.
        with self._dispatch:
            stopped = self._cancel_at
        end = min(deadline, stopped) if stopped is not None else deadline
        if end - next_frame > 4 * period:
            self._check_lateness(time.monotonic() - next_frame, period, 'before-frame', core, reserve)
        return 'STOPPED' if stopped is not None else 'COMPLETED'

    def _wait_for_tick(self, target):
        """Avoid parking the NES owner across an imminent, dispatchable frame."""
        if target is None:
            self._cancel.wait(_POLL_SECONDS)
            return
        now = time.monotonic()
        if target - now > _POLL_SECONDS:
            self._cancel.wait(_POLL_SECONDS)
            return

        # A short timed wait can wake much later than requested in a guest.
        # Stay runnable for at most the last poll interval. Yield to peers on
        # entry and every 50 us, without holding a lock or running core code.
        # The caller still checks lateness against the original target.
        yield_at = now
        for _ in range(_MAX_CLOCK_READS):
            if now >= target or self._cancel.is_set():
                return
            if now >= yield_at:
                self._yield_cpu()
                yield_at = now + _YIELD_INTERVAL
            now = time.monotonic()
        # Bound active work even on a coarse or stalled clock.
        if now < target:
            self._cancel.wait(min(_POLL_SECONDS, target - now))

    def _play(self, core, fps, check_startup):
        period = 1.0 / fps
        reserve = 2 * math.ceil(48000 / fps) * 4
        deadline = self.start_at + self._session_seconds
        if not self._prime(core, self.start_at + 2, check_startup, reserve):
            return 'STOPPED'
        while self.audio_started_at is None:
            if self._cancel.wait(0.002):
                return 'STOPPED'
            check_startup()
        if self._track_vi:
            fps = core.av.timing.fps
            period, reserve = 1.0 / fps, 8 * math.ceil(48000 / fps)
        next_frame = self.audio_started_at + period
        trace = self.observations
        while True:
            # Keep the schedule anchored even if audio backpressure delays it.
            wait_target = None
            for attempt in range(2):
                if core.environment.stop_requested:
                    return 'STOPPED'
                now = time.monotonic()
                if self._cancel.is_set() or now >= deadline:
                    return self._end_play(core, next_frame, period, reserve, deadline)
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
                if now < next_frame:
                    if (self._yield_cpu is not None and next_frame < deadline
                            and core.audio.capacity - core.audio.bytes >= reserve):
                        wait_target = next_frame
                    break
                if core.audio.capacity - core.audio.bytes < reserve:
                    break
                if not self._produce(core):
                    if self._cancel.is_set():
                        return self._end_play(core, next_frame, period, reserve, deadline)
                    return 'STOPPED'
                if self._track_vi and fps != core.av.timing.fps:
                    # The session has already verified the new scan rate.
                    # Stay anchored to the last target, never to wall time.
                    fps = core.av.timing.fps
                    period, reserve = 1.0 / fps, 8 * math.ceil(48000 / fps)
                next_frame += period
                self._check_lateness(time.monotonic() - next_frame, period, 'after-frame', core, reserve)
            if trace is not None:
                wait_start = time.monotonic_ns()
            self._wait_for_tick(wait_target)
            if trace is not None:
                trace.wait_returned(wait_start, time.monotonic_ns())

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
