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
    def __init__(self, fault=None, owner=OWNER_EVENTS, qt=QT_EVENTS):
        self.fault = fault
        self.events = dict(owner=owner, qt=qt)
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
        assert cpu == (fd-200)//10 and leader == (fd-fd%10 if fd%10 else -1)
        if self.fault == 'fd' and fd == 212:
            raise OSError(24, 'descriptors')
        self.opened[fd] = event, cpu
        return fd

    def ring(self, fd, expression, capacity):
        assert not self.enabled
        if self.fault == 'map' and fd == 205:
            raise OSError(12, 'map')
        event_id, cpu = self.opened[fd]
        role = 'owner' if fd % 10 < 5 else 'qt'
        tid = THREADS[role]['tid']
        kind, event, want, size = sched._streams(tid)[fd % 5]
        assert expression == want and capacity == size and str(tid) in expression
        assert self.prepare(BOOT)[event] == event_id
        page = Memory(4096+capacity)
        self.mapped[fd] = page
        page.fd, page.port = fd, self
        stamps = [ns for ns, k, n in self.events[role] if (k, n) == (kind, cpu)]
        count = len(stamps)
        self.counters[fd] = struct.pack('<4Q', count, 850, 850, 0)
        struct.pack_into('<4Q', page, 1024, 16*count, 0, 4096, capacity)
        for i, ns in enumerate(stamps):
            struct.pack_into('<IHHQ', page, 4096+16*i, 9, 0, 16, ns)
        if self.fault == 'limit':
            self.clock.ns = 250_000_100
        return page

    def control(self, leader, op):
        assert leader % 10 == 0
        if op == sched.ENABLE:
            assert len(self.mapped) == 40
            self.enabled.append(leader)
            if self.fault == 'enable' and leader == 220:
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
    _scheduled_wake_checks(record, passed)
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
    assert not denied
    return rows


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


def _port_checks(passed):
    layout = sched._attributes(42)
    assert len(layout) == 96 and struct.unpack_from('<II5Q',layout)==(2,96,42,1,4,19,33554433)
    assert struct.unpack_from('<i',layout,92)==(1,)
    filters = list(sched._streams(107))
    assert [event[2] for event in filters] == [
        'pid == 107','next_pid == 107','prev_pid == 107 && (prev_state == 0 || prev_state == 256)',
        'prev_pid == 107 && prev_state != 0 && prev_state != 256','pid == 107']
    assert sum(cap+4096 for *_,cap in filters)*8 == 4_390_912
    rejects(lambda: list(sched._streams('107')), 'invalid-tid')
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


if __name__ == '__main__':
    print(json.dumps(dict(rows=checks(), denied=denied), sort_keys=True))
