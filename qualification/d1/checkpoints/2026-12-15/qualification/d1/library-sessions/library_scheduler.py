"""Managed Library diagnostic, entirely in the guest observer.

Arm after READY and verified save startup. No worker code, tracefs writes,
background reader or new authority. Disabled perf groups are filtered to two
verified TIDs before enabling. Each sample contains a monotonic timestamp only.
No adjacent task identities, stacks, addresses or raw trace records are retained.
"""
import fcntl
import json
import mmap
import os
from pathlib import Path
import re
import select
import struct
import time


# Linux x86-64 UAPI, fixed D1 guest. One group per vCPU. The numeric
# TASK_REPORT_MAX marker denotes a preempted runnable task in this kernel.
CPUS = tuple(range(4))
PAGE = 4096
PREEMPT = 256
SAMPLE = struct.Struct('<IHHQ')  # perf_event_header, PERF_SAMPLE_TIME
COUNTERS = struct.Struct('<QQQQ')  # count, enabled, running, lost
ENABLE, DISABLE, SET_FILTER = 0x2400, 0x2401, 0x40082406
GROUP = 1
HISTORY = 160
MAX_SAMPLES = 40_000
MAX_JSON = 48 * 1024
ROLES = ('owner', 'qt')
TRACE = Path('/sys/kernel/tracing/events/sched')
FIELDS = {'sched_switch': ('prev_pid', 'prev_state', 'next_pid'),
          'sched_wakeup': ('pid',), 'sched_process_exit': ('pid',)}


class Gap(Exception):
    """A fixed, non-authoritative reason for withholding attribution."""


def _check(ok, reason):
    if not ok:
        raise Gap(reason)


def _reason(error):
    if isinstance(error, Gap):
        return str(error)
    if isinstance(error, OSError):
        return f'os-error-{error.errno}'
    return type(error).__name__[:48]


def _before(deadline):
    _check(time.monotonic() < deadline, 'capture-timeout')


def _read(path, limit=8192):
    with path.open('rb', buffering=0) as source:
        raw = source.read(limit + 1)
        _check(raw and len(raw) <= limit and not source.read(1), 'invalid-metadata')
    return raw


def _trace_id(name, raw):
    _check(raw.startswith(b'name: ' + name.encode() + b'\n'), 'trace-name')
    match = re.findall(rb'^ID:\s*([0-9]+)$', raw, re.M)
    _check(len(match) == 1 and 0 < int(match[0]) < 65536, 'trace-id')
    for field in FIELDS[name]:
        size = b'8' if field == 'prev_state' else b'4'
        pattern = rb'field:[^;\n]+ ' + field.encode() + rb';\s*offset:\d+;\s*size:' + size + rb';'
        _check(len(re.findall(pattern, raw)) == 1, 'trace-fields')
    return int(match[0])


def _streams(tid):
    _check(type(tid) is int and 1 < tid < 2**31, 'invalid-tid')
    # No task text or externally supplied filter expression crosses this boundary.
    return (
        ('exit', 'sched_process_exit', f'pid == {tid}', PAGE),
        ('run', 'sched_switch', f'next_pid == {tid}', 32 * PAGE),
        ('ready', 'sched_switch',
         f'prev_pid == {tid} && (prev_state == 0 || prev_state == {PREEMPT})', 32 * PAGE),
        ('block', 'sched_switch',
         f'prev_pid == {tid} && prev_state != 0 && prev_state != {PREEMPT}', 32 * PAGE),
        ('wake', 'sched_wakeup', f'pid == {tid}', 32 * PAGE),
    )


def _attributes(event):
    # PERF_TYPE_TRACEPOINT, period 1, TIME only, TOTAL_TIME_ENABLED,
    # TOTAL_TIME_RUNNING, LOST. disabled | use_clockid. No inheritance.
    attr = bytearray(96)
    struct.pack_into('<II5Q', attr, 0, 2, len(attr), event, 1, 1 << 2, 1 | 2 | 16, 1 | (1 << 25))
    struct.pack_into('<i', attr, 92, time.CLOCK_MONOTONIC)
    return bytes(attr)


def _syscall():
    # Loaded only when the already-privileged guest observer arms the probe.
    import ctypes
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    syscall.restype = ctypes.c_long

    def perf_open(event, cpu, leader):
        attr = ctypes.create_string_buffer(_attributes(event))
        fd = syscall(298, attr, -1, cpu, leader, 8)  # perf_event_open, PERF_FLAG_FD_CLOEXEC
        if fd < 0:
            raise OSError(ctypes.get_errno(), 'perf_event_open')
        return fd
    return perf_open


def _task(directory, tid, leader):
    status = _read(directory / 'status')
    def values(key):
        rows = re.findall(rb'^' + key + rb':[ \t]+([0-9 \t]+)$', status, re.M)
        _check(len(rows) == 1, 'task-fields')
        return list(map(int, rows[0].split()))

    ns = values(b'NSpid')
    _check(values(b'Tgid') == [leader] and values(b'Pid') == [tid]
           and values(b'Uid') == values(b'Gid') == [60321] * 4
           and len(ns) == 2 and ns[0] == tid and (ns[1] == 1 if tid == leader else ns[1] > 1),
           'task-identity')
    raw = _read(directory / 'stat')
    head, sep, tail = raw.rpartition(b') ')
    _check(sep and head.startswith(f'{tid} ('.encode()) and len(tail.split()) >= 20, 'task-stat')
    started = int(tail.split()[19])  # starttime, field 22
    _check(started > 0, 'task-start')
    return dict(tid=tid, private_tid=ns[1], start_ticks=started)


class Linux:
    """Small syscall port. No shell, perf binary, global knob or tracefs instance."""

    def prepare(self, boot):
        system = os.uname()
        _check(system.sysname == 'Linux' and system.machine == 'x86_64'
               and system.release == '7.0.0-44-generic' and mmap.PAGESIZE == PAGE
               and time.CLOCK_MONOTONIC == 1, 'guest-abi')
        _check(_read(Path('/proc/sys/kernel/random/boot_id'), 80).strip() == boot.encode(), 'guest-boot')
        self.check_cpus()
        self.open_event = _syscall()
        ids = {name: _trace_id(name, _read(TRACE / name / 'format', 16384)) for name in FIELDS}
        _check(len(set(ids.values())) == len(ids), 'duplicate-trace-id')
        return ids

    def check_cpus(self):
        _check(_read(Path('/sys/devices/system/cpu/online'), 128).strip() == b'0-3', 'cpu-set')

    def tasks(self, leader):
        base = Path('/proc') / str(leader) / 'task'
        found = {}
        with os.scandir(base) as entries:
            for count, entry in enumerate(entries, 1):
                _check(count <= 32 and entry.name.isdecimal(), 'task-limit')
                tid = int(entry.name)
                if tid == leader:
                    role = 'qt'
                elif _read(base / entry.name / 'comm', 64) == b'd1-core-clock\n':
                    role = 'owner'
                else:
                    continue
                _check(role not in found, 'ambiguous-role')
                found[role] = _task(base / entry.name, tid, leader)
        _check(set(found) == set(ROLES), 'missing-role')
        return found

    def pin(self, tid):
        return os.pidfd_open(tid, os.O_EXCL)  # PIDFD_THREAD on the pinned kernel

    def alive(self, fd):
        return not select.select([fd], [], [], 0)[0]

    def ring(self, fd, expression, capacity):
        fcntl.ioctl(fd, SET_FILTER, expression.encode('ascii') + b'\0')
        # Writable metadata selects non-overwrite mode. Tail remains zero.
        return mmap.mmap(fd, PAGE + capacity, flags=mmap.MAP_SHARED,
                         prot=mmap.PROT_READ | mmap.PROT_WRITE, trackfd=False)

    def control(self, leader, command):
        fcntl.ioctl(leader, command, GROUP)

    def counts(self, fd):
        return os.read(fd, COUNTERS.size)

    def close(self, fd):
        os.close(fd)


def _samples(memory, capacity, counters, window_ns):
    # Group disable has completed before reading the fixed x86-64 perf ABI.
    _check(len(counters) == COUNTERS.size, 'short-counter')
    count, enabled, running, lost = COUNTERS.unpack(counters)
    _check(not lost, 'lost-events')
    _check(enabled == running and enabled >= window_ns > 0, 'incomplete-scheduling')
    head, tail, offset, size = struct.unpack_from('<4Q', memory, 1024)
    _check((tail, offset, size, len(memory)) == (0, PAGE, capacity, PAGE + capacity)
           and head == count * SAMPLE.size and head <= size, 'ring-incomplete')
    previous = 0
    for kind, _, length, stamp in SAMPLE.iter_unpack(memory[PAGE:PAGE+head]):
        # Reject LOST, THROTTLE, non-sample records and malformed ordering.
        _check(kind == 9 and length == SAMPLE.size and previous < stamp, 'bad-sample')
        previous = stamp
        yield stamp


def _timeline(events, start, stop, alive):
    """Discard pre-arm and post-exit samples, never join a reused TID."""
    events.sort()
    exits = [ns for ns, kind, cpu in events if kind == 'exit']
    # The common cutoff precedes pidfd polling and the four disarms. An exit
    # after that cutoff may legitimately follow an earlier live pidfd read.
    _check(not exits or exits[0] > stop or not alive, 'conflicting-exit')
    _check(alive or exits, 'missing-exit')
    end = min(exits[0], stop) if exits else stop
    _check(start < end, 'empty-lifetime')
    rows = [row for row in events if start < row[0] < end]
    _check(rows and all(x[0] < y[0] for x, y in zip(rows, rows[1:])), 'ambiguous-order')
    omitted = max(0, len(rows) - HISTORY)
    return dict(from_ns=rows[omitted-1][0] if omitted else start, until_ns=end,
                dropped_prefix=omitted, exit_ns=exits[0] if exits else None, events=rows[omitted:])


class Scheduler:
    """Single-use observer. Only release failures enter ordinary cleanup."""

    def __init__(self, freeze, boot, invocation, pid, gatefd, *, port=None):
        self.identity = dict(run_id=freeze['run'], boot_id=boot, invocation=invocation,
                             manifest_sha256=freeze['manifest_sha256'],
                             worker_pid=pid, observer_pid=freeze['observer_pid'])
        self.gatefd = gatefd  # borrowed from managed_run
        self.io = Linux() if port is None else port
        self.threads = {}
        self.fds = {}
        self.rings = []
        self.enabled = []
        self.resources = []
        self.errors = []
        self.issue = 'not-armed'
        self.attempted = self.stopped = False
        self.start_ns = self.stop_ns = None
        self.alive = {}

    def _own(self, label, close, *args):
        self.resources.append((label, close, args))

    def _release(self):
        while self.resources:
            label, close, args = self.resources.pop()
            try:
                close(*args)
            except Exception as error:
                self.errors.append(label + ': ' + _reason(error))

    def _pair(self, pid):
        _check(self.io.alive(self.gatefd), 'gate-exited')
        pair = self.io.tasks(pid)
        _check(pair['qt']['tid'] == pid and pair['owner']['tid'] != pid, 'thread-binding')
        return pair

    def start(self, binding, deadline):
        _check(not self.attempted and not self.stopped, 'duplicate-observer')
        self.attempted = True
        if any(binding.get(k) != v for k, v in self.identity.items()):
            self.issue = 'startup-binding'
            raise ValueError('Scheduler startup differs from the admitted worker')
        self.identity['plan_sha256'] = binding['plan_sha256']
        cutoff = min(deadline, time.monotonic() + .25)
        self.issue = 'setup-interrupted'
        try:
            _before(cutoff)
            ids = self.io.prepare(binding['boot_id'])
            pid = binding['worker_pid']
            self.threads = self._pair(pid)
            for role in ROLES:
                fd = self.io.pin(self.threads[role]['tid'])
                self._own(role + ' pidfd', self.io.close, fd)
                self.fds[role] = fd
            groups = []
            for cpu in CPUS:
                leader = -1
                for role in ROLES:
                    for kind, name, expression, size in _streams(self.threads[role]['tid']):
                        _before(cutoff)
                        label = f'cpu{cpu}/{role}/{kind}'
                        fd = self.io.open_event(ids[name], cpu, leader)
                        self._own(label + ' fd', self.io.close, fd)
                        memory = self.io.ring(fd, expression, size)
                        self._own(label + ' map', memory.close)
                        self.rings.append((cpu, role, kind, fd, memory, size))
                        if leader < 0:
                            leader = fd
                            groups.append((cpu, leader))
            _check(self._pair(pid) == self.threads, 'task-replaced')
            for cpu, leader in groups:
                _before(cutoff)
                self.enabled.append((cpu, leader))
                self.io.control(leader, ENABLE)
            self.start_ns = time.monotonic_ns()
            _check(all(self.io.alive(fd) for fd in (*self.fds.values(), self.gatefd)), 'arm-exit')
            _before(cutoff)
            self.issue = None
        except Exception as error:
            self.issue = _reason(error)
        finally:
            if self.issue:
                self.stop()
                self._release()

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        if not self.issue:
            try:
                self.stop_ns = time.monotonic_ns()
                self.alive = {key: self.io.alive(fd) for key, fd in self.fds.items()}
            except Exception as error:
                self.issue = _reason(error)
        while self.enabled:
            cpu, fd = self.enabled.pop()
            try:
                self.io.control(fd, DISABLE)
            except Exception as error:
                self.issue = self.issue or 'disable-failed'
                self.errors.append(f'cpu{cpu} disable: ' + _reason(error))
        if self.issue:
            # Do not leave a possibly enabled filter attached during teardown.
            self._release()

    def _read(self, deadline):
        _before(deadline)
        self.io.check_cpus()
        events = {role: [] for role in ROLES}
        n = 0
        for cpu, role, kind, fd, memory, size in self.rings:
            _before(deadline)
            for stamp in _samples(memory, size, self.io.counts(fd), self.stop_ns - self.start_ns):
                n += 1
                _check(n <= MAX_SAMPLES, 'record-cap')
                events[role].append((stamp, kind, cpu))
        result = {role: _timeline(events[role], self.start_ns, self.stop_ns, self.alive[role])
                  for role in ROLES}
        _before(deadline)
        return result

    def finish(self, deadline, cleanup):
        self.stop()
        row = dict(version=1, clock='CLOCK_MONOTONIC', binding=self.identity, threads=self.threads,
                   start_ns=self.start_ns, stop_ns=self.stop_ns, status='UNAVAILABLE')
        try:
            if not self.issue:
                rows = self._read(min(deadline, time.monotonic() + .15))
                _check(len(json.dumps(dict(row, history=rows), indent=2)) <= MAX_JSON, 'record-size')
        except Exception as error:
            self.issue = _reason(error)
        finally:
            self._release()
            cleanup.extend('scheduler ' + error for error in self.errors)
        if self.issue or self.errors:
            row['reason'] = self.issue or 'close-failed'
        else:
            row.update(status='CAPTURED', history=rows)
        return row


def _interval(history, lo, hi, start, stop, markers):
    """Partition a covered wait in guest scheduler time, never host CPU time."""
    begin, end = history['from_ns'], history['until_ns']
    dropped = history['dropped_prefix']
    exited = history['exit_ns']
    _check(all(type(n) is int for n in (start, stop, begin, end, dropped)) and
           0 < start <= begin < lo < hi < end <= stop and 0 <= dropped <= MAX_SAMPLES
           and (dropped > 0) == (begin > start)
           and (exited is None or (type(exited) is int and exited >= end))
           and end == (min(exited, stop) if exited is not None else stop), 'missing-window')
    events = history['events']
    _check(type(events) is list and 0 < len(events) <= HISTORY
           and (not dropped or len(events) == HISTORY), 'missing-events')
    durations = dict(scheduled=0, runnable=0, blocked=0)
    states = {'run': 'scheduled', 'ready': 'runnable', 'block': 'blocked', 'wake': 'runnable'}
    expected = {'run': 'runnable', 'ready': 'scheduled', 'block': 'scheduled', 'wake': 'blocked'}
    previous = last_event = begin
    state = current_cpu = None
    changes = []
    scheduled_wakes = []
    spans = []
    for stamp, kind, cpu in events:
        _check(type(stamp) is int and last_event < stamp < end and type(cpu) is int and cpu in CPUS
               and kind in states, 'inconsistent-events')
        last_event = stamp
        _check(stamp not in (lo, hi), 'ambiguous-edge')
        if kind == 'wake' and state == 'scheduled':
            # sched_wakeup may be reported on another CPU before the task
            # switches out. Keep the full span and its original switch-in CPU.
            scheduled_wakes.append([stamp, kind, cpu])
            continue
        _check((state is None or expected[kind] == state)
               and (current_cpu is None or cpu == current_cpu), 'inconsistent-events')
        if state == 'scheduled':
            spans.append((previous, stamp, current_cpu))
        if stamp > lo and previous < hi:
            _check(state is not None, 'no-leading-state')
            durations[state] += min(hi, stamp) - max(lo, previous)
        if lo < stamp < hi:
            changes.append([stamp, kind, cpu])
        state = states[kind]
        current_cpu = cpu if state == 'scheduled' else None
        previous = stamp
    if previous < hi:
        durations[state] += hi - max(previous, lo)
    if state == 'scheduled':
        spans.append((previous, end, current_cpu))
    _check(all(any(left < t < right for left, right, _ in spans) for t in markers),
           'unscheduled-marker')
    _check(sum(durations.values()) == hi-lo, 'incomplete-partition')
    result = dict(durations_ns=durations, transitions=changes)
    if scheduled_wakes:
        # Include notifications from the entire validated history, even
        # outside the measured wait. Only real transitions partition time.
        result['scheduled_wakes'] = scheduled_wakes
    return result, spans


def _verify_cpus(owner, qt):
    """A guest vCPU cannot run both threads at once, even across migrations."""
    i = j = 0
    while i < len(owner) and j < len(qt):
        a, b, cpu = owner[i]
        c, d, other = qt[j]
        _check(cpu != other or b <= c or d <= a, 'concurrent-on-one-cpu')
        if b <= d:
            i += 1
        else:
            j += 1


def wait_observation(record, binding, lifecycle):
    """Offline readback against the independently verified exchange and owner record.

    No scheduling outcome can override playback, either deadline, or teardown.
    'scheduled' includes time when the guest vCPU itself did not run.
    """
    try:
        _check(record['status'] == 'CAPTURED' and record['clock'] == 'CLOCK_MONOTONIC'
               and type(record['version']) is int and record['version'] == 1, 'unavailable')
        fields = ('worker_pid', 'observer_pid', 'boot_id', 'invocation',
                  'run_id', 'plan_sha256', 'manifest_sha256')
        _check(record['binding'] == {k: binding[k] for k in fields}
               and all(lifecycle[k] == binding[k] for k in ('run_id', 'plan_sha256')), 'foreign-record')
        threads = record['threads']
        _check(set(threads) == set(record['history']) == set(ROLES)
               and threads['qt']['tid'] == binding['worker_pid']
               and threads['qt']['private_tid'] == 1 and threads['owner']['private_tid'] > 1
               and threads['owner']['tid'] != threads['qt']['tid']
               and all(type(r[k]) is int and r[k] > 0 for r in threads.values()
                       for k in ('tid', 'private_tid', 'start_ticks')), 'role-identity')
        miss = lifecycle['deadline_missed']
        lo, hi = miss['wait_ns']
        check, elapsed = miss['checked_ns'], miss['interval_ns']['elapsed']
        _check(miss['phase'] == 'before-frame' and miss['frame'] == lifecycle['frames']
               and all(type(n) is int for n in (lo, hi, check, elapsed))
               and 0 < check-elapsed <= lo < hi <= check, 'stale-wait')
        # Both owner timestamps and any Qt timestamp inside the wait must
        # originate on a scheduled thread. A stale Qt tick gives no such anchor.
        markers = {'owner': (lo, hi), 'qt': ()}
        tick = miss.get('qt_tick')
        if tick is not None:
            at = tick['at_ns']
            _check(type(at) is int and 0 < at <= check, 'invalid-qt-time')
            if lo <= at <= hi:
                markers['qt'] = (at,)
        result, spans = {}, {}
        for role in ROLES:
            result[role], spans[role] = _interval(record['history'][role], lo, hi,
                                                 record['start_ns'], record['stop_ns'], markers[role])
        _verify_cpus(spans['owner'], spans['qt'])
        return dict(status='OBSERVED', wait_ns=[lo, hi], **result)
    except (Gap, KeyError, ValueError, TypeError) as error:
        return dict(status='UNKNOWN', reason=_reason(error))

