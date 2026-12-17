"""Managed Library diagnostic, entirely in the guest observer.

Arm after READY and verified save startup. No worker code, tracefs writes,
background reader or new authority. Disabled perf groups are filtered to two
verified TIDs before enabling. Each sample contains a monotonic timestamp only.
One filtered sched_switch identifies both ends of a direct handoff. No unrelated
task identities, stacks, addresses or raw trace records are retained.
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
MAX_NS = (1 << 63) - 1
POLL_HISTORY = 64
POLL_LIMIT_NS = 25_000_000
ROLES = ('owner', 'qt')
PEER = {'owner': 'qt', 'qt': 'owner'}
DIRECT = {'handoff-ready': 'ready', 'handoff-block': 'block'}
TRACE = Path('/sys/kernel/tracing/events/sched')
FIELDS = {'sched_switch': ('prev_pid', 'prev_state', 'next_pid'),
          'sched_wakeup': ('pid',), 'sched_process_exit': ('pid',)}


class Gap(Exception):
    """A fixed, non-authoritative reason for withholding attribution."""


class CoverageGap(Gap):
    """Retain only the first counter that failed the time coverage check."""

    def __init__(self, stream, enabled, running, window_ns):
        super().__init__('incomplete-scheduling')
        cpu, role, kind = stream
        self.detail = dict(cpu=cpu, role=role, kind=kind, enabled_ns=enabled,
                           running_ns=running, required_ns=window_ns)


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


def _streams(tid, peer):
    _check(all(type(t) is int and 1 < t < 2**31 for t in (tid, peer)) and tid != peer,
           'invalid-tid')
    # Each direction has one producer, the outgoing role. Never sample a
    # direct switch again through either role's ordinary run or departure.
    other = f'prev_pid == {tid} && next_pid != {peer}'
    direct = f'prev_pid == {tid} && next_pid == {peer}'
    ready = f'(prev_state == 0 || prev_state == {PREEMPT})'
    blocked = f'prev_state != 0 && prev_state != {PREEMPT}'
    # 121 data + 7 metadata pages per role per CPU. Four MiB in all.
    return (
        ('exit', 'sched_process_exit', f'pid == {tid}', PAGE),
        ('run', 'sched_switch', f'next_pid == {tid} && prev_pid != {peer}', 32 * PAGE),
        ('ready', 'sched_switch', f'{other} && {ready}', 32 * PAGE),
        ('block', 'sched_switch', f'{other} && {blocked}', 16 * PAGE),
        ('wake', 'sched_wakeup', f'pid == {tid}', 16 * PAGE),
        ('handoff-ready', 'sched_switch', f'{direct} && {ready}', 8 * PAGE),
        ('handoff-block', 'sched_switch', f'{direct} && {blocked}', 16 * PAGE),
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


def _failure_bounds(cpu, start, disarm):
    """Use only the verified exchange-failure sample, never a cleanup read."""
    try:
        first, last = cpu['last_live'], cpu['after_failure']
        cut, end = last['started_ns'], last['finished_ns']
        if not (cpu['unavailable'] == {} and
                all(type(t) is int for t in (start, disarm, first['started_ns'],
                                              first['finished_ns'], cut, end)) and
                0 < first['started_ns'] <= first['finished_ns'] <= cut and
                0 < start < cut < disarm <= MAX_NS and cut <= end <= disarm and end - cut < 250_000_000):
            return None
        for k in ('usage_usec', 'nr_periods', 'nr_throttled', 'throttled_usec'):
            a, b, delta = first['cpu_stat'][k], last['cpu_stat'][k], cpu['delta'][k]
            if not (all(type(v) is int and v >= 0 for v in (a, b, delta)) and b - a == delta):
                return None
        return cut, end
    except Exception:
        # Optional evidence must never interrupt controller or watchdog cleanup.
        return None


def _stream_order(threads):
    return [(cpu, role, kind) for cpu in CPUS for role in ROLES
            for kind, *_ in _streams(threads[role]['tid'], threads[PEER[role]]['tid'])]


def _samples(memory, capacity, counters, window_ns, stream, failure=None):
    # Group disable has completed before reading the fixed x86-64 perf ABI.
    _check(len(counters) == COUNTERS.size, 'short-counter')
    count, enabled, running, lost = COUNTERS.unpack(counters)
    _check(not lost, 'lost-events')
    if enabled != running or not enabled >= window_ns > 0:
        gap = CoverageGap(stream, enabled, running, window_ns)
        if failure is None:
            raise gap
        failure.setdefault('first_gap', gap.detail)
        if enabled != running or enabled < failure['required_ns']:
            raise gap
    if failure is not None:
        # One duration per stream in arm order, only after proving equality.
        failure['enabled_running_ns'].append(enabled)
    head, tail, offset, size = struct.unpack_from('<4Q', memory, 1024)
    _check((tail, offset, size, len(memory)) == (0, PAGE, capacity, PAGE + capacity)
           and head == count * SAMPLE.size and head <= size, 'ring-incomplete')
    previous = 0
    for kind, _, length, stamp in SAMPLE.iter_unpack(memory[PAGE:PAGE+head]):
        # Reject LOST, THROTTLE, non-sample records and malformed ordering.
        _check(kind == 9 and length == SAMPLE.size and previous < stamp, 'bad-sample')
        previous = stamp
        yield stamp


def _timeline(events, start, stop, alive, *, cutoff=None):
    """Discard pre-arm and post-exit samples, never join a reused TID."""
    events.sort()
    exits = [row[0] for row in events if row[1] == 'exit']
    # The common cutoff precedes pidfd polling and the four disarms. An exit
    # after that cutoff may legitimately follow an earlier live pidfd read.
    _check(not exits or exits[0] > stop or not alive, 'conflicting-exit')
    _check(alive or exits, 'missing-exit')
    end = min(exits[0], stop) if exits else stop
    _check(start < end, 'empty-lifetime')
    rows = [row for row in events if start < row[0] < end]
    _check(rows and all(x[0] < y[0] for x, y in zip(rows, rows[1:])), 'ambiguous-order')
    if cutoff is not None:
        # Check exits against the physical stop even when returning a prefix.
        # Clip before the history cap so cleanup events cannot evict the wait.
        end = min(end, cutoff)
        rows = [row for row in rows if row[0] < end]
        _check(rows, 'missing-events')
    omitted = max(0, len(rows) - HISTORY)
    return dict(from_ns=rows[omitted-1][0] if omitted else start, until_ns=end,
                dropped_prefix=omitted, exit_ns=exits[0] if exits else None, events=rows[omitted:])


def _pulse_check(sample, binding, terminal, end):
    worker = dict(pid=binding['worker_pid'], uid=60321, gid=60321,
                  boot_id=binding['boot_id'], invocation=binding['invocation'], run_id=binding['run_id'])
    _check(terminal['status'] in ('CLOSED', 'FAILED') and terminal['worker'] == worker
           and type(sample) is dict and set(sample) == {'worker', 'dropped_prefix', 'polls_ns'}
           and type(sample['worker']) is dict and sample['worker'] == worker
           and all(type(sample['worker'][k]) is int for k in ('pid', 'uid', 'gid')), 'pulse-binding')
    rows = sample['polls_ns']
    _check(type(rows) is list and 0 < len(rows) <= POLL_HISTORY
           and type(sample['dropped_prefix']) is bool
           and (not sample['dropped_prefix'] or len(rows) == POLL_HISTORY), 'pulse-window')
    previous = 0
    for row in rows:
        _check(type(row) is list and len(row) == 3 and all(type(v) is int for v in row),
               'pulse-sample')
        entered, requested, returned = row
        _check(0 < entered <= returned <= end and entered >= previous
               and 0 < requested <= POLL_LIMIT_NS, 'pulse-time')
        previous = returned


class ObserverTiming:
    """One observer invocation. Keep elapsed time separate from trace quality.

    A missing timestamp invalidates the measurement, never ownership of a
    resource. Phases are [start, end] on the guest monotonic clock in ns.
    Release totals include failed calls. A clock gap leaves measured < attempts.
    Poll rows are [entry, requested timeout, return] on that same clock.
    """

    def __init__(self):
        self.last = 0
        self.valid = True
        self.phases = {}
        self.costs = {k: dict(attempts=0, measured=0, total_ns=0, max_ns=0)
                      for k in ('unmap', 'event_close', 'thread_close')}
        self.capture_bytes = None

    def now(self):
        try:
            stamp = time.monotonic_ns()
            if type(stamp) is int and 0 < stamp <= MAX_NS and stamp >= self.last:
                self.last = stamp
                return stamp
        except Exception:
            pass
        self.valid = False
        return None

    def end(self, name, start):
        stop = self.now()
        self.phases[name] = [start, stop]
        return stop

    def attempted(self, category, start):
        stop = self.now()
        cost = self.costs[category]
        cost['attempts'] += 1
        if start is not None and stop is not None:
            duration = stop - start
            cost['measured'] += 1
            cost['total_ns'] += duration
            cost['max_ns'] = max(cost['max_ns'], duration)

    def _pulse(self, relay, binding, report):
        try:
            sample = relay.poll_history()
            _pulse_check(sample, binding, report['pulse_relay']['terminal'], self.phases['pulse_close'][1])
            return dict(status='OBSERVED', **sample)
        except Exception:
            return dict(status='UNKNOWN', reason='no-verified-polls')

    def _bounded(self, report, relay, deadline_ns):
        trace = report.get('scheduler_diagnostics')
        if trace is None:
            return None
        # Reserve the widest timestamp and flag. Keep the existing capture
        # even if optional measurements cannot fit alongside it.
        binding = trace['binding']
        timing = dict(version=1, clock='CLOCK_MONOTONIC', binding=dict(binding),
                      phases_ns=self.phases, release=self.costs, pulse=self._pulse(relay, binding, report),
                      status='OBSERVED', deadline_ns=deadline_ns, checked_ns=MAX_NS, expired=False)
        used = self.capture_bytes if trace['status'] == 'CAPTURED' or 'failure_window' in trace else None
        if used is None:
            used = len(json.dumps(dict(scheduler_diagnostics=trace), indent=2))

        def fits():
            # Joining two one-key objects replaces four boundary bytes with two.
            return used + len(json.dumps(dict(observer_timing=timing), indent=2)) - 2 <= MAX_JSON

        if 'failure_window' in trace and not fits():
            # The new diagnostic must never displace the original polls.
            del trace['failure_window']
            trace['failure_window_error'] = 'record-size'
            used = len(json.dumps(dict(scheduler_diagnostics=trace), indent=2))
        if not fits():
            timing['pulse'] = dict(status='UNKNOWN', reason='record-size')
            if not fits():
                return None
        return timing

    def attach(self, report, relay, deadline_ns):
        """Last check before disposition. Publication needs the external exit receipt."""
        try:
            timing = self._bounded(report, relay, deadline_ns)
        except Exception:
            # Even failed optional encoding must allow the primary report.
            timing = None
        checked = self.now()
        expired = None if checked is None else checked >= deadline_ns
        if expired is not False:
            report['cleanup'].append('Observer overall deadline ' +
                                     ('reached by end of cleanup' if expired else 'unverified after cleanup'))
        if timing is not None:
            timing.update(checked_ns=checked, expired=expired, status='OBSERVED' if self.valid else 'UNKNOWN')
            report['observer_timing'] = timing


class Scheduler:
    """Single-use observer. Only release failures enter ordinary cleanup."""

    def __init__(self, freeze, boot, invocation, pid, gatefd, *, port=None, timing=None):
        self.identity = dict(run_id=freeze['run'], boot_id=boot, invocation=invocation,
                             manifest_sha256=freeze['manifest_sha256'],
                             worker_pid=pid, observer_pid=freeze['observer_pid'])
        self.gatefd = gatefd  # borrowed from managed_run
        self.io = Linux() if port is None else port
        self.timing = ObserverTiming() if timing is None else timing
        self.threads = {}
        self.fds = {}
        self.rings = []
        self.enabled = []
        self.resources = []
        self.errors = []
        self.issue = 'not-armed'
        self.attempted = self.stopped = False
        self.start_ns = self.stop_ns = None
        self.failure_bounds = None
        self.alive = {}

    def _own(self, category, label, close, *args):
        self.resources.append((category, label, close, args))

    def _release(self):
        if not self.resources:
            return
        began = self.timing.now()
        while self.resources:
            category, label, close, args = self.resources.pop()
            start = self.timing.now()
            try:
                close(*args)
            except Exception as error:
                self.errors.append(label + ': ' + _reason(error))
            finally:
                self.timing.attempted(category, start)
        self.timing.end('release', began)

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
                self._own('thread_close', role + ' pidfd', self.io.close, fd)
                self.fds[role] = fd
            groups = []
            for cpu in CPUS:
                leader = -1
                for role in ROLES:
                    for kind, name, expression, size in _streams(
                            self.threads[role]['tid'], self.threads[PEER[role]]['tid']):
                        _before(cutoff)
                        label = f'cpu{cpu}/{role}/{kind}'
                        fd = self.io.open_event(ids[name], cpu, leader)
                        self._own('event_close', label + ' fd', self.io.close, fd)
                        memory = self.io.ring(fd, expression, size)
                        self._own('unmap', label + ' map', memory.close)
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

    def stop(self, *, failed_exchange_cpu=None):
        if self.stopped:
            return
        self.stopped = True
        began = self.timing.now()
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
        disarmed = self.timing.end('disarm', began)
        if self.issue:
            # Do not leave a possibly enabled filter attached during teardown.
            self._release()
        elif (failed_exchange_cpu is not None and self.timing.valid
              and type(self.stop_ns) is int and began <= self.stop_ns <= disarmed):
            # Freeze the two scalar timestamps before reading any counters.
            # The original stop and all four physical disarms stay unchanged.
            self.failure_bounds = _failure_bounds(failed_exchange_cpu, self.start_ns, began)

    def _read(self, deadline, failure):
        _before(deadline)
        self.io.check_cpus()
        if failure is not None:
            _check([ring[:3] for ring in self.rings] == _stream_order(self.threads)
                   and len({ring[3] for ring in self.rings}) == len(self.rings), 'stream-inventory')
        events = {role: [] for role in ROLES}
        n = 0
        for cpu, role, kind, fd, memory, size in self.rings:
            _before(deadline)
            departure = DIRECT.get(kind)
            peer = PEER[role]
            for stamp in _samples(memory, size, self.io.counts(fd), self.stop_ns - self.start_ns,
                                  (cpu, role, kind), failure):
                # Bound projected history even when one sample supplies two rows.
                n += 2 if departure else 1
                _check(n <= MAX_SAMPLES, 'record-cap')
                if departure:
                    events[role].append((stamp, departure, cpu, self.threads[peer]['tid']))
                    events[peer].append((stamp, 'run', cpu, self.threads[role]['tid']))
                else:
                    events[role].append((stamp, kind, cpu))
        cut = failure['stop_ns'] if failure is not None and 'first_gap' in failure else None
        result = {role: _timeline(events[role], self.start_ns, self.stop_ns, self.alive[role],
                                  cutoff=cut)
                  for role in ROLES}
        _before(deadline)
        return result

    def finish(self, deadline, cleanup):
        self.stop()
        row = dict(version=2, clock='CLOCK_MONOTONIC', binding=self.identity, threads=self.threads,
                   start_ns=self.start_ns, stop_ns=self.stop_ns, status='UNAVAILABLE')
        failure = candidate = None
        try:
            if not self.issue:
                cutoff = min(deadline, time.monotonic() + .15)
                began = self.timing.now()
                try:
                    if self.failure_bounds is not None:
                        cut, end = self.failure_bounds
                        failure = dict(version=1, binding=dict(self.identity), stop_ns=cut,
                                       sample_finished_ns=end, required_ns=cut-self.start_ns,
                                       enabled_running_ns=[])
                    rows = self._read(cutoff, failure)
                finally:
                    began = self.timing.end('sample_read', began)
                try:
                    if failure is not None and 'first_gap' in failure:
                        row.update(reason='incomplete-scheduling', rejected_coverage=failure.pop('first_gap'))
                        candidate = dict(row, failure_window=dict(failure, history=rows))
                    else:
                        candidate = dict(row, status='CAPTURED', history=rows)
                    self.timing.capture_bytes = len(json.dumps(dict(scheduler_diagnostics=candidate), indent=2))
                    _check(self.timing.capture_bytes <= MAX_JSON, 'record-size')
                    if 'failure_window' in candidate:
                        _before(cutoff)
                finally:
                    self.timing.end('size_check', began)
        except CoverageGap as error:
            self.issue = _reason(error)
            row['rejected_coverage'] = error.detail
        except Exception as error:
            self.issue = _reason(error)
        finally:
            self._release()
            cleanup.extend('scheduler ' + error for error in self.errors)
        if candidate is not None and not self.issue and not self.errors:
            return candidate
        # A later short stream, bad ring or close failure cannot erase the
        # original rejection or publish a partially checked history.
        row['reason'] = self.issue or 'close-failed'
        if failure is not None and ('first_gap' in failure or 'rejected_coverage' in row):
            if 'first_gap' in failure:
                if 'rejected_coverage' in row:
                    row['failure_window_rejection'] = dict(row['rejected_coverage'],
                                                           required_ns=failure['required_ns'])
                row['rejected_coverage'] = failure['first_gap']
            row['failure_window_error'] = row['reason']
            row['reason'] = 'incomplete-scheduling'
        return row


def _switch_history(record, *, wait_start=None):
    """Attribute only direct switches with two retained projections.

    In v2 only a direct switch carries a fourth field, the pinned peer TID.
    The two fixed-size tails can begin at different times. Keep every local
    event for state and CPU validation. A scoped wait can exclude a tag from
    pairing only in the other tail's discarded prefix. Never infer its peer.
    Without a wait boundary the entire record must pair.
    """
    history = {}
    ordinary = {}
    direct = {}
    for role in ROLES:
        source = record['history'][role]
        rows = source['events']
        _check(type(rows) is list and 0 < len(rows) <= HISTORY, 'missing-events')
        events = []
        for row in rows:
            _check(type(row) in (list, tuple) and len(row) in (3, 4), 'invalid-event')
            stamp, kind, cpu = row[:3]
            _check(type(stamp) is int and type(cpu) is int and cpu in CPUS
                   and type(kind) is str, 'inconsistent-events')
            events.append((stamp, kind, cpu))
            key = (stamp, cpu)
            if len(row) == 4:
                _check(record['version'] == 2 and kind in ('ready', 'block', 'run')
                       and type(row[3]) is int and row[3] == record['threads'][PEER[role]]['tid'],
                       'invalid-handoff')
                pair = direct.setdefault(key, {})
                _check(key not in ordinary and role not in pair, 'ambiguous-switch')
                pair[role] = kind
            elif kind in ('ready', 'block', 'run'):
                arrival = kind == 'run'
                # Two arrivals or two departures contradict CPU exclusivity.
                # Opposite edges without a shared sample remain ambiguous.
                _check(ordinary.get(key) != arrival, 'concurrent-on-one-cpu')
                _check(key not in direct and key not in ordinary, 'ambiguous-switch')
                ordinary[key] = arrival
        history[role] = dict(source, events=events, unpaired_prefix=[])

    handoffs = []
    for (stamp, cpu), pair in direct.items():
        if len(pair) == 1 and wait_start is not None:
            role, = pair
            peer = history[PEER[role]]
            # from_ns is the last omitted timestamp. An exit or a missing
            # peer anywhere in shared coverage cannot explain this gap.
            _check(type(peer['dropped_prefix']) is int and peer['dropped_prefix'] > 0
                   and len(peer['events']) == HISTORY and type(peer['from_ns']) is int
                   and stamp <= peer['from_ns'] < wait_start, 'unpaired-handoff')
            history[role]['unpaired_prefix'].append(stamp)
            continue
        _check(len(pair) == 2 and (pair['owner'] == 'run') != (pair['qt'] == 'run'),
               'unpaired-handoff')
        outgoing = 'qt' if pair['owner'] == 'run' else 'owner'
        handoffs.append(dict(at_ns=stamp, cpu=cpu, outgoing=outgoing, incoming=PEER[outgoing],
                             departure=pair[outgoing]))
    for role, h in history.items():
        missing = h['unpaired_prefix']
        if missing:
            peer = history[PEER[role]]
            cut = peer['from_ns']
            # If no tag coincides with the last omission, that omission
            # needs a slot of its own. _interval verifies the exact tail
            # shape, ordering, lifetimes and complete local state sequence.
            _check(len(missing) + int(cut not in missing) <= peer['dropped_prefix'],
                   'unpaired-handoff')
            # Both roles need a switch in shared coverage before the wait.
            # Neither a one-sided tag nor a wake alone establishes that state.
            for tail in (h, peer):
                _check(any(cut < t < wait_start and kind != 'wake'
                           for t, kind, _ in tail['events']), 'no-shared-anchor')
    return history, handoffs


def _interval(history, lo, hi, start, stop, markers, blocked=None):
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
            if blocked is not None and state == 'blocked':
                blocked.append((max(lo, previous), min(hi, stamp)))
        if lo < stamp < hi:
            changes.append([stamp, kind, cpu])
        state = states[kind]
        current_cpu = cpu if state == 'scheduled' else None
        previous = stamp
    if previous < hi:
        durations[state] += hi - max(previous, lo)
        if blocked is not None and state == 'blocked':
            blocked.append((max(lo, previous), hi))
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
    return _wait_observation(record, binding, lifecycle, {})


def _wait_observation(record, binding, lifecycle, blocked, *, failure=None):
    try:
        if failure is None:
            _check(record['status'] == 'CAPTURED' and 'rejected_coverage' not in record
                   and 'failure_window' not in record, 'unavailable')
        else:
            # Only the dedicated reader may supply a validated failure window.
            record = dict(record, stop_ns=failure['stop_ns'], history=failure['history'])
        _check(record['clock'] == 'CLOCK_MONOTONIC'
               and type(record['version']) is int and record['version'] in (1, 2), 'unavailable')
        fields = ('worker_pid', 'observer_pid', 'boot_id', 'invocation',
                  'run_id', 'plan_sha256', 'manifest_sha256')
        _check(record['binding'] == {k: binding[k] for k in fields}
               and all(lifecycle[k] == binding[k] for k in ('run_id', 'plan_sha256')), 'foreign-record')
        threads = record['threads']
        _check(set(threads) == set(record['history']) == set(ROLES)
               and threads['qt']['tid'] == binding['worker_pid']
               and threads['qt']['private_tid'] == 1 and threads['owner']['private_tid'] > 1
               and threads['owner']['tid'] != threads['qt']['tid']
               and all(1 < r['tid'] < 2**31 for r in threads.values())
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
        if failure is not None:
            _check(check < record['stop_ns'], 'check-outside-window')
            markers['owner'] = (lo, hi, check)
        tick = miss.get('qt_tick')
        if tick is not None:
            at = tick['at_ns']
            _check(type(at) is int and 0 < at <= check, 'invalid-qt-time')
            if lo <= at <= hi:
                markers['qt'] = (at,)
        history, handoffs = _switch_history(record, wait_start=lo)
        result, spans = {}, {}
        for role in ROLES:
            result[role], spans[role] = _interval(history[role], lo, hi, record['start_ns'],
                                                 record['stop_ns'], markers[role], blocked.get(role))
        _check(sum(h['dropped_prefix'] + len(h['events']) for h in history.values())
               <= MAX_SAMPLES, 'record-cap')
        _verify_cpus(spans['owner'], spans['qt'])
        if handoffs:
            result['handoffs'] = handoffs
        for role, h in history.items():
            if h['unpaired_prefix']:
                result['pairing'] = dict(after_ns=history[PEER[role]]['from_ns'],
                                         role=role, excluded_prefix=len(h['unpaired_prefix']))
        return dict(status='OBSERVED', wait_ns=[lo, hi], **result)
    except (Gap, KeyError, ValueError, TypeError, IndexError, AttributeError) as error:
        return dict(status='UNKNOWN', reason=_reason(error))


def _verify_failure_window(report, binding):
    trace, timing = report['scheduler_diagnostics'], report['observer_timing']
    window = trace['failure_window']
    _check(trace['status'] == 'UNAVAILABLE' and trace['reason'] == 'incomplete-scheduling'
           and 'history' not in trace and 'failure_window_error' not in trace
           and 'failure_window_rejection' not in trace
           and type(trace['version']) is int and trace['version'] == 2
           and type(window['version']) is int and window['version'] == 1
           and type(report['primary']) is str and report['primary']
           and report['execution_disposition'] in ('FAIL', 'INCOMPLETE'), 'wrong-failure')
    _check(type(window) is dict and set(window) == {
               'version', 'binding', 'stop_ns', 'sample_finished_ns', 'required_ns',
               'enabled_running_ns', 'history'}, 'failure-schema')
    _check(len(json.dumps(dict(scheduler_diagnostics=trace, observer_timing=timing),
                          indent=2, allow_nan=False)) <= MAX_JSON, 'record-size')
    freeze, manager = report['freeze'], report['manager']
    _check(window['binding'] == timing['binding'] == trace['binding']
           and freeze['run'] == binding['run_id'] and freeze['observer_pid'] == binding['observer_pid']
           and freeze['manifest_sha256'] == binding['manifest_sha256']
           and manager['workload'] == binding['invocation'] and manager['gate_pid'] == binding['worker_pid'],
           'failure-binding')
    start, stop = trace['start_ns'], trace['stop_ns']
    begin, end = timing['phases_ns']['disarm']
    read_start, read_end = timing['phases_ns']['sample_read']
    size_start, size_end = timing['phases_ns']['size_check']
    _check(timing['status'] == 'OBSERVED' and timing['expired'] is False
           and type(timing['version']) is int and timing['version'] == 1
           and timing['clock'] == 'CLOCK_MONOTONIC'
           and all(type(t) is int for t in (start, stop, begin, end, read_start, read_end,
                                             size_start, size_end, timing['checked_ns'],
                                             timing['deadline_ns']))
           and 0 < start < begin <= stop <= end <= read_start <= read_end == size_start <= size_end
           and size_end - read_start < 150_000_000
           and size_end <= timing['checked_ns'] < timing['deadline_ns'] <= MAX_NS,
           'failure-order')
    cut = window['stop_ns']
    _check(all(type(window[k]) is int for k in ('stop_ns', 'sample_finished_ns', 'required_ns'))
           and _failure_bounds(report['cpu_diagnostics'], start, begin) == (cut, window['sample_finished_ns'])
           and window['required_ns'] == cut - start, 'failure-sample')
    streams = _stream_order(trace['threads'])
    times = window['enabled_running_ns']
    _check(type(times) is list and len(times) == len(streams)
           and all(type(n) is int and cut-start <= n < 2**64 for n in times), 'failure-coverage')
    first = next((CoverageGap(key, n, n, stop-start).detail
                  for key, n in zip(streams, times) if n < stop-start), None)
    _check(first is not None and first == trace['rejected_coverage']
           and all(type(trace['rejected_coverage'][k]) is type(v) for k, v in first.items()),
           'failure-rejection')
    return window


def failure_observation(report, binding, lifecycle):
    """Read a diagnostic prefix only. The original full trace stays unavailable."""
    try:
        window = _verify_failure_window(report, binding)
        trace = report['scheduler_diagnostics']
        blocked = {role: [] for role in ROLES}
        wait = _wait_observation(trace, binding, lifecycle, blocked, failure=window)
        if wait['status'] != 'OBSERVED':
            return wait
        return dict(status='OBSERVED', scope='failure-window', start_ns=trace['start_ns'],
                    stop_ns=window['stop_ns'], wait=wait, pulse=_pulse_windows(report, binding, blocked))
    except (Gap, KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError) as error:
        return dict(status='UNKNOWN', reason=_reason(error))


def pulse_observation(report, binding, lifecycle):
    """Correlate only actual return timestamps strictly inside a joint block.

    A return witnesses guest progress at that instant. No return, clipped
    coverage or an overlong select never establishes a VM pause.
    """
    try:
        blocked = {role: [] for role in ROLES}
        trace = report['scheduler_diagnostics']
        wait = _wait_observation(trace, binding, lifecycle, blocked)
        _check(wait['status'] == 'OBSERVED', 'unknown-wait')
        return _pulse_windows(report, binding, blocked)
    except (Gap, KeyError, ValueError, TypeError, IndexError) as error:
        return dict(status='UNKNOWN', reason=_reason(error))


def _pulse_windows(report, binding, blocked):
    try:
        trace = report['scheduler_diagnostics']
        timing = report['observer_timing']
        _check(timing['status'] == 'OBSERVED' and timing['clock'] == 'CLOCK_MONOTONIC'
               and type(timing['version']) is int and timing['version'] == 1
               and timing['binding'] == trace['binding'], 'timing-binding')
        close = timing['phases_ns']['pulse_close']
        _check(type(close) is list and len(close) == 2 and all(type(t) is int for t in close)
               and type(timing['checked_ns']) is int
               and trace['stop_ns'] <= close[0] <= close[1] <= timing['checked_ns'] <= MAX_NS,
               'timing-order')
        _check(type(timing['pulse']) is dict and timing['pulse']['status'] == 'OBSERVED', 'unknown-pulse')
        pulse = dict(timing['pulse'])
        del pulse['status']
        _pulse_check(pulse, binding, report['pulse_relay']['terminal'], close[1])
        rows = pulse['polls_ns']
        windows = []
        for a, b in blocked['owner']:
            for c, d in blocked['qt']:
                lo, hi = max(a, c), min(b, d)
                if lo >= hi:
                    continue
                # A clipped window remains unknown even when we have a
                # specific witness inside its surviving part.
                covered = rows[0][0] <= lo and rows[-1][2] >= hi
                returns = [dict(return_ns=end, within_request=end-start <= request)
                           for start, request, end in rows if lo < end < hi]
                windows.append(dict(joint_block_ns=[lo, hi], returns=returns,
                                    status='OBSERVED' if covered and returns else 'UNKNOWN'))
        return dict(status='OBSERVED' if windows and all(w['status'] == 'OBSERVED' for w in windows) else 'UNKNOWN',
                    windows=windows)
    except (Gap, KeyError, ValueError, TypeError, IndexError) as error:
        return dict(status='UNKNOWN', reason=_reason(error))
