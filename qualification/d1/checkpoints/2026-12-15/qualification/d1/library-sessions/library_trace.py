"""Fixture observations from the core owner. No synthetic input or host paths."""

import os
import time

from .library_admission import canonical


class Trace:
    def __init__(self, plan, channel):
        self.plan, self.channel = plan, channel
        self.edges, self.boundaries = [], []
        self.terminal = None
        self.max_lag = 0.0
        self.previous_tick = self.last_tick = self.overrun = None
        self.previous_phase = self.last_phase = None
        self.poll_ns = self.wait_ns = None
        self._qt_tick = self._qt_at_check = None

    def qt_tick(self, now, frame):
        # Qt publishes one immutable pair. A repeated frame is still a tick.
        self._qt_tick = (now, frame)

    def poll_returned(self, start_ns, end_ns):
        self.poll_ns = (start_ns, end_ns)

    def wait_returned(self, start_ns, end_ns):
        self.wait_ns = (start_ns, end_ns)

    def timing(self, lag, phase):
        self.max_lag = max(self.max_lag, lag)
        # Only two samples are needed to separate elapsed time from CPU time
        # between consecutive deadline checks. No I/O on this path.
        self.previous_tick = self.last_tick
        # Snapshot before the time sample. Qt may resume while the owner
        # constructs the failure, or before the lifecycle record is written.
        self._qt_at_check = self._qt_tick
        self.last_tick = (time.monotonic_ns(), time.thread_time_ns(), time.process_time_ns())
        self.previous_phase, self.last_phase = self.last_phase, phase

    def deadline_missed(self, phase, frame, lag, limit, queued, reserve, sink_free):
        if self.overrun is not None:
            raise ValueError('Duplicate worker clock failure')
        # Retain the last complete [start, return] pairs only on failure.
        # Their absolute times distinguish an earlier iteration from this miss.
        tick = None
        if self._qt_at_check is not None:
            now, snapshot_frame = self._qt_at_check
            # Scale only the fraction in floating point. Multiplying a large
            # absolute clock value by 1e9 can introduce additional rounding.
            seconds = int(now)
            at_ns = seconds * 1_000_000_000 + round((now - seconds) * 1_000_000_000)
            tick = dict(at_ns=at_ns, frame=snapshot_frame)
        self.overrun = dict(phase=phase, previous_phase=self.previous_phase,
                            checked_ns=self.last_tick[0], poll_ns=self.poll_ns, wait_ns=self.wait_ns,
                            qt_tick=tick,
                            frame=frame, lag_ns=int(lag * 1e9),
                            limit_ns=int(limit * 1e9), pcm_bytes=queued,
                            pcm_reserve=reserve, sink_free=sink_free, interval_ns=None)
        if self.previous_tick is not None:
            self.overrun['interval_ns'] = dict(zip(
                ('elapsed', 'owner_cpu', 'process_cpu'),
                (now - old for now, old in zip(self.last_tick, self.previous_tick, strict=True)),
                strict=True))

    def frame(self, core, clock):
        frames = core.frames
        mask = core.input.polled_mask()
        if not self.edges or self.edges[-1][2] != mask:
            if len(self.edges) >= 9 or mask not in (0, 1, 256):
                raise ValueError('Unexpected diagnostic input')
            self.edges.append([frames, core.video.count, mask])
        if not mask:
            return
        if frames - self.edges[-1][0] != 5:
            if frames - self.edges[-1][0] > 5:
                raise ValueError('Diagnostic press exceeded six frames')
            return
        # Only the private X server can deliver the physical release to Qt.
        # Stop the owner at six held frames without moving its frame schedule.
        deadline = time.monotonic_ns() + 66_556_000
        event = b'D1_HELD ' + canonical({
            'plan': self.plan.sha256, 'edge': len(self.edges), 'frames': frames,
            'callback': core.video.count, 'mask': mask, 'deadline_ns': deadline,
        })
        if self.channel.send(event) != len(event):
            raise OSError('Short input observation')
        while clock.buttons != 0 and time.monotonic_ns() < deadline:
            time.sleep(.0005)
        if clock.buttons or time.monotonic_ns() >= deadline:
            raise TimeoutError('Missing Qt release within 66.556 ms')

    def state_boundary(self, core):
        if core.input.polled_mask() != 0 or self.boundaries:
            raise ValueError('State operation must be unique and neutral')
        self.boundaries.append([core.frames, core.video.count])

    def closed(self, core):
        request = self.plan.request
        self.terminal = {
            'run_id': request.run_id, 'plan_sha256': self.plan.sha256,
            'core_sha256': request.core_sha256, 'content_sha256': request.content_sha256,
            'manifest_sha256': request.approved_build.manifest_sha256,
            'frames': core.frames, 'video_callbacks': core.video.count,
            'video_callback': core.video_callback, 'steps': core.native_steps,
            'edges': self.edges, 'boundaries': self.boundaries, 'max_lag': self.max_lag,
        }
        if self.overrun is not None:
            self.terminal['deadline_missed'] = self.overrun

    def retain(self):
        raw = b'D1_LIBRARY_LIFECYCLE ' + canonical(self.terminal)
        if not 0 < len(raw) <= 2048 or os.write(1, raw) != len(raw):
            raise OSError('Bounded worker lifecycle publication failed')
