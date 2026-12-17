"""Offline checks for a Library assembly. Uses no real tasks, perf events or core.

Run with /usr/bin/python3.14 -ISB check_scheduler.py <assembly>/check.
"""
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

if not sys.flags.isolated or not __debug__:
    raise SystemExit('Use isolated Python with assertions')

if __name__ == '__main__':
    root = Path(sys.argv[1]).resolve() / 'snapshot'
    sys.path[:0] = [str(root/'qualification/d1/managed-deployment'), str(root)]
import library_scheduler as sched
from services.libretro_runtime import library_supervisor as supervisor

denied = []


def deny(event, args):
    if (event.startswith(('ctypes.', 'socket.', 'os.fork', 'os.kill', 'os.system', 'os.exec',
                          'os.spawn', 'os.posix_spawn', 'subprocess.', 'fcntl.ioctl', 'mmap.__new__'))
            or (event == 'open' and str(args[0]).startswith(('/proc/', '/sys/')))):
        denied.append(event)
        raise AssertionError('Unexpected interface ' + event)


if __name__ == '__main__':
    sys.addaudithook(deny)
RUN = 'a' * 32
BOOT = '43215678-4321-4321-abcd-aabbccddeeff'
PID, OWNER = 103, 107
FREEZE = dict(run=RUN, manifest_sha256='b'*64, observer_pid=102)
BIND = dict(run_id=RUN, manifest_sha256='b'*64, observer_pid=102, plan_sha256='c'*64,
            worker_pid=PID, boot_id=BOOT, invocation='d'*32)
LIFE = dict(run_id=RUN, plan_sha256='c'*64, frames=71,
            deadline_missed=dict(wait_ns=[200, 600], checked_ns=610, phase='before-frame',
                                 frame=71, qt_tick={'at_ns':225, 'frame':71}, interval_ns={'elapsed': 420}))
OWNER_EVENTS = [(150, 'run', 0), (210, 'block', 0), (230, 'wake', 1), (590, 'run', 2)]
QT_EVENTS = [(160, 'run', 3), (235, 'block', 3), (570, 'wake', 0), (575, 'run', 3)]
THREADS = dict(owner=dict(tid=OWNER, private_tid=5, start_ticks=401),
               qt=dict(tid=PID, private_tid=1, start_ticks=400))
CHANNELS = ('exit', 'run', 'ready', 'block', 'wake', 'handoff-ready', 'handoff-block')
GROUP_SIZE = 2 * len(CHANNELS)


def _matches(expression, prev_pid, next_pid, prev_state):
    """Evaluate the generated switch filter against a synthetic kernel event."""
    fields = dict(prev_pid=prev_pid, next_pid=next_pid, prev_state=prev_state)

    def compare(term):
        name, op, value = term.split()
        assert op in ('==', '!=')
        return (fields[name] == int(value)) == (op == '==')

    return all(any(compare(term) for term in group.strip('()').split(' || '))
               for group in expression.split(' && '))


@dataclass
class Clock:
    ns: int = 100

    def monotonic_ns(self):
        return self.ns

    def monotonic(self):
        return self.ns / 1e9


class Memory(bytearray):
    def close(self):
        assert self.fd not in self.port.unmapped
        self.port.unmapped.add(self.fd)
        if self.port.fault == 'cleanup' and self.fd == 200:
            raise OSError(5, 'same')


class Fake:
    """Build the actual perf metadata, read-format and sample frames in memory."""
    def __init__(self, fault=None, owner=OWNER_EVENTS, qt=QT_EVENTS, *, switches=()):
        self.fault = fault
        self.events = dict(owner=owner, qt=qt)
        self.switches = switches
        self.opened = {}
        self.mapped, self.counters = {}, {}
        self.enabled, self.disabled, self.closed, self.unmapped = [], [], set(), set()
        self.lookups = 0
        self.running = True
        self.clock = Clock()

    def prepare(self, boot):
        assert boot == BOOT
        if self.fault == 'permission':
            raise PermissionError(13, 'unavailable')
        return {'sched_process_exit': 420, 'sched_switch': 421, 'sched_wakeup': 422}

    def check_cpus(self):
        if self.fault == 'hotplug':
            raise sched.Gap('cpu-set')

    def tasks(self, leader):
        assert leader == PID
        self.lookups += 1
        found = deepcopy(THREADS)
        if self.fault == 'replace' and self.lookups == 2:
            found['owner']['start_ticks'] += 1
        return found

    def pin(self, tid):
        return 1000 + tid

    def alive(self, fd):
        if fd == 73:
            return self.fault != 'gate-exit'
        assert fd in (1000 + PID, 1000 + OWNER)
        return self.running or fd == 1000 + PID

    def open_event(self, event, cpu, leader):
        fd = 200 + len(self.opened)
        group, slot = divmod(fd-200, GROUP_SIZE)
        assert cpu == group and leader == (fd-slot if slot else -1)
        if self.fault == 'fd' and fd == 226:
            raise OSError(24, 'descriptors')
        self.opened[fd] = event, cpu
        return fd

    def ring(self, fd, expression, capacity):
        assert not self.enabled
        if self.fault == 'map' and fd == 205:
            raise OSError(12, 'map')
        event_id, cpu = self.opened[fd]
        side, index = divmod((fd-200) % GROUP_SIZE, len(CHANNELS))
        role, peer = ('owner', 'qt') if side == 0 else ('qt', 'owner')
        tid = THREADS[role]['tid']
        kind, event, want, size = sched._streams(tid, THREADS[peer]['tid'])[index]
        assert kind == CHANNELS[index] and expression == want and capacity == size
        assert self.prepare(BOOT)[event] == event_id
        page = Memory(4096+capacity)
        self.mapped[fd] = page
        page.fd, page.port = fd, self
        stamps = [ns for ns, k, n in self.events[role] if (k, n) == (kind, cpu)]
        if event == 'sched_switch' and self.switches:
            stamps.extend(ns for ns, n, prev, nxt, state in self.switches
                          if n == cpu and _matches(expression, prev, nxt, state))
            stamps.sort()
        count = len(stamps)
        self.counters[fd] = struct.pack('<4Q', count, 850, 850, 0)
        struct.pack_into('<4Q', page, 1024, 16*count, 0, 4096, capacity)
        for i, ns in enumerate(stamps):
            struct.pack_into('<IHHQ', page, 4096+16*i, 9, 0, 16, ns)
        if self.fault == 'limit':
            self.clock.ns = 250_000_100
        return page

    def control(self, leader, op):
        assert (leader-200) % GROUP_SIZE == 0
        if op == sched.ENABLE:
            assert len(self.mapped) == 56
            self.enabled.append(leader)
            if self.fault == 'enable' and leader == 228:
                raise OSError(5, 'enable')
        else:
            assert op == sched.DISABLE
            self.disabled.append(leader)
            if self.fault == 'cleanup' and leader == 200:
                raise OSError(5, 'same')

    def counts(self, fd):
        assert len(self.disabled) == 4 and not self.closed
        return self.counters[fd]

    def close(self, fd):
        assert fd not in self.closed and (fd not in self.mapped or fd in self.unmapped)
        self.closed.add(fd)
        if self.fault in ('cleanup', 'close') and fd == 200:
            raise OSError(5, 'same')

    def verify(self):
        assert self.closed == set(self.opened) | ({1000+PID, 1000+OWNER} if self.opened else set())
        assert self.unmapped == set(self.mapped)
        assert self.disabled == self.enabled[::-1] and 73 not in self.closed


def capture(port, *, exited=False, deadline=1, before_stop=None):
    with patch.object(sched, 'time', port.clock):
        s = sched.Scheduler(FREEZE, BOOT, BIND['invocation'], PID, 73, port=port)
        s.start(BIND, 1)
        port.clock.ns = 900
        port.running = not exited
        if before_stop:
            before_stop(port)
        s.stop()
        if port.fault == 'cleanup':
            port.verify()  # even a failed disarm has already released all resources
        cleanup = []
        record = s.finish(deadline, cleanup)
        port.verify()
        return json.loads(json.dumps(record)), cleanup


def rejects(fn, message, kind=sched.Gap):
    try:
        fn()
    except kind as error:
        assert message in str(error), str(error)
    else:
        raise AssertionError('Accepted ' + message)


def checks():
    rows = {}
    def passed(name, **data):
        assert name not in rows
        rows[name] = dict(result='PASS', **data)

    record, errors = capture(Fake())
    assert record['status'] == 'CAPTURED' and not errors
    for scenario, events, totals in (
        ('late dispatch', OWNER_EVENTS, (20, 360, 20)),
        ('late wake', [(150, 'run', 0), (210, 'block', 0), (580, 'wake', 2), (590, 'run', 1)], (370, 10, 20)),
        ('preemption', [(150, 'run', 0), (210, 'ready', 0), (590, 'run', 1)], (0, 380, 20)),
        ('second block', [(150, 'run', 0), (210, 'block', 0), (232, 'wake', 3), (240, 'run', 2),
                          (251, 'block', 2), (580, 'wake', 3), (590, 'run', 1)], (351, 18, 31)),
        ('no switch in wait', [(150, 'run', 1), (610, 'block', 1)], (0, 0, 400)),
    ):
        row, errors = capture(Fake(owner=events))
        view = sched.wait_observation(row, BIND, LIFE)
        assert view['status'] == 'OBSERVED' and not errors, view
        assert view['owner']['durations_ns'] == dict(zip(('blocked', 'runnable', 'scheduled'), totals))
        assert view['qt']['durations_ns'] == dict(blocked=335, runnable=5, scheduled=60)
        passed(scenario, observed=view)

    for fault, why in [('permission','os-error-13'), ('gate-exit','gate-exited'),
                       ('replace','task-replaced'), ('limit','capture-timeout'),
                       ('map','os-error-12'), ('enable','os-error-5'), ('fd','os-error-24'),
                       ('hotplug','cpu-set'), ('cleanup','disable-failed'), ('close','close-failed')]:
        row, errors = capture(Fake(fault))
        assert row['status'] == 'UNAVAILABLE' and row['reason'] == why and 'history' not in row
        if fault == 'cleanup':
            assert len(errors) == len(set(errors)) == 3 and all('os-error-5' in e for e in errors)
        elif fault == 'close':
            assert errors == ['scheduler cpu0/owner/exit fd: os-error-5']
        else:
            assert errors == []
        passed('port '+fault, reason=why, errors=errors)

    row, errors = capture(Fake(), deadline=0)
    assert row['reason'] == 'capture-timeout' and not errors
    passed('no cleanup reserve used')
    row, _ = capture(Fake(), exited=True)
    assert row['reason'] == 'missing-exit'
    passed('lost exit')
    post = OWNER_EVENTS + [(630, 'exit', 1), (680, 'run', 3), (700, 'block', 3)]
    row, _ = capture(Fake(owner=post), exited=True)
    assert row['history']['owner']['until_ns'] == 630
    assert row['history']['owner']['events'][-1][0] == 590
    assert sched.wait_observation(row, BIND, LIFE)['status'] == 'OBSERVED'
    passed('TID reuse after exit excluded')
    row, _ = capture(Fake(owner=post))
    assert row['reason'] == 'conflicting-exit'
    passed('exit contradicts live fd')
    row, _ = capture(Fake(owner=OWNER_EVENTS + [(910, 'exit', 2)]))
    assert row['history']['owner']['until_ns'] == 900
    assert sched.wait_observation(row, BIND, LIFE)['status'] == 'OBSERVED'
    passed('exit between live read and disarm')
    row, _ = capture(Fake(owner=OWNER_EVENTS+[(590,'block',2)]))
    assert row['reason'] == 'ambiguous-order'
    passed('simultaneous events')

    for name, patcher, reason in (
        ('counter cut', lambda f: f.counters.update({201:b''}), 'short-counter'),
        ('lost', lambda f: f.counters.update({201:struct.pack('<4Q',1,850,850,1)}), 'lost-events'),
        ('multiplexed', lambda f: f.counters.update({201:struct.pack('<4Q',1,850,849,0)}), 'incomplete-scheduling'),
        ('short window', lambda f: f.counters.update({201:struct.pack('<4Q',1,799,799,0)}), 'incomplete-scheduling'),
        ('count', lambda f: f.counters.update({201:struct.pack('<4Q',3,850,850,0)}), 'ring-incomplete'),
        ('overrun', lambda f: struct.pack_into('<Q',f.mapped[201],1024,131088), 'ring-incomplete'),
        ('nonzero tail', lambda f: struct.pack_into('<Q',f.mapped[201],1032,16), 'ring-incomplete'),
        ('bad offset', lambda f: struct.pack_into('<Q',f.mapped[201],1040,0), 'ring-incomplete'),
        ('throttle', lambda f: struct.pack_into('<I',f.mapped[201],4096,5), 'bad-sample'),
        ('short sample', lambda f: struct.pack_into('<H',f.mapped[201],4102,8), 'bad-sample'),
    ):
        row, errors = capture(Fake(), before_stop=patcher)
        assert row['status'] == 'UNAVAILABLE' and row['reason'] == reason and not errors, row
        passed('ring '+name, reason=reason)

    for name, mutate in (
        ('foreign run', lambda d,b,l: b.update(run_id='1'*32)),
        ('wrong plan', lambda d,b,l: l.update(plan_sha256='0'*64)),
        ('wrong invocation', lambda d,b,l: b.update(invocation='1'*32)),
        ('wrong boot', lambda d,b,l: b.update(boot_id='0'*36)),
        ('stale interval', lambda d,b,l: l['deadline_missed'].update(wait_ns=[101,175])),
        ('overlapping wait', lambda d,b,l: l['deadline_missed'].update(wait_ns=[200,630])),
        ('other phase', lambda d,b,l: l['deadline_missed'].update(phase='save-poll')),
        ('truncated', lambda d,b,l: d['history']['qt'].update(from_ns=202)),
        ('role swapped', lambda d,b,l: d['threads']['owner'].update(tid=PID)),
        ('clock', lambda d,b,l: d.update(clock='realtime')),
        ('edge ambiguity', lambda d,b,l: d['history']['owner']['events'][1].__setitem__(0,200)),
        ('gap', lambda d,b,l: d['history']['owner']['events'].pop(2)),
        ('duplicate wake', lambda d,b,l: d['history']['owner']['events'].insert(3,[250,'wake',2])),
        ('missing context', lambda d,b,l: d['history']['owner']['events'].pop(0)),
        ('wrong CPU', lambda d,b,l: d['history']['owner']['events'][1].__setitem__(2,3)),
        ('unscheduled entry', lambda d,b,l: d['history']['owner']['events'][1].__setitem__(0,196)),
        ('unscheduled return', lambda d,b,l: d['history']['owner']['events'][-1].__setitem__(0,605)),
        ('unscheduled Qt sample', lambda d,b,l: l['deadline_missed']['qt_tick'].update(at_ns=250)),
        ('future Qt sample', lambda d,b,l: l['deadline_missed']['qt_tick'].update(at_ns=611)),
        ('simultaneous CPU', lambda d,b,l: d['history']['owner']['events'][-1].__setitem__(2,3)),
        ('no diagnosis', lambda d,b,l: d.clear()),
    ):
        params = deepcopy((record,BIND,LIFE))
        mutate(*params)
        result = sched.wait_observation(*params)
        assert result['status'] == 'UNKNOWN', (name,result)
        passed('readback '+name, reason=result['reason'])

    for name,tick in [('absent',None),('earlier',{'at_ns':119,'frame':70})]:
        life = deepcopy(LIFE)
        life['deadline_missed']['qt_tick'] = tick
        assert sched.wait_observation(record,BIND,life)['status'] == 'OBSERVED'
        passed(name+' Qt tick places no in-wait constraint')
    _coverage_checks(record, passed)
    _failure_window_checks(record, passed)
    _scheduled_wake_checks(record, passed)
    _handoff_checks(record, passed)
    history = sched._timeline([(i, 'run', 1) for i in range(1, 256)], 0, 256, True)
    assert len(history['events']) == 160 and history['dropped_prefix'] == history['from_ns'] == 95
    passed('history cap')
    with patch.object(sched, 'MAX_SAMPLES', 6):
        row, _ = capture(Fake())
        assert row['reason'] == 'record-cap'
    with patch.object(sched, 'MAX_JSON', 128):
        row, _ = capture(Fake())
        assert row['reason'] == 'record-size'
    passed('global and delivery caps')
    for name, wrong in [('boot_id','other'),('worker_pid',300),('invocation','foreign')]:
        p = Fake()
        s = sched.Scheduler(FREEZE, BOOT, BIND['invocation'], PID, 73, port=p)
        rejects(lambda: s.start(dict(BIND, **{name:wrong}), 1), 'admitted worker', ValueError)
        rejects(lambda: s.start(BIND, 1), 'duplicate-observer')
        assert not p.opened and s.finish(1,[])['reason'] == 'startup-binding'
        passed('refuse before access '+name)
    _port_checks(passed)
    _startup_checks(passed)
    _timing_checks(passed)
    _poll_checks(passed)
    assert not denied
    return rows


def _coverage_checks(record, passed):
    assert 'rejected_coverage' not in record
    # The existing fake uses a [100,900] ns window and 14 streams per CPU.
    for name, fd, enabled, running, close in (
        ('unequal counters', 201, 850, 849, False),
        ('short window', 211, 799, 799, False),
        ('short and unequal', 229, 750, 720, False),
        ('running exceeds enabled', 253, 800, 801, False),
        ('last stream, large values', 255, 2**64 - 1, 2**64 - 2, False),
        ('cleanup also fails', 200, 0, 0, True),
    ):
        port = Fake('close' if close else None)
        original = port.counts
        reads = []

        def counts(number):
            reads.append(number)
            return original(number)

        def inject(f):
            f.counters[fd] = sched.COUNTERS.pack(0, enabled, running, 0)
            if fd < 255:
                f.counters[255] = sched.COUNTERS.pack(0, 0, 0, 0)

        port.counts = counts
        row, errors = capture(port, before_stop=inject)
        assert row['binding'] == BIND and row['status'] == 'UNAVAILABLE'
        assert row['reason'] == 'incomplete-scheduling' and 'history' not in row
        cpu, offset = divmod(fd - 200, GROUP_SIZE)
        side, event = divmod(offset, len(CHANNELS))
        expected = dict(cpu=cpu, role=('owner', 'qt')[side], kind=CHANNELS[event],
                        enabled_ns=enabled, running_ns=running, required_ns=800)
        assert row['rejected_coverage'] == expected
        assert reads == list(range(200, fd + 1))
        assert errors == (['scheduler cpu0/owner/exit fd: os-error-5'] if close else [])
        assert sched.wait_observation(row, BIND, LIFE)['status'] == 'UNKNOWN'
        assert len(json.dumps(dict(scheduler_diagnostics=row), indent=2)) <= sched.MAX_JSON
        passed('rejected coverage ' + name, counter=expected, cleanup=errors)

    for name, raw, expected in (
        ('short counter', b'', 'short-counter'),
        ('lost events', sched.COUNTERS.pack(1, 0, 0, 1), 'lost-events'),
        ('bad ring', sched.COUNTERS.pack(3, 800, 800, 0), 'ring-incomplete'),
    ):
        row, errors = capture(Fake(), before_stop=lambda f: f.counters.update({201:raw}))
        assert not errors and row['status'] == 'UNAVAILABLE' and row['reason'] == expected
        assert 'rejected_coverage' not in row and 'history' not in row
        passed('no fabricated coverage ' + name)

    row, errors = capture(Fake(), before_stop=lambda f: f.counters.update({
        201:sched.COUNTERS.pack(1, 800, 800, 0)}))
    assert not errors and 'rejected_coverage' not in row and row == record
    passed('exact counter coverage retains original success')


def _failure_window_checks(record, passed):
    """The exclusive end is fixed before the first counter read. Never retry a read."""
    counters = dict(usage_usec=18, nr_periods=7, nr_throttled=0, throttled_usec=0)
    cpu = dict(last_live=dict(started_ns=110, finished_ns=120, cpu_stat=dict.fromkeys(counters, 0)),
               after_failure=dict(started_ns=700, finished_ns=710, cpu_stat=counters),
               delta=counters, unavailable={})
    worker = dict(pid=PID, uid=60321, gid=60321, boot_id=BOOT, invocation=BIND['invocation'], run_id=RUN)
    polls = dict(worker=worker, dropped_prefix=False, polls_ns=[[190,200,250],[250,400,610]])
    pressure = [(150,'run',0), (210,'block',0), (580,'wake',1), (590,'run',2)]
    short = sched.COUNTERS.pack(0, 600, 600, 0)
    first = dict(cpu=3, role='qt', kind='exit', enabled_ns=600, running_ns=600, required_ns=800)

    def simulate(*, sample=cpu, port=None, gap=True, change=None, exited=False):
        port = port or Fake(owner=pressure)
        report = dict(freeze=FREEZE, manager=dict(workload=BIND['invocation'], gate_pid=PID),
                      cpu_diagnostics=deepcopy(sample), primary='frame deadline',
                      execution_disposition='INCOMPLETE', cleanup=[],
                      pulse_relay=dict(terminal=dict(status='FAILED', worker=worker)))
        log = []
        with patch.object(sched, 'time', port.clock):
            probe = sched.Scheduler(FREEZE, BOOT, BIND['invocation'], PID, 73, port=port)
            probe.start(BIND, 1)
            port.clock.ns = 900
            port.running = not exited
            if gap:
                port.counters[249] = short  # stream 50 of 56
            if change:
                change(port, probe)
            original = port.counts

            def counts(fd):
                log.append(fd)
                return original(fd)

            port.counts = counts
            probe.stop(failed_exchange_cpu=report['cpu_diagnostics'])
            probe.stop(failed_exchange_cpu=cpu)  # cannot supply a late cutoff
            assert not log
            probe.timing.end('pulse_close', 900)
            row = report['scheduler_diagnostics'] = probe.finish(1, report['cleanup'])
            port.verify()
            assert len(log) == len(set(log)) and not probe.resources
            probe.timing.attach(report, SimpleNamespace(poll_history=lambda: polls), 10**9)
            assert report['primary'] == 'frame deadline' and report['execution_disposition'] == 'INCOMPLETE'
        if 'failure_window' in row:
            assert log == list(range(200,256))
            assert row['reason'] == 'incomplete-scheduling' and row['status'] == 'UNAVAILABLE'
            assert 'history' not in row and row['rejected_coverage'] == first
            assert sched.wait_observation(row, BIND, LIFE)['status'] == 'UNKNOWN'
            assert sched.pulse_observation(report, BIND, LIFE)['status'] == 'UNKNOWN'
        return json.loads(json.dumps(report)), log

    report, log = simulate()
    saved = deepcopy(report)
    view = sched.failure_observation(report, BIND, LIFE)
    assert report == saved and view['scope'] == 'failure-window'
    assert (view['start_ns'],view['stop_ns']) == (100,700)
    assert view['wait']['owner']['durations_ns'] == dict(scheduled=20, runnable=10, blocked=370)
    assert view['pulse']['windows'][0]['returns'] == [dict(return_ns=250, within_request=True)]
    passed('failure window exact coverage with separate pulse proof', observed=view, reads=len(log))
    full, _ = simulate(port=Fake(), gap=False)
    assert full['scheduler_diagnostics'] == record
    assert sched.failure_observation(full,BIND,LIFE)['status'] == 'UNKNOWN'
    passed('full coverage unchanged on failed exchange')
    _cutoff_checks(simulate, passed)
    late = pressure + [(ns, 'wake', 0) for ns in range(700, 890)]
    tail, _ = simulate(port=Fake(owner=late))
    assert sched.failure_observation(tail, BIND, LIFE) == view
    passed('clip post-cutoff rows before history cap')
    dead, _ = simulate(port=Fake(owner=pressure+[(750,'exit',2)]), exited=True)
    assert sched.failure_observation(dead, BIND, LIFE) == view
    passed('verified exit during physical tail')

    for name, sample in (
        ('absent', None), ('interrupted', dict(unavailable={'window':'interrupted'})),
        ('empty', dict(cpu,after_failure=None)), ('missing baseline',dict(cpu,last_live=None)),
        ('regression',dict(cpu,delta=dict(counters,usage_usec=-1))),
        ('overlap',dict(cpu,last_live=dict(cpu['last_live'],finished_ns=705))),
        ('cleanup only',dict(cpu,after_failure=dict(cpu['after_failure'],started_ns=901,finished_ns=905))),
        ('unfinished',dict(cpu,after_failure=dict(cpu['after_failure'],finished_ns=901))),
        ('wrong clock type',dict(cpu,after_failure=dict(cpu['after_failure'],started_ns=700.0))),
    ):
        failed, reads = simulate(sample=sample)
        trace = failed['scheduler_diagnostics']
        assert reads == list(range(200,250)) and trace['rejected_coverage'] == first
        assert 'failure_window' not in trace and 'history' not in trace
        passed('no eligible failure window '+name)

    def last(data):
        return lambda p,s: p.counters.update({255:data})

    for name, change, fault, owner, reason in (
        ('short by one', last(sched.COUNTERS.pack(0,599,599,0)), None, pressure, 'incomplete-scheduling'),
        ('unequal', last(sched.COUNTERS.pack(0,850,849,0)), None, pressure, 'incomplete-scheduling'),
        ('lost', last(sched.COUNTERS.pack(0,800,800,1)), None, pressure, 'lost-events'),
        ('short read', last(b''), None, pressure, 'short-counter'),
        ('ring', last(sched.COUNTERS.pack(1,850,850,0)), None, pressure, 'ring-incomplete'),
        ('late exit contradicts pidfd', None, None, pressure+[(750,'exit',2)], 'conflicting-exit'),
        ('post-cut conflict', None, None, pressure+[(720,'ready',2),(720,'block',2)], 'ambiguous-order'),
        ('close', None, 'close', pressure, 'close-failed'),
    ):
        bad, reads = simulate(change=change, port=Fake(fault,owner=owner))
        trace = bad['scheduler_diagnostics']
        assert reads == list(range(200,256)) and trace['rejected_coverage'] == first
        assert trace['reason'] == 'incomplete-scheduling' and trace['failure_window_error'] == reason
        assert 'failure_window' not in trace and 'history' not in trace
        assert bool(bad['cleanup']) == (fault == 'close')
        if name in ('short by one', 'unequal'):
            enabled, running = (599, 599) if name == 'short by one' else (850, 849)
            assert trace['failure_window_rejection'] == dict(
                cpu=3, role='qt', kind='handoff-block', enabled_ns=enabled,
                running_ns=running, required_ns=600)
        else:
            assert 'failure_window_rejection' not in trace
        passed('withhold failure window '+name, reason=reason)

    for name, change in (
        ('different worker',lambda r,w: r['manager'].update(gate_pid=OWNER)),
        ('different invocation',lambda r,w: r['manager'].update(workload='0'*32)),
        ('different boot',lambda r,w: w['binding'].update(boot_id='other')),
        ('different plan',lambda r,w: w['binding'].update(plan_sha256='a'*64)),
        ('different run',lambda r,w: r['freeze'].update(run='0'*32)),
        ('cleanup decision',lambda r,w: r.update(primary=None)),
        ('success',lambda r,w: r.update(execution_disposition='OBSERVED')),
        ('moved end',lambda r,w: w.update(stop_ns=701)),
        ('foreign sampler',lambda r,w: r['cpu_diagnostics']['after_failure'].update(started_ns=699)),
        ('moved disarm',lambda r,w: r['observer_timing']['phases_ns'].update(disarm=[699,900])),
        ('read before disarm',lambda r,w: r['observer_timing']['phases_ns'].update(sample_read=[899,900])),
        ('decode at budget',lambda r,w: r['observer_timing'].update(checked_ns=150000900,
            phases_ns=dict(r['observer_timing']['phases_ns'],size_check=[900,150000900]))),
        ('oversized report',lambda r,w: r['observer_timing'].update(padding='x'*sched.MAX_JSON)),
        ('ambiguous schema',lambda r,w: w.update(unrecognized=True)),
        ('contradictory rejection',lambda r,w: r['scheduler_diagnostics'].update(failure_window_rejection={})),
        ('expired',lambda r,w: r['observer_timing'].update(expired=True)),
        ('partial counter inventory',lambda r,w: w['enabled_running_ns'].pop()),
        ('short last stream',lambda r,w: w['enabled_running_ns'].__setitem__(-1,599)),
        ('first rejection replaced',lambda r,w: r['scheduler_diagnostics']['rejected_coverage'].update(cpu=2)),
        ('hidden history',lambda r,w: r['scheduler_diagnostics'].update(history=w['history'])),
        ('foreign handoff',lambda r,w: w['history']['owner']['events'][0].append(OWNER)),
        ('Qt gap',lambda r,w: w['history']['qt']['events'].pop(0)),
    ):
        candidate = deepcopy(report)
        change(candidate,candidate['scheduler_diagnostics']['failure_window'])
        bad = sched.failure_observation(candidate, BIND, LIFE)
        assert bad['status'] == 'UNKNOWN', (name,bad)
        passed('failure readback rejects '+name, reason=bad['reason'])
    for check in (700, 701):
        life = deepcopy(LIFE)
        life['deadline_missed'].update(checked_ns=check, interval_ns=dict(elapsed=check-190))
        bad = sched.failure_observation(report,BIND,life)
        assert bad == dict(status='UNKNOWN',reason='check-outside-window')
        passed('exclude failure check at '+str(check))


def _cutoff_checks(simulate, passed):
    """Force unequal tails through the real filters, capture and both readers."""
    life = dict(LIFE, deadline_missed=dict(LIFE['deadline_missed'], wait_ns=[450, 600],
                                          qt_tick=dict(at_ns=470, frame=71)))

    def fixture(role, count, incoming=False):
        # Extra notifications on just one scheduled thread evict first one,
        # then both early switches. The two switches in the wait must survive.
        a, b = THREADS[role]['tid'], THREADS[sched.PEER[role]]['tid']
        first, second = (b, a) if incoming else (a, b)
        switches = [(120, 0, 0, first, 0), (140, 0, first, second, 0),
                    (160, 0, second, 0, 0), (175, 1, 0, a, 0), (180, 1, a, b, 1),
                    (195, 1, b, 0, 0), (220, 1, 0, b, 0), (240, 2, 0, a, 0),
                    (490, 1, b, 0, 0), (510, 2, a, b, 0), (550, 2, b, a, 256),
                    (570, 3, 0, b, 0)]
        tails = {role: [(223, 'wake', 0)],
                 sched.PEER[role]: [(250+i, 'wake', 3) for i in range(count)]}
        return Fake(**tails, switches=switches)

    for role in sched.ROLES:
        peer = sched.PEER[role]
        for count, cut, omitted, incoming in (
                (151, 100, 0, False), (152, 140, 1, False),
                (153, 160, 1, False), (154, 180, 2, False), (155, 195, 2, True)):
            row, errors = capture(fixture(role, count, incoming))
            assert not errors and row['status'] == 'CAPTURED'
            tail = row['history'][peer]
            assert len(tail['events']) == 160 and tail['from_ns'] == cut
            assert tail['dropped_prefix'] == count - 151
            before = deepcopy(row)
            view = sched.wait_observation(row, BIND, life)
            assert row == before and view['status'] == 'OBSERVED', view
            if omitted:
                rejects(lambda: sched._switch_history(row), 'unpaired-handoff')
                assert view['pairing'] == dict(after_ns=cut, role=role, excluded_prefix=omitted)
            else:
                assert 'pairing' not in view
            assert [h['at_ns'] for h in view['handoffs']] == [140, 180, 510, 550][omitted:]
            assert [(h['outgoing'], h['incoming'], h['cpu'], h['departure'])
                    for h in view['handoffs'][-2:]] == [(role, peer, 2, 'ready'), (peer, role, 2, 'ready')]
            for who in sched.ROLES:
                assert view[who]['durations_ns'] == dict(scheduled=110, runnable=40, blocked=0)
            report, reads = simulate(port=fixture(role, count, incoming))
            saved = deepcopy(report)
            scoped = sched.failure_observation(report, BIND, life)
            assert scoped['status'] == 'OBSERVED' and scoped['wait'] == view and report == saved
            assert len(reads) == 56 and report['scheduler_diagnostics']['status'] == 'UNAVAILABLE'
            passed(f'{role} shared cutoff {cut}', excluded=omitted, handoffs=view['handoffs'])

    row, _ = capture(fixture('owner', 154))
    # For Qt the last omitted event is precisely the peer of the 180 tag.
    for name, mutate in (
            ('peer one ns inside', lambda a,b: a['events'][3].__setitem__(0,181)),
            ('foreign prefix tag', lambda a,b: a['events'][1].__setitem__(3,318)),
            ('wrong prefix CPU', lambda a,b: a['events'][1].__setitem__(2,3)),
            ('underfilled peer', lambda a,b: b['events'].pop(10)),
            ('zero drops', lambda a,b: b.update(dropped_prefix=0)),
            ('impossible drop count', lambda a,b: b.update(dropped_prefix=1)),
            ('missing last slot', lambda a,b: b.update(dropped_prefix=2, from_ns=181)),
            ('invalid cutoff', lambda a,b: b.update(from_ns=195)),
            ('missing shared arrival', lambda a,b: b['events'].pop(-3)),
            ('missing shared departure', lambda a,b: a['events'].pop(-2)),
            ('skewed shared switch', lambda a,b: b['events'][-2].__setitem__(0,551)),
            ('wrong shared CPU', lambda a,b: b['events'][-3].__setitem__(2,0)),
            ('prefix cannot hide exit', lambda a,b: a.update(until_ns=545, exit_ns=545))):
        changed = deepcopy(row)
        mutate(changed['history']['owner'], changed['history']['qt'])
        verdict = sched.wait_observation(changed, BIND, life)
        assert verdict['status'] == 'UNKNOWN' and 'handoffs' not in verdict, (name, verdict)
        passed('shared cutoff rejects '+name, reason=verdict['reason'])

    # The only retained evidence for the owner's leading state is then a
    # clipped switch and a wake. Do not treat the wake as a new switch.
    early = dict(life, deadline_missed=dict(life['deadline_missed'], wait_ns=[235, 600]))
    assert sched.wait_observation(row, BIND, early) == dict(status='UNKNOWN', reason='no-shared-anchor')
    passed('shared cutoff requires independent leading switches')


def _scheduled_wake_checks(record, passed):
    # A remote wake can occur while the task is still on its original vCPU.
    # Exercise both observed shapes: run/wake/block and run/wake/wake/ready.
    before = [(185, 'wake', 0)]
    inside = [(205, 'wake', 3), (230, 'wake', 1)]
    after = [(610, 'wake', 0), (615, 'wake', 0)]
    qt = QT_EVENTS[:1] + before + inside + QT_EVENTS[1:] + after + [(630, 'ready', 3)]
    row, errors = capture(Fake(qt=qt))
    original = deepcopy(row)
    baseline = sched.wait_observation(record, BIND, LIFE)
    view = sched.wait_observation(row, BIND, LIFE)
    assert not errors and row == original and view['status'] == 'OBSERVED', view
    assert view['owner'] == baseline['owner']
    assert view['qt'] == dict(baseline['qt'], scheduled_wakes=list(map(list, before + inside + after)))
    passed('scheduled Qt wakes before during and after wait', observed=view)

    owner = [(150, 'run', 1), (201, 'wake', 2), (251, 'wake', 3), (610, 'block', 1)]
    row, errors = capture(Fake(owner=owner))
    view = sched.wait_observation(row, BIND, LIFE)
    assert not errors and view['status'] == 'OBSERVED', view
    assert view['owner'] == dict(durations_ns=dict(scheduled=400, runnable=0, blocked=0),
                                 transitions=[], scheduled_wakes=[[201, 'wake', 2], [251, 'wake', 3]])
    passed('scheduled owner wakes do not split a running interval', observed=view)

    for name, events, reason in (
        ('same timestamp', [[220, 'wake', 1], [220, 'wake', 2]], 'inconsistent-events'),
        ('backwards notification', [[220, 'wake', 1], [219, 'wake', 0]], 'inconsistent-events'),
        ('switch before notification', [[236, 'wake', 1]], 'inconsistent-events'),
        ('out of range CPU', [[220, 'wake', 4]], 'inconsistent-events'),
        ('wake on wait edge', [[200, 'wake', 1]], 'ambiguous-edge'),
        ('switch on reporting CPU', [[220, 'wake', 1], [222, 'ready', 1],
                                     [223, 'run', 3]], 'inconsistent-events'),
        ('run without switch out', [[220, 'wake', 1], [221, 'run', 3]], 'inconsistent-events'),
        ('wake while runnable', [[210, 'ready', 3], [220, 'wake', 1],
                                 [223, 'run', 3]], 'inconsistent-events'),
        ('off CPU tick', [[210, 'wake', 2], [220, 'block', 3], [226, 'wake', 0],
                          [230, 'run', 3]], 'unscheduled-marker'),
        ('same CPU conflict', [[170, 'ready', 3], [180, 'run', 0], [205, 'wake', 3],
                               [210, 'ready', 0], [220, 'run', 3]], 'concurrent-on-one-cpu'),
        ('prior CPU conflict', [[170, 'ready', 3], [180, 'run', 0], [185, 'wake', 3],
                                [190, 'ready', 0], [195, 'run', 3]], 'concurrent-on-one-cpu'),
    ):
        row = deepcopy(record)
        row['history']['qt']['events'][1:1] = events
        view = sched.wait_observation(row, BIND, LIFE)
        assert view == dict(status='UNKNOWN', reason=reason), (name, view)
        passed('scheduled wake rejection ' + name, reason=reason)


def _handoff_checks(record, passed):
    # One physical event must hit exactly one channel, including at idle
    # boundaries. A switch between two unrelated threads produces no sample.
    streams = [(tid, kind, expression) for tid, peer in ((OWNER, PID), (PID, OWNER))
               for kind, event, expression, _ in sched._streams(tid, peer)
               if event == 'sched_switch']
    count = 0
    for prev in (0, OWNER, PID, 318):
        for nxt in (0, OWNER, PID, 319):
            if prev == nxt:
                continue
            for state in (0, 256, 1, 2, 4, 128):
                hits = [(tid, kind) for tid, kind, expr in streams
                        if _matches(expr, prev, nxt, state)]
                if prev in (OWNER, PID):
                    prefix = 'handoff-' if nxt in (OWNER, PID) else ''
                    expected = [(prev, prefix + ('ready' if state in (0, 256) else 'block'))]
                else:
                    expected = [(nxt, 'run')] if nxt in (OWNER, PID) else []
                assert hits == expected, (prev, nxt, state, hits)
                count += 1
    passed('exclusive switch filters', combinations=count)

    # (monotonic ns, vCPU, prev_pid, next_pid, prev_state). Only the mock
    # filter sees the unrelated IDs. No direct event is fed to both rings.
    switches = [(150, 1, 0, OWNER, 0), (160, 2, 318, PID, 0), (170, 2, PID, 319, 0),
                (210, 1, OWNER, PID, 1), (237, 0, 318, 319, 0), (250, 1, PID, OWNER, 256),
                (300, 1, OWNER, PID, 0), (510, 1, PID, OWNER, 2), (570, 3, 0, PID, 0)]

    def fixture(*, owner_extra=(), switch_extra=()):
        return Fake(owner=sorted([(240, 'wake', 3), (270, 'wake', 0), *owner_extra]),
                    qt=[(220, 'wake', 3), (555, 'wake', 2)], switches=[*switches, *switch_extra])

    port = fixture()
    row, errors = capture(port)
    assert not errors and row['version'] == 2 and row['status'] == 'CAPTURED'
    assert sum(sched.COUNTERS.unpack(c)[0] for c in port.counters.values()) == 12
    assert sum(map(len, port.mapped.values())) == 4_194_304
    assert row['history']['owner']['events'] == [
        [150, 'run', 1], [210, 'block', 1, PID], [240, 'wake', 3], [250, 'run', 1, PID],
        [270, 'wake', 0], [300, 'ready', 1, PID], [510, 'run', 1, PID]]
    assert row['history']['qt']['events'] == [
        [160, 'run', 2], [170, 'ready', 2], [210, 'run', 1, OWNER], [220, 'wake', 3],
        [250, 'ready', 1, OWNER], [300, 'run', 1, OWNER], [510, 'block', 1, OWNER],
        [555, 'wake', 2], [570, 'run', 3]]
    original = deepcopy(row)
    view = sched.wait_observation(row, BIND, LIFE)
    assert row == original and view['status'] == 'OBSERVED', view
    assert view['handoffs'] == [
        dict(at_ns=210, cpu=1, outgoing='owner', incoming='qt', departure='block'),
        dict(at_ns=250, cpu=1, outgoing='qt', incoming='owner', departure='ready'),
        dict(at_ns=300, cpu=1, outgoing='owner', incoming='qt', departure='ready'),
        dict(at_ns=510, cpu=1, outgoing='qt', incoming='owner', departure='block')]
    assert view['owner']['durations_ns'] == dict(scheduled=150, runnable=220, blocked=30)
    assert view['qt']['durations_ns'] == dict(scheduled=280, runnable=75, blocked=45)
    assert view['owner']['scheduled_wakes'] == [[270, 'wake', 0]]
    assert view['qt']['scheduled_wakes'] == [[220, 'wake', 3]]
    passed('single sample in both directions with remote wakes', observed=view)

    for name, role, index, replacement, reason in (
        ('wrong peer', 'owner', 1, [210,'block',1,OWNER], 'invalid-handoff'),
        ('foreign peer', 'qt', 2, [210,'run',1,318], 'invalid-handoff'),
        ('noninteger peer', 'qt', 2, [210,'run',1,float(OWNER)], 'invalid-handoff'),
        ('wake tagged', 'qt', 3, [220,'wake',3,OWNER], 'invalid-handoff'),
        ('extra field', 'owner', 1, [210,'block',1,PID,0], 'invalid-event'),
        ('skew by one ns', 'qt', 2, [209,'run',1,OWNER], 'unpaired-handoff'),
        ('different CPU', 'qt', 2, [210,'run',0,OWNER], 'unpaired-handoff'),
        ('two arrivals', 'owner', 1, [210,'run',1,PID], 'unpaired-handoff'),
        ('two departures', 'qt', 2, [210,'ready',1,OWNER], 'unpaired-handoff'),
        ('missing arrival', 'qt', 2, None, 'unpaired-handoff'),
        ('missing departure', 'owner', 1, None, 'unpaired-handoff'),
        ('untagged arrival', 'qt', 2, [210,'run',1], 'ambiguous-switch'),
        ('untagged departure', 'owner', 1, [210,'block',1], 'ambiguous-switch'),
        ('out of order', 'owner', 2, [251,'wake',3], 'inconsistent-events'),
        ('wrong departure state', 'owner', 1, [210,'ready',1,PID], 'inconsistent-events'),
    ):
        bad = deepcopy(row)
        events = bad['history'][role]['events']
        if replacement is None:
            events.pop(index)
        else:
            events[index] = replacement
        result = sched.wait_observation(bad, BIND, LIFE)
        assert result == dict(status='UNKNOWN', reason=reason), (name, result)
        passed('handoff rejection ' + name, reason=reason)

    for stamp, ends in ((200, (('owner',1), ('qt',2))), (600, (('owner',6), ('qt',6)))):
        bad = deepcopy(row)
        for role, index in ends:
            bad['history'][role]['events'][index][0] = stamp
        assert sched.wait_observation(bad, BIND, LIFE) == dict(status='UNKNOWN', reason='ambiguous-edge')
        passed('handoff wait edge ' + str(stamp))
    bad = deepcopy(row)
    for role, index in (('owner',1), ('qt',2)):
        bad['history'][role]['events'][index][2] = 2
    assert sched.wait_observation(bad, BIND, LIFE) == dict(status='UNKNOWN', reason='inconsistent-events')
    passed('paired CPU conflicts with switch-in')

    assert sched.wait_observation(dict(record,version=1), BIND, LIFE) == sched.wait_observation(record, BIND, LIFE)
    assert sched.wait_observation(dict(row,version=1), BIND, LIFE) == dict(status='UNKNOWN',reason='invalid-handoff')
    passed('legacy triples readable without accepting new tags')
    for version in (1, 2):
        unmarked = deepcopy(row)
        unmarked['version'] = version
        for history in unmarked['history'].values():
            history['events'] = [event[:3] for event in history['events']]
        unmarked['history']['qt']['events'][4][0] -= 1
        unmarked['history']['qt']['events'][5][0] += 1
        unmarked['history']['qt']['events'][6][0] -= 1
        for stamp, reason in ((209, 'concurrent-on-one-cpu'), (210, 'ambiguous-switch'), (211, None)):
            unmarked['history']['qt']['events'][2][0] = stamp
            result = sched.wait_observation(unmarked, BIND, LIFE)
            if reason:
                assert result == dict(status='UNKNOWN', reason=reason), result
            else:
                assert result['status'] == 'OBSERVED' and 'handoffs' not in result
            passed(f'no inferred switch v{version} at {stamp}')

    stale, errors = capture(fixture(owner_extra=[(650,'exit',1)],
                                    switch_extra=[(670,3,PID,OWNER,0)]), exited=True)
    assert not errors and stale['history']['owner']['until_ns'] == 650
    assert sched.wait_observation(stale, BIND, LIFE) == dict(status='UNKNOWN',reason='unpaired-handoff')
    passed('post-exit TID reuse cannot complete a handoff')
    with patch.object(sched, 'HISTORY', 8):
        clipped, errors = capture(fixture())
        assert not errors and clipped['history']['qt']['dropped_prefix'] == 1
        assert sched.wait_observation(clipped, BIND, LIFE)['status'] == 'OBSERVED'
    with patch.object(sched, 'HISTORY', 6):
        clipped, errors = capture(fixture())
        assert not errors and clipped['history']['qt']['dropped_prefix'] == 3
        assert sched.wait_observation(clipped, BIND, LIFE) == dict(status='UNKNOWN', reason='unpaired-handoff')
    passed('clipped history requires both handoff projections')
    with patch.object(sched, 'MAX_SAMPLES', 16):
        assert capture(fixture()) == (row, [])
    with patch.object(sched, 'MAX_SAMPLES', 15):
        full, errors = capture(fixture())
        assert not errors and full['reason']=='record-cap' and 'history' not in full
        assert sched.wait_observation(row, BIND, LIFE) == dict(status='UNKNOWN', reason='record-cap')
    passed('one direct sample costs two retained events')
    size = len(json.dumps(dict(scheduler_diagnostics=row), indent=2))
    with patch.object(sched, 'MAX_JSON', size):
        assert capture(fixture()) == (row, [])
    with patch.object(sched, 'MAX_JSON', size-1):
        full, errors = capture(fixture())
        assert not errors and full['reason']=='record-size' and 'history' not in full
    passed('serialized handoff size includes peer IDs and report nesting', size=size)

    # All four direct channels on CPU 1 contain one sample in this fixture.
    for side, role in enumerate(('owner', 'qt')):
        for kind in ('handoff-ready', 'handoff-block'):
            fd = 200 + GROUP_SIZE + side * len(CHANNELS) + CHANNELS.index(kind)
            def drop_one(port):
                count, enabled, running, lost = sched.COUNTERS.unpack(port.counters[fd])
                assert count == 1 and lost == 0
                port.counters[fd] = sched.COUNTERS.pack(count, enabled, running, 1)
            lost, errors = capture(fixture(), before_stop=drop_one)
            assert not errors and lost['reason'] == 'lost-events' and 'history' not in lost
            passed('direct sample lost ' + role + ' ' + kind)
    for edge in (210, 250):
        collision, errors = capture(fixture(owner_extra=[(edge,'wake',3)]))
        assert not errors and collision['reason'] == 'ambiguous-order' and 'history' not in collision
        passed('remote notification coincides with switch ' + str(edge))
    unordered = fixture()
    unordered.events['owner'].append((210, 'wake', 3))
    invalid, errors = capture(unordered)
    assert not errors and invalid['reason'] == 'bad-sample' and 'history' not in invalid
    passed('out of order raw wake rejected before pairing')


def _port_checks(passed):
    layout = sched._attributes(42)
    assert len(layout) == 96 and struct.unpack_from('<II5Q',layout)==(2,96,42,1,4,19,33554433)
    assert struct.unpack_from('<i',layout,92)==(1,)
    filters = list(sched._streams(107, 103))
    assert [event[2] for event in filters] == [
        'pid == 107', 'next_pid == 107 && prev_pid != 103',
        'prev_pid == 107 && next_pid != 103 && (prev_state == 0 || prev_state == 256)',
        'prev_pid == 107 && next_pid != 103 && prev_state != 0 && prev_state != 256', 'pid == 107',
        'prev_pid == 107 && next_pid == 103 && (prev_state == 0 || prev_state == 256)',
        'prev_pid == 107 && next_pid == 103 && prev_state != 0 && prev_state != 256']
    assert sum(cap+4096 for *_,cap in filters)*8 == 4_194_304
    for tids in (('107',103), (107,True), (107,107), (107,2**31), (1,103)):
        rejects(lambda: sched._streams(*tids), 'invalid-tid')
    passed('x86 timestamp-only samples and filters')
    raw = (b'name: sched_switch\nID: 352\nformat:\n'
           b'\tfield:pid_t prev_pid;\toffset:24;\tsize:4;\tsigned:1;\n'
           b'\tfield:long prev_state;\toffset:32;\tsize:8;\tsigned:1;\n'
           b'\tfield:pid_t next_pid;\toffset:56;\tsize:4;\tsigned:1;\n')
    assert sched._trace_id('sched_switch',raw)==352
    rejects(lambda: sched._trace_id('sched_switch',raw.replace(b'size:8',b'size:2')), 'trace-fields')
    rejects(lambda: sched._trace_id('sched_switch',raw+b'ID: 353\n'), 'trace-id')
    rejects(lambda: sched._trace_id('sched_wakeup',raw), 'trace-name')
    passed('tracefs metadata verification')
    metadata = dict(zip(sched.FIELDS, [raw]+[
        f'name: {event}\nID: {number}\nfield:pid_t pid;\toffset:24;\tsize:4;\tsigned:1;\n'.encode()
        for event,number in [('sched_wakeup',353), ('sched_process_exit',354)]]))
    guest = SimpleNamespace(sysname='Linux',machine='x86_64',release='7.0.0-44-generic')
    def reader(path,limit):
        if path.name=='boot_id': return BOOT.encode()+b'\n'
        if path.name=='online': return b'0-3\n'
        assert path.name=='format' and path.parent.parent==sched.TRACE
        return metadata[path.parent.name]
    port=sched.Linux()
    with patch.object(sched.os,'uname',return_value=guest), patch.object(sched,'_read',side_effect=reader), \
            patch.object(sched,'_syscall') as factory:
        rejects(lambda: port.prepare('other'),'guest-boot')
        assert not factory.called
        assert port.prepare(BOOT)==dict(zip(sched.FIELDS,[352,353,354]))
        assert port.open_event is factory.return_value
        metadata['sched_process_exit']=metadata['sched_process_exit'].replace(b'354',b'353')
        rejects(lambda: port.prepare(BOOT),'duplicate-trace-id')
        guest.release='different'
        rejects(lambda: port.prepare(BOOT),'guest-abi')
    passed('exact guest ABI, boot, processors and event IDs')
    call=Mock(side_effect=[99,-1])
    libc=SimpleNamespace(syscall=call)
    ffi=SimpleNamespace(CDLL=Mock(return_value=libc),create_string_buffer=bytes,
                        c_long=object(),get_errno=lambda:13)
    with patch.dict(sys.modules,{'ctypes':ffi}):
        opening=sched._syscall()
        assert opening(42,2,-1)==99
        ffi.CDLL.assert_called_once_with(None,use_errno=True)
        assert call.restype==ffi.c_long and call.call_args.args==(298,layout,-1,2,-1,8)
        rejects(lambda: opening(42,2,99),'perf_event_open',PermissionError)
        assert call.call_args.args==(298,layout,-1,2,99,8)
    passed('simulated syscall arguments and denial')
    with patch.object(sched.os,'pidfd_open',return_value=99) as pin, \
            patch.object(sched.select,'select',side_effect=[([],[],[]),([99],[],[])]) as check:
        assert port.pin(107)==99 and port.alive(99) and not port.alive(99)
        pin.assert_called_once_with(107,0x80)
        assert check.call_args.args==([99],[],[],0)
    passed('thread pidfd and nonblocking exit checks')
    status = (b'Tgid:\t103\nPid:\t107\nNSpid:\t107\t5\n'
              b'Uid:\t60321\t60321\t60321\t60321\nGid:\t60321\t60321\t60321\t60321\n')
    stat = b'107 (d1-core-clock) S '+18*b'0 '+b'401 0\n'
    for k, wrong in [('valid',status), ('foreign',status.replace(b'103',b'104')),
                     ('credentials',status.replace(b'60321',b'0',1)), ('ambiguous',status+b'Pid: 107\n'),
                     ('namespace',status.replace(b'107\t5',b'107\t1'))]:
        with patch.object(sched,'_read',side_effect=[wrong,stat]):
            if k == 'valid':
                assert sched._task(Path('/not-proc'),107,103)==THREADS['owner']
            else:
                rejects(lambda: sched._task(Path('/not-proc'),107,103),'task-')
        passed('task '+k)
    with patch.object(sched.os,'scandir') as entries, patch.object(sched,'_task',return_value=THREADS['owner']), \
            patch.object(sched,'_read', return_value=b'd1-core-clock\n'):
        entries.return_value.__enter__.return_value = [SimpleNamespace(name=str(t)) for t in [103,107,108]]
        rejects(lambda: sched.Linux().tasks(103),'ambiguous-role')
        entries.return_value.__enter__.return_value = [SimpleNamespace(name='103')]
        rejects(lambda: sched.Linux().tasks(103),'missing-role')
    passed('ambiguous and absent owner')
    port=sched.Linux()
    with patch.object(sched.fcntl,'ioctl') as operation, patch.object(sched.mmap,'mmap') as allocate:
        port.ring(99,'pid == 107',4096)
        port.control(99,sched.ENABLE)
        port.control(99,sched.DISABLE)
        assert [c.args for c in operation.call_args_list]==[(99,0x40082406,b'pid == 107\0'),
                                                            (99,0x2400,1),(99,0x2401,1)]
        assert allocate.call_args.args==(99,8192) and not allocate.call_args.kwargs['trackfd']
    passed('filter before group activation')


def _startup_checks(passed):
    bridge = supervisor.LibrarySupervisor.__new__(supervisor.LibrarySupervisor)
    bridge._startup = object()
    bridge.worker = SimpleNamespace(receive_startup=object())
    bridge.bound = dict(BIND)
    receipt = object()
    bridge._receive = Mock(return_value=receipt)
    listen = Mock()
    with patch.object(supervisor.StartupSramReceipt,'from_record',return_value=receipt), \
            patch.object(supervisor,'time',Clock()):
        assert bridge.startup_receipt(1) is receipt
        with supervisor.observe_startup(listen):
            bridge._receive.return_value = 'bad'
            rejects(lambda: bridge.startup_receipt(1),'receipt differs',ValueError)
            assert not listen.called
            bridge._receive.return_value = receipt
            assert bridge.startup_receipt(1) is receipt
            listen.assert_called_once_with(BIND,1)
            assert listen.call_args.args[0] is not bridge.bound
        assert bridge.startup_receipt(1) is receipt and listen.call_count==1
        with supervisor.observe_startup(lambda *args: None):
            rejects(lambda: bridge.startup_receipt(0),'crossed the deadline',ValueError)
        try:
            with supervisor.observe_startup(listen):
                raise OSError('disconnect')
        except OSError:
            pass
        assert bridge.startup_receipt(1) is receipt and listen.call_count==1
    passed('receipt validation, deadline and observer lifetime')


def _timing_checks(passed):
    """Charge each clock advance to one owned operation, including failed ones."""
    def measured(fault=None, *, deadline=10**9, clock_error=False):
        port = Fake(fault)
        probe = sched.Scheduler(FREEZE, BOOT, BIND['invocation'], PID, 73, port=port)
        cleanup = ['earlier cleanup']
        report = dict(primary='frame deadline', cleanup=cleanup)
        clock = port.clock
        fired = False

        def delay(fn, ns):
            def invoke(*args, **kwargs):
                clock.ns += ns
                return fn(*args, **kwargs)
            return invoke

        def tick():
            nonlocal fired
            if clock_error and port.unmapped and not fired:
                fired = True
                raise OSError('clock unavailable')
            return clock.ns

        def close(fd):
            clock.ns += 11 if fd < 1000 else 13
            Fake.close(port, fd)

        def ring(*args):
            page = Fake.ring(port, *args)
            page.close = delay(page.close, 7)
            return page

        port.close, port.ring = close, ring
        with patch.object(sched, 'time', clock), patch.object(clock, 'monotonic_ns', tick):
            probe.start(BIND, 1)
            clock.ns = 900
            port.control = delay(port.control, 5)
            probe._read = delay(probe._read, 150_000_000 if fault == 'slow' else 17)
            probe.stop()
            probe.stop()
            with patch.object(sched, 'json', SimpleNamespace(dumps=delay(json.dumps, 19))):
                report['scheduler_diagnostics'] = probe.finish(1, cleanup)
            port.verify()
            probe.timing.attach(report, None, deadline)
            assert fired == clock_error and report['primary'] == 'frame deadline'
            assert cleanup[0] == 'earlier cleanup' and not probe.resources
        return report

    report = measured()
    timing = report['observer_timing']
    assert timing['binding'] == BIND and timing['status'] == 'OBSERVED'
    assert timing['phases_ns'] == dict(disarm=[900,920], sample_read=[920,937],
                                       size_check=[937,956], release=[956,1990]), timing
    assert timing['checked_ns'] == 1990 and timing['expired'] is False
    for category, n, cost in (('unmap',56,7), ('event_close',56,11), ('thread_close',2,13)):
        assert timing['release'][category] == dict(attempts=n, measured=n, total_ns=n*cost, max_ns=cost)
    passed('separate disarm read size and release costs', timing=timing)

    for offset in (-1, 0, 1):
        row = measured(deadline=1990+offset)
        assert row['scheduler_diagnostics']['status'] == 'CAPTURED'
        assert row['observer_timing']['expired'] == (offset <= 0)
        assert row['cleanup'][1:] == (['Observer overall deadline reached by end of cleanup']
                                      if offset <= 0 else [])
        passed(f'overall deadline offset {offset} ns', cleanup=row['cleanup'])

    slow = measured('slow')
    assert slow['scheduler_diagnostics']['reason'] == 'capture-timeout'
    partial = slow['observer_timing']
    assert partial['phases_ns']['sample_read'] == [920,150000920] and 'size_check' not in partial['phases_ns']
    assert partial['expired'] is False and partial['release'] == timing['release']
    passed('read expiry is separate from overall deadline', timing=partial)

    for fault in ('close', 'cleanup'):
        row = measured(fault, deadline=1000)
        details = row['observer_timing']
        assert details['release'] == timing['release'] and details['expired'] is True
        assert ('sample_read' in details['phases_ns']) == (fault == 'close')
        expected = ['scheduler cpu0/owner/exit fd: os-error-5']
        if fault == 'cleanup':
            expected[:0] = ['scheduler cpu0 disable: os-error-5', 'scheduler cpu0/owner/exit map: os-error-5']
        assert row['cleanup'][1:-1] == expected
        passed('deadline and all cleanup causes '+fault, cleanup=row['cleanup'], timing=details)
    lost = measured(clock_error=True)
    costs = lost['observer_timing']['release']
    assert lost['observer_timing']['status'] == 'UNKNOWN' and costs['unmap']['measured'] == 55
    assert costs['unmap']['attempts'] == 56 and costs['thread_close']['attempts'] == 2
    assert lost['scheduler_diagnostics']['status'] == 'CAPTURED'
    passed('clock failure cannot skip a close', costs=costs)

    for value in (None, True, 899, 1 << 63):
        timer = sched.ObserverTiming()
        summary = dict(scheduler_diagnostics=report['scheduler_diagnostics'], cleanup=[])
        with patch.object(sched, 'time', Clock(900)):
            assert timer.now() == 900
        with patch.object(sched, 'time', Clock(value)):
            timer.attach(summary, None, 1000)
        assert summary['cleanup'] == ['Observer overall deadline unverified after cleanup']
        assert summary['observer_timing']['expired'] is None
        assert summary['observer_timing']['status'] == 'UNKNOWN'
    passed('unverifiable final clock cannot authorize completion')


def _poll_checks(passed):
    import pulse_relay as pulse
    backend = dict(path=str(pulse.BACKEND), device=1, inode=2, pid=501, uid=61184, gid=61184)
    worker = dict(pid=PID, uid=60321, gid=60321, run_id=RUN, boot_id=BOOT, invocation=BIND['invocation'])
    terminal = dict(status='CLOSED', worker=worker)
    relay = pulse.PulseRelay(pulse.FRONTEND, backend, deadline=3)
    clock = Clock()
    reads, writes = [10], [11]
    reply = ([10], [], [])
    assert pulse.POLL_HISTORY == sched.POLL_HISTORY == 64 and pulse.MAX_POLL == .025

    def poll(deadline, duration):
        def wait(*args):
            clock.ns += duration
            return reply
        start = clock.ns
        wait_for = min(.025, deadline-clock.monotonic())
        selector = Mock(side_effect=wait)
        with patch.object(pulse,'time',clock), patch.object(pulse,'select',SimpleNamespace(select=selector)):
            assert relay._poll(reads, writes, deadline) is reply
        selector.assert_called_once_with(reads, writes, [], wait_for)
        return [start, round(wait_for * 1e9), clock.ns]

    clock.ns = 195
    samples = [poll(1,55), poll(1,120), poll(1,220), poll(790/1e9,20)]
    assert samples[-1] == [590,200,610] and samples[0][1] == 25_000_000
    assert relay.poll_history() is None
    relay._thread = SimpleNamespace(is_alive=lambda: True)
    relay._closed = terminal
    assert relay.poll_history() is None
    relay._thread = SimpleNamespace(is_alive=lambda: False)
    assert relay.poll_history() == dict(worker=worker, dropped_prefix=False, polls_ns=samples)
    passed('only existing waits with original timeout and confirmed pump exit', samples=samples)

    # Exercise the actual forwarding loop with inert descriptor tokens.
    # End the first pass by observing the existing worker exit descriptor.
    for fault in ('none', 'return stamp', 'select'):
        pump = pulse.PulseRelay(pulse.FRONTEND, backend, deadline=3)
        pump._configure_phase = 'FORWARDING_ENABLED'
        pump._backend_fd, pump._worker_fd = 20, 21
        pump._listener = Mock()
        select_call = Mock(return_value=([21], [], []))
        if fault == 'select':
            select_call.side_effect = OSError('poll failed')
        end = OSError('no timestamp') if fault == 'return stamp' else 200
        with (patch.object(pulse, 'time', clock), patch.object(clock, 'monotonic_ns', side_effect=[100, end]),
              patch.object(pulse, 'select', SimpleNamespace(select=select_call))):
            pump._pump()
        select_call.assert_called_once_with([20, pump._listener, 21], [], [], .025)
        pump._listener.close.assert_called_once_with()
        assert pump._stop.is_set()
        if fault == 'select':
            assert pump._failure == 'OSError: poll failed' and not pump._polls
        else:
            assert pump._reason == 'worker-exited' and pump._failure is None
            if fault == 'return stamp':
                assert pump._polls is None
            else:
                assert list(pump._polls) == [(100, 25_000_000, 200)]
        passed('unchanged pump handling '+fault)

    record, errors = capture(Fake(owner=[(150,'run',0),(210,'block',0),(580,'wake',2),(590,'run',1)]))
    assert not errors
    timing = sched.ObserverTiming()
    report = dict(scheduler_diagnostics=record, pulse_relay=dict(terminal=terminal), cleanup=[])
    with patch.object(sched,'time',Clock(950)):
        timing.end('pulse_close',900)
        timing.attach(report,relay,1000)
    observed = sched.pulse_observation(json.loads(json.dumps(report)), BIND, LIFE)
    assert observed == dict(status='OBSERVED', windows=[dict(joint_block_ns=[235,570], status='OBSERVED',
                            returns=[dict(return_ns=t, within_request=True) for t in (250,370)])])
    passed('verified poll returns strictly within joint block', observed=observed)

    for name, invalid in (
        ('worker', lambda r,t,p: p['worker'].update(pid=OWNER)),
        ('terminal', lambda r,t,p: r['pulse_relay']['terminal']['worker'].update(invocation='e'*32)),
        ('join timeout', lambda r,t,p: r['pulse_relay']['terminal'].update(status='INCOMPLETE')),
        ('timing run', lambda r,t,p: t['binding'].update(run_id='f'*32)),
        ('boot', lambda r,t,p: p['worker'].update(boot_id='0'*36)),
        ('foreign run', lambda r,t,p: p['worker'].update(run_id='e'*32)),
        ('late shutdown', lambda r,t,p: t.update(checked_ns=925)),
        ('missing', lambda r,t,p: t.pop('pulse')),
        ('clock', lambda r,t,p: t.update(clock='CLOCK_REALTIME')),
        ('uncovered', lambda r,t,p: p['polls_ns'].pop(0)),
        ('missing tail', lambda r,t,p: p.update(polls_ns=p['polls_ns'][:2])),
        ('late only', lambda r,t,p: p.update(polls_ns=[[195,200,610]])),
        ('edge only', lambda r,t,p: p.update(polls_ns=[[195,200,235],[235,200,570]])),
        ('prefix', lambda r,t,p: p.update(dropped_prefix=True)),
        ('oversize', lambda r,t,p: p.update(polls_ns=[[195,1,195]]*65)),
        ('overlap', lambda r,t,p: p['polls_ns'][1].__setitem__(0,249)),
        ('timeout', lambda r,t,p: p['polls_ns'][0].__setitem__(1,25_000_001)),
        ('boolean', lambda r,t,p: p['polls_ns'][0].__setitem__(1,True)),
        ('after close', lambda r,t,p: p['polls_ns'][-1].__setitem__(2,951)),
        ('no valid interval', lambda r,t,p: r['scheduler_diagnostics'].update(status='UNAVAILABLE')),
    ):
        copy = json.loads(json.dumps(report))
        details = copy['observer_timing']
        invalid(copy, details, details['pulse'])
        bad = sched.pulse_observation(copy, BIND, LIFE)
        assert bad['status'] == 'UNKNOWN', (name,bad)
        if name in ('uncovered', 'missing tail'):
            assert bad['windows'][0]['returns'] and bad['windows'][0]['status'] == 'UNKNOWN'
        passed('poll rejection '+name, observed=bad)

    split, errors = capture(Fake(owner=[(150,'run',0), (210,'block',0), (360,'wake',2),
                                       (380,'run',1), (470,'block',1), (580,'wake',2), (590,'run',1)]))
    divided = sched.pulse_observation(dict(report, scheduler_diagnostics=split), BIND, LIFE)
    assert not errors and divided['status'] == 'UNKNOWN'
    assert [r['joint_block_ns'] for r in divided['windows']] == [[235,360], [470,570]]
    assert [r['status'] for r in divided['windows']] == ['OBSERVED', 'UNKNOWN']
    passed('one witnessed joint block cannot cover another', observed=divided)

    tail = [poll(1,1) for _ in range(65)]
    assert relay.poll_history() == dict(worker=worker, dropped_prefix=True, polls_ns=tail[-64:])
    assert report['observer_timing']['pulse']['polls_ns'] == samples
    passed('bounded poll history and detached copy')
    with patch.object(sched, 'time', Clock(950)):
        small = dict(scheduler_diagnostics=record, pulse_relay=dict(terminal=terminal), cleanup=[])
        original = len(json.dumps(dict(scheduler_diagnostics=record), indent=2))
        with patch.object(sched, 'MAX_JSON', original+1700):
            timing.attach(small,relay,1000)
            assert small['observer_timing']['pulse'] == dict(status='UNKNOWN',reason='record-size')
            assert len(json.dumps({k: small[k] for k in ('observer_timing','scheduler_diagnostics')},
                                  indent=2)) <= sched.MAX_JSON
        minimal = dict(scheduler_diagnostics=record, cleanup=[])
        with patch.object(sched,'MAX_JSON',original):
            timing.attach(minimal,relay,949)
            assert 'observer_timing' not in minimal and minimal['cleanup']
            assert minimal['scheduler_diagnostics'] == record
    passed('optional polls yield to trace budget and overall deadline')

    broken = Mock(side_effect=OSError('select failed'))
    with patch.object(pulse,'time',clock), patch.object(pulse,'select',SimpleNamespace(select=broken)):
        rejects(lambda: relay._poll(reads,writes,1),'select failed',OSError)
        assert broken.call_count == 1
        rejects(lambda: relay._poll(reads,writes,0),'deadline elapsed',TimeoutError)
        assert broken.call_count == 1
    with patch.object(clock,'monotonic_ns',side_effect=OSError('unavailable')):
        poll(1,1)
        assert relay.poll_history() is None
    passed('select failure never retried and lost measurement never interrupts relay')


if __name__ == '__main__':
    print(json.dumps(dict(rows=checks(), denied=denied), sort_keys=True))
