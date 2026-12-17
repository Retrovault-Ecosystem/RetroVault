"""Independent lifetime actors for the disposable D1 probe only.

The coordinator holds the Bubblewrap monitor alive while these helpers run.
The watchdog and manager analogue inherit the exact fixture pidfd. The private
heartbeat pipe and attached pidfd exercise fixture failure domains without
providing production authentication, journaling or system-unit authority.
"""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import select
import signal
import struct
import subprocess
import time


WATCHDOG_SCENARIOS = ('controller-death', 'heartbeat-expiry', 'watchdog-loss')
_PYTHON = '/usr/bin/python3.14'
_ROOT = str(Path(__file__).resolve().parents[2])
_SCRIPT = (
    'import sys\n'
    'sys.path.insert(0, sys.argv[1])\n'
    'from services.libretro_runtime.harmless_watchdog import _actor\n'
    '_actor(*sys.argv[2:])\n'
)
_MS = 1_000_000
_READY_NS = 550 * _MS
_GRACE_NS = 650 * _MS
_WATCHDOG_NS = 1_250 * _MS
_MANAGER_NS = 1_550 * _MS
_COLLECT_NS = 2_250 * _MS
_BEAT = struct.Struct('!Q')


def _exited(pidfd):
    poller = select.poll()
    poller.register(pidfd, select.POLLIN)
    return bool(poller.poll(0))


def _wait(poller, deadline):
    remaining = deadline - time.monotonic_ns()
    return poller.poll(max(1, (remaining + _MS - 1) // _MS)) if remaining > 0 else []


def _fixture_pid(pidfd):
    if os.readlink(f'/proc/self/fd/{pidfd}') != 'anon_inode:[pidfd]' or _exited(pidfd):
        raise ValueError('A live, owned harmless probe pidfd is required.')
    with open(f'/proc/self/fdinfo/{pidfd}', 'rb') as info:
        pids = [line.split()[1] for line in info.read(4096).splitlines() if line.startswith(b'Pid:')]
    if len(pids) != 1 or not pids[0].isdigit():
        raise ValueError('Harmless probe pidfd identity unavailable.')
    pid = int(pids[0])
    with open(f'/proc/{pid}/status', 'rb') as status:
        probe = dict(line.split(b':', 1) for line in status.read(8192).splitlines() if b':' in line)
    monitor_pid = int(probe[b'PPid'])
    with open(f'/proc/{monitor_pid}/status', 'rb') as status:
        monitor = dict(line.split(b':', 1) for line in status.read(8192).splitlines() if b':' in line)
    if (pid <= 1 or monitor_pid <= 1 or int(monitor[b'PPid']) != os.getpid()
            or int(probe[b'NSpid'].split()[-1]) != 1
            or os.readlink(f'/proc/{pid}/ns/pid') == os.readlink('/proc/self/ns/pid')
            or _exited(pidfd)):
        raise ValueError('Watchdog target is outside the owned disposable PID namespace.')
    return pid


def _controller(scenario, armed, control, heartbeat):
    if os.read(control, 1) != b'G':
        raise RuntimeError('Harmless controller activation not received.')
    poller = select.poll()
    poller.register(control, select.POLLIN)
    sequence = 0
    while True:
        try:
            if os.write(heartbeat, _BEAT.pack(sequence)) != _BEAT.size:
                raise OSError('Incomplete fixture heartbeat.')
        except BrokenPipeError:
            # The controller remains live when its independent watchdog dies.
            pass
        if scenario == 'controller-death':
            return
        if scenario == 'heartbeat-expiry':
            _wait(poller, armed + _COLLECT_NS)
            return
        if _wait(poller, min(armed + _COLLECT_NS, time.monotonic_ns() + 50 * _MS)):
            return
        if time.monotonic_ns() >= armed + _COLLECT_NS:
            return
        sequence += 1


def _emit(actor, run_id, cause=None, *, controller_alive=None, action_ns=None,
          last_heartbeat_ns=None, heartbeat_sequence=None):
    row = {'actor': actor, 'actor_pid': os.getpid(), 'run_id': run_id, 'cause': cause,
           'controller_alive_at_action': controller_alive, 'action_ns': action_ns,
           'last_heartbeat_ns': last_heartbeat_ns, 'heartbeat_sequence': heartbeat_sequence}
    print(json.dumps(row, sort_keys=True), flush=True)


def _stop(actor, run_id, cause, target, controller, deadline, **heartbeat):
    alive = not _exited(controller)
    action_ns = time.monotonic_ns()
    signal.pidfd_send_signal(target, signal.SIGKILL)
    _emit(actor, run_id, cause, controller_alive=alive, action_ns=action_ns, **heartbeat)
    # Keep the watchdog live during its signal's teardown. Otherwise the
    # manager could observe watchdog exit before the target finishes exiting.
    poller = select.poll()
    poller.register(target, select.POLLIN)
    if not _exited(target) and not _wait(poller, deadline):
        raise TimeoutError('Harmless watchdog target exit unobserved.')


def _watchdog(run_id, armed, target, controller, heartbeat, ready):
    from qualification.r7.lifetime import Watchdog

    tag = sha256(run_id.encode('ascii')).hexdigest()[:16]
    policy = Watchdog(f'rvqual-workload-{tag}.service', armed, armed + _WATCHDOG_NS, _GRACE_NS)
    poller = select.poll()
    poller.register(target, select.POLLIN)
    poller.register(controller, select.POLLIN)
    poller.register(heartbeat, select.POLLIN)
    os.write(ready, b'W')
    os.close(ready)
    sequence = None
    while True:
        if _exited(target):
            _emit('watchdog', run_id)
            return
        now = time.monotonic_ns()
        controller_alive = not _exited(controller)
        # A unique inherited controller pipe and already-bound PIDFD model the
        # external authentication and cgroup identity inputs for this fixture.
        decision = policy.observe(now_ns=now, controller_alive=controller_alive, sequence=sequence,
                                  heartbeat_authenticated=True, cgroup_identity_matches=True)
        if decision['action'] == 'STOP_OWNED_UNIT':
            cause = 'controller-death' if not controller_alive else (
                'heartbeat-expiry' if now - policy.last_heartbeat_ns >= _GRACE_NS else 'watchdog-deadline')
            _stop('watchdog', run_id, cause, target, controller, armed + _COLLECT_NS,
                  last_heartbeat_ns=policy.last_heartbeat_ns, heartbeat_sequence=policy.last_sequence)
            return
        next_deadline = min(policy.deadline_ns, policy.last_heartbeat_ns + _GRACE_NS)
        for fd, _ in _wait(poller, next_deadline):
            if fd == heartbeat:
                frame = os.read(fd, _BEAT.size)
                if len(frame) == _BEAT.size:
                    sequence, = _BEAT.unpack(frame)
                elif frame:
                    raise ValueError('Malformed fixture heartbeat.')
                else:
                    poller.unregister(fd)


def _manager(run_id, armed, target, controller, watchdog, ready):
    poller = select.poll()
    poller.register(target, select.POLLIN)
    poller.register(watchdog, select.POLLIN)
    os.write(ready, b'M')
    os.close(ready)
    deadline = armed + _MANAGER_NS
    while True:
        if _exited(target):
            _emit('manager-analogue', run_id)
            return
        lost = _exited(watchdog)
        if lost or time.monotonic_ns() >= deadline:
            cause = 'watchdog-loss' if lost else 'manager-deadline'
            _stop('manager-analogue', run_id, cause, target, controller, armed + _COLLECT_NS)
            return
        _wait(poller, deadline)


def _actor(role, label, *arguments):
    args = tuple(map(int, arguments))
    if role == 'controller':
        _controller(label, *args)
    elif role == 'watchdog':
        _watchdog(label, *args)
    elif role == 'manager':
        _manager(label, *args)
    else:
        raise ValueError('Unknown harmless watchdog fixture role.')


def _pipe(stack):
    read, write = os.pipe2(os.O_CLOEXEC)
    return (
        stack.enter_context(os.fdopen(read, 'rb', buffering=0)),
        stack.enter_context(os.fdopen(write, 'wb', buffering=0)),
    )


def _spawn(processes, role, label, *args, pass_fds=()):
    process = subprocess.Popen(
        (_PYTHON, '-I', '-B', '-S', '-c', _SCRIPT, _ROOT, role, label, *map(str, args)),
        pass_fds=pass_fds, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, bufsize=0, cwd='/', env={'LANG': 'C'},
    )
    processes.append(process)
    return process


def _receipt(process, armed):
    left = max(0.001, (armed + _COLLECT_NS - time.monotonic_ns()) / 1e9)
    exit_code = process.wait(timeout=left)
    raw = os.read(process.stdout.fileno(), 4097)
    if raw:
        if len(raw) > 4096 or raw.count(b'\n') != 1 or not raw.endswith(b'\n'):
            raise ValueError('Invalid harmless watchdog receipt framing.')
        return exit_code, json.loads(raw)
    return exit_code, None


@dataclass
class _FixtureWatchdog:
    run_id: str
    scenario: str
    target: int
    target_pid: int
    armed_ns: int
    control: object
    controller: subprocess.Popen
    watchdog: subprocess.Popen
    manager: subprocess.Popen

    def collect(self):
        if not _exited(self.target):
            raise ValueError('Harmless watchdog target is still live.')
        watchdog_exit, watcher = _receipt(self.watchdog, self.armed_ns)
        manager_exit, manager = _receipt(self.manager, self.armed_ns)
        controller_exit_before_cleanup = self.controller.poll()
        self.control.close()
        controller_exit, controller_report = _receipt(self.controller, self.armed_ns)
        lost = self.scenario == 'watchdog-loss'
        if ((lost and (watchdog_exit != -signal.SIGKILL or watcher is not None))
                or (not lost and (watchdog_exit != 0 or watcher is None))
                or manager_exit != 0 or manager is None
                or controller_exit != 0 or controller_report is not None):
            raise ValueError('Harmless lifetime helper exit or receipt mismatch.')
        controllers_alive = self.scenario != 'controller-death'
        expected_actor = 'manager-analogue' if lost else 'watchdog'
        reports = [(manager, 'manager-analogue', self.manager.pid)]
        if watcher is not None:
            reports.append((watcher, 'watchdog', self.watchdog.pid))
        for row, actor, pid in reports:
            if (type(row) is not dict or row.get('actor') != actor or row.get('actor_pid') != pid
                    or row.get('run_id') != self.run_id):
                raise ValueError('Harmless lifetime receipt is not bound to its helper.')
        actions = [row for row, _, _ in reports if row.get('cause') is not None]
        if len(actions) != 1:
            raise ValueError('Expected one independent harmless termination action.')
        action, = actions
        if (action['actor'] != expected_actor or action['cause'] != self.scenario
                or action['controller_alive_at_action'] is not controllers_alive
                or (controller_exit_before_cleanup is None) is not controllers_alive
                or type(action['action_ns']) is not int
                or not self.armed_ns <= action['action_ns'] < self.armed_ns + _MANAGER_NS):
            raise ValueError('Harmless lifetime action does not match the injected failure.')
        if self.scenario == 'heartbeat-expiry' and (
            action['heartbeat_sequence'] != 0
            or action['action_ns'] - action['last_heartbeat_ns'] < _GRACE_NS
        ):
            raise ValueError('Harmless heartbeat expiry was not observed after a real heartbeat.')
        return {'run_id': self.run_id, 'scenario': self.scenario, 'target_pid': self.target_pid,
                'target_exited': True, 'actor': action['actor'], 'cause': action['cause'],
                'controller_alive_at_action': action['controller_alive_at_action'],
                'armed_ns': self.armed_ns, 'action_ns': action['action_ns'],
                'controller_pid': self.controller.pid, 'controller_exit': controller_exit,
                'watchdog_pid': self.watchdog.pid, 'watchdog_exit': watchdog_exit,
                'manager_pid': self.manager.pid, 'manager_exit': manager_exit,
                'watchdog_report': watcher, 'manager_report': manager}


def _close_helpers(processes):
    failures = []
    for process in reversed(processes):
        try:
            if process.poll() is None:
                process.kill()
        except OSError as exc:
            failures.append(exc)
    for process in reversed(processes):
        try:
            process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            failures.append(exc)
        try:
            process.stdout.close()
        except OSError as exc:
            failures.append(exc)
    if failures:
        raise ExceptionGroup('Harmless lifetime helper cleanup failed.', failures)


@contextmanager
def arm_fixture_watchdog(pidfd, *, run_id, scenario):
    """Arm exact-probe lifetime helpers after the disposable supervisor releases."""
    if (type(run_id) is not str or re.fullmatch(r'[A-Za-z0-9_-]{1,64}', run_id) is None
            or type(scenario) is not str or scenario not in WATCHDOG_SCENARIOS
            or type(pidfd) is not int or pidfd < 0 or os.geteuid() == 0):
        raise ValueError('Invalid unprivileged harmless watchdog fixture configuration.')
    with ExitStack() as stack:
        target = os.dup(pidfd)
        stack.callback(os.close, target)
        pid = _fixture_pid(target)
        control_read, control_write = _pipe(stack)
        beat_read, beat_write = _pipe(stack)
        ready_read, ready_write = _pipe(stack)
        processes = []
        stack.callback(_close_helpers, processes)
        armed = time.monotonic_ns()
        control, heartbeat = control_read.fileno(), beat_write.fileno()
        controller = _spawn(processes, 'controller', scenario, armed, control, heartbeat,
                            pass_fds=(control, heartbeat))
        control_read.close()
        beat_write.close()
        controller_fd = os.pidfd_open(controller.pid)
        stack.callback(os.close, controller_fd)
        receive, ready = beat_read.fileno(), ready_write.fileno()
        watchdog = _spawn(processes, 'watchdog', run_id, armed, target, controller_fd, receive, ready,
                          pass_fds=(target, controller_fd, receive, ready))
        beat_read.close()
        watchdog_fd = os.pidfd_open(watchdog.pid)
        stack.callback(os.close, watchdog_fd)
        manager = _spawn(processes, 'manager', run_id, armed, target, controller_fd, watchdog_fd, ready,
                         pass_fds=(target, controller_fd, watchdog_fd, ready))
        ready_write.close()
        poller = select.poll()
        poller.register(ready_read, select.POLLIN)
        markers = b''
        while len(markers) < 2:
            if not _wait(poller, armed + _READY_NS):
                raise TimeoutError('Harmless lifetime helpers failed to arm.')
            data = os.read(ready_read.fileno(), 3 - len(markers))
            if not data:
                raise ValueError('Harmless lifetime helper exited before arming.')
            markers += data
        if sorted(markers) != list(b'MW') or _exited(watchdog_fd) or _exited(controller_fd):
            raise ValueError('Harmless lifetime helper readiness mismatch.')
        control_write.write(b'G')
        if scenario == 'watchdog-loss':
            signal.pidfd_send_signal(watchdog_fd, signal.SIGKILL)
        yield _FixtureWatchdog(run_id, scenario, target, pid, armed,
                               control_write, controller, watchdog, manager)
