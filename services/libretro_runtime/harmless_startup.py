"""Run the D1 startup supervisor against a fixed, disposable Linux probe.

The process, namespace, private artifact readback, gate and protocol pipes are
real. Boundary requirements outside this fixture are declarations, not live
containment evidence. Both artifact hashes must identify the synthetic fixture.
"""

from contextlib import ExitStack
from dataclasses import asdict, dataclass
import errno
from hashlib import sha256
from pathlib import Path
import json
import os
import resource
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time

from .containment_probe import (
    ContainmentChallenge, DESCENDANT_SCENARIOS, SCENARIOS, SETUP_SECONDS,
    WATCHDOG_SCENARIOS, WORKLOAD_SECONDS, check_containment,
)
from .harmless_worker import CONTENT_FIXTURE, CORE_FIXTURE, RELEASE
from .launch_boundary import BoundaryObservation, LaunchPlan, digest
from .protocol import pairs
from .worker_artifact_paths import WorkerPathObservation, worker_artifact_mounts
from .worker_path_startup import WorkerPathStartupObservation, WorkerPathSupervisor
from .workload_credentials import MAX_STATUS_BYTES, parse_proc_status, require_distinct_host_workload


_BWRAP = '/usr/bin/bwrap'
_PYTHON = '/usr/bin/python3.14'
_RUNTIME = ('/lib64/ld-linux-x86-64.so.2', '/usr/lib/x86_64-linux-gnu', '/usr/lib/python3.14')
_CODE = (
    "import sys\n"
    "sys.path.insert(0, '/fixture-code')\n"
    "from services.libretro_runtime.harmless_worker import probe\n"
    "probe(*sys.argv[1:])\n"
)
_WORKER_CODE = (
    "import sys\n"
    "sys.path.insert(0, '/fixture-code')\n"
    "from services.libretro_runtime.harmless_worker import worker_probe\n"
    "worker_probe(sys.argv[1])\n"
)
_SETUP_CAP = 4096
_STREAM_CAP = 65536


def _read_setup(fd, deadline, *, line):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    received = bytearray()
    while len(received) <= _SETUP_CAP:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('Harmless probe setup deadline.')
        if not poll.poll(int(left * 1000) + 1):
            continue
        block = os.read(fd, _SETUP_CAP + 1 - len(received))
        if time.monotonic() >= deadline:
            raise TimeoutError('Harmless probe setup deadline.')
        if not block:
            if received and not line:
                return json.loads(received, object_pairs_hook=pairs)
            raise ValueError('Harmless probe exited before its setup report.')
        received.extend(block)
        if line and b'\n' in received:
            if len(received) > _SETUP_CAP or received.count(b'\n') != 1 or not received.endswith(b'\n'):
                raise ValueError('Invalid harmless probe setup framing.')
            return json.loads(received, object_pairs_hook=pairs)
    raise ValueError('Harmless probe setup output limit.')


def _pidfd_exited(pidfd):
    probe = select.poll()
    probe.register(pidfd, select.POLLIN)
    return bool(probe.poll(0))


class _MemoryEvidence:
    def __init__(self):
        self.records = []

    def append(self, entry):
        self.records.append(entry)
        return digest(entry)


@dataclass(frozen=True)
class HarmlessStartupResult:
    probe_pid: int | None
    mount_namespace: str | None
    release_written: bool
    configure_written: bool
    probe_exited: bool
    monitor_exit: int | None
    final: dict
    records: tuple[dict, ...]
    cleanup_errors: tuple[str, ...]
    descendant_pid: int | None = None
    descendant_exited: bool = False
    watchdog: dict | None = None
    watchdog_error: str | None = None

    @property
    def disposition(self):
        return 'INCOMPLETE' if self.cleanup_errors or self.watchdog_error else self.final['payload']['disposition']


class _HarmlessAuthority:
    def __init__(self, plan, mounts, challenge=None, *, worker_lifecycle=False):
        self.plan = plan
        self.mounts = mounts
        self.process = None
        self.info_fd = self.pidfd = self.proc_fd = None
        self.probe_pid = None
        self.namespace = None
        self.token = self.observation_id = None
        self.paths = None
        self.release_attempted = self.release_written = self.configure_written = False
        self.killed = self.probe_exited = False
        self.setup_deadline = 0
        self.challenge = challenge
        self.worker_lifecycle = worker_lifecycle
        self.control_messages = 0
        self.record = None
        self.configured_at = None
        self.descendant_pid = self.descendant_pidfd = None
        self.descendant_exited = False

    def create_gated(self, plan):
        if plan != self.plan or self.process is not None:
            raise ValueError('Harmless probe is bound to one plan and invocation.')
        setup_seconds = SETUP_SECONDS if self.challenge is not None else 5
        self.setup_deadline = time.monotonic() + setup_seconds
        self.info_fd, info_writer = os.pipe2(os.O_CLOEXEC)
        try:
            runtime = tuple(arg for path in (_PYTHON, *_RUNTIME) for arg in ('--ro-bind', path, path))
            private_save = ()
            challenge_args = ()
            if self.challenge is not None:
                size = self.plan.requirements()['storage_bytes'] if self.challenge.scenario == 'resource-limits' else 1048576
                private_save = ('--size', str(size), '--tmpfs', '/d1/save')
                challenge_args = (json.dumps(asdict(self.challenge)),)
            entry = (_WORKER_CODE, json.dumps(asdict(plan.request))) if self.worker_lifecycle else (
                _CODE, plan.request.run_id, plan.request.core_path, plan.request.content_path, *challenge_args)
            command = (
                _BWRAP, '--unshare-user', '--unshare-pid', '--as-pid-1', '--unshare-net',
                '--disable-userns', '--cap-drop', 'ALL', '--die-with-parent', '--clearenv',
                '--chdir', '/', '--proc', '/proc', '--info-fd', str(info_writer),
                *runtime, '--ro-bind', str(Path(__file__).resolve().parent),
                '/fixture-code/services/libretro_runtime',
                *self.mounts.options, *private_save, '--remount-ro', '/',
                '--', _PYTHON, '-I', '-S', '-B', '-c', *entry,
            )
            self.process = subprocess.Popen(
                command, pass_fds=(*self.mounts.pass_fds, info_writer), cwd='/',
                env={'LANG': 'C'}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, bufsize=0, start_new_session=True,
            )
        finally:
            os.close(info_writer)
        os.set_blocking(self.process.stdin.fileno(), False)
        self.token = digest({'fixture': 'd1-harmless-startup', 'monitor': self.process.pid,
                             'plan': plan.sha256, 'staging': self.mounts.staging.sha256,
                             'time_ns': time.monotonic_ns()})
        return self.token

    def _owned(self, token):
        if self.token is None or token != self.token:
            raise ValueError('Foreign harmless probe process token.')

    def _live_namespace(self):
        if self.process.poll() is not None or self.pidfd is None or _pidfd_exited(self.pidfd):
            raise RuntimeError('Owned harmless probe exited before startup release.')
        current = os.readlink('ns/mnt', dir_fd=self.proc_fd)
        if current != self.namespace or _pidfd_exited(self.pidfd):
            raise ValueError('Owned harmless probe mount namespace changed.')
        return current

    def observe(self, token, plan):
        self._owned(token)
        if plan != self.plan or self.observation_id is not None or self.release_attempted:
            raise ValueError('Harmless boundary observation is unavailable.')
        info = _read_setup(self.info_fd, self.setup_deadline, line=False)
        if (type(info) is not dict or set(info) != {'child-pid', 'mnt-namespace', 'pid-namespace', 'net-namespace'}
                or any(type(value) is not int or value <= 1 for value in info.values())):
            raise ValueError('Invalid Bubblewrap child identity.')
        self._adopt_probe(info)
        try:
            report = _read_setup(self.process.stdout.fileno(), self.setup_deadline, line=True)
        except TimeoutError:
            if self.challenge is not None:
                self.record('harmless_setup_deadline', {
                    'probe_pid': self.probe_pid,
                    'deadline': self.setup_deadline,
                    'expired_at': time.monotonic(),
                })
            raise
        if type(report) is not dict or report.get('namespace') != self._live_namespace():
            raise ValueError('Invalid harmless probe path report.')
        if (set(report) == {'namespace', 'error'} and type(report['error']) is str
                and 1 <= len(report['error']) <= 384):
            raise ValueError(f'Harmless path observation refused: {report["error"]}')
        expected = {'namespace', 'artifacts'}
        if self.challenge is not None:
            expected.add('containment')
            if self.challenge.scenario == 'resource-limits':
                expected.add('limits')
            if self.challenge.scenario in DESCENDANT_SCENARIOS:
                expected.add('descendant_local_pid')
        if (set(report) != expected
                or type(report['artifacts']) is not list or len(report['artifacts']) != 2):
            raise ValueError('Invalid harmless probe path report.')
        if self.challenge is not None:
            try:
                check_containment(report['containment'])
            except ValueError:
                self.record('harmless_containment_rejected', {
                    'process_token': token, 'namespace': self.namespace,
                    'checks': report['containment'],
                })
                raise
            if 'descendant_local_pid' in report:
                self._adopt_descendant(report['descendant_local_pid'])
            self._observe_credentials(token)
            if 'limits' in report:
                self._observe_limits(token, report['limits'])
        self.paths = tuple(WorkerPathObservation(**row) for row in report['artifacts'])
        self.observation_id = digest({'process_token': token, 'namespace': self.namespace,
                                      'report': report, 'staging': self.mounts.staging.sha256})
        if self.challenge is not None:
            self.record('harmless_containment_verified', {
                'process_token': token, 'observation_id': self.observation_id,
                'namespace': self.namespace, 'checks': report['containment'],
                'descendant_host_pid': self.descendant_pid,
            })
        return BoundaryObservation(token, self.observation_id, time.monotonic(),
                                   tuple(plan.requirements().items()), True, self.namespace)

    def _observe_credentials(self, token):
        fd = os.open('status', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self.proc_fd)
        with os.fdopen(fd, 'rb') as status:
            actual = parse_proc_status(status.read(MAX_STATUS_BYTES + 1))
        self._live_namespace()
        self.record('harmless_effective_credentials', {
            'process_token': token, 'host_controller_uid': os.geteuid(), 'host_controller_gid': os.getegid(),
            'workload': asdict(actual), 'production_qualification': False,
        })
        if self.challenge.scenario == 'credential-check':
            require_distinct_host_workload(actual, os.geteuid(), os.getegid())
            raise ValueError('Fixture has no production credential authority or release peer.')

    def _observe_limits(self, token, report):
        memory = self.plan.requirements()['memory_bytes']
        storage = self.plan.requirements()['storage_bytes']
        expected = {
            'address_space_soft_bytes': memory, 'address_space_hard_bytes': memory,
            'address_space_overlimit_errno': errno.ENOMEM,
            'save_capacity_bytes': storage, 'save_available_before_bytes': storage,
            'save_allocated_file_bytes': [storage // 2, storage // 2], 'save_available_at_limit_bytes': 0,
            'save_overlimit_errno': errno.ENOSPC, 'save_available_after_bytes': storage,
            'save_probe_files_removed': True,
        }
        if (type(report) is not dict or set(report) != set(expected)
                or any(type(report[key]) is not type(value) or report[key] != value
                       for key, value in expected.items())):
            raise ValueError('Harmless resource measurements did not match the planned limits.')
        observed = resource.prlimit(self.probe_pid, resource.RLIMIT_AS)
        self._live_namespace()
        if observed != (memory, memory):
            raise ValueError('Harmless probe effective address-space limit disagrees.')
        self.record('harmless_resource_limits_verified', {
            'process_token': token, 'measurements': report, 'parent_address_space_bytes': list(observed),
            'memory_scope': 'one-process-address-space', 'storage_scope': 'one-private-save-tmpfs',
        })

    def _adopt_descendant(self, local_pid):
        if type(local_pid) is not int or local_pid <= 1:
            raise ValueError('Invalid harmless descendant identity.')
        children_fd = os.open(f'task/{self.probe_pid}/children', os.O_RDONLY | os.O_CLOEXEC,
                              dir_fd=self.proc_fd)
        with os.fdopen(children_fd, 'rb') as children:
            candidates = children.read(128).split()
        if len(candidates) != 1 or not candidates[0].isdigit():
            raise ValueError('Expected one owned harmless probe descendant.')
        pid = int(candidates[0])
        candidate = os.pidfd_open(pid)
        try:
            status_path = f'/proc/{pid}/status'
            with open(status_path, 'rb') as status:
                fields = dict(line.split(b':', 1) for line in status.read(8192).splitlines() if b':' in line)
            if (int(fields[b'PPid']) != self.probe_pid
                    or int(fields[b'NSpid'].split()[-1]) != local_pid
                    or os.readlink(f'/proc/{pid}/ns/pid') != os.readlink('ns/pid', dir_fd=self.proc_fd)
                    or _pidfd_exited(candidate) or _pidfd_exited(self.pidfd)):
                raise ValueError('Harmless descendant is outside the owned PID namespace.')
        except BaseException:
            os.close(candidate)
            raise
        self.descendant_pidfd = candidate
        self.descendant_pid = pid

    def _adopt_probe(self, info):
        pid = info['child-pid']
        candidate = os.pidfd_open(pid)
        try:
            self.proc_fd = os.open(f'/proc/{pid}', os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            status_fd = os.open('status', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self.proc_fd)
            with os.fdopen(status_fd, 'rb') as status:
                fields = dict(line.split(b':', 1) for line in status.read(8192).splitlines() if b':' in line)
            if int(fields[b'PPid']) != self.process.pid or int(fields[b'Pid']) != pid:
                raise ValueError('Bubblewrap probe is outside the owned monitor.')
            for kind in ('mnt', 'pid', 'net'):
                kernel = os.readlink(f'ns/{kind}', dir_fd=self.proc_fd)
                if (kernel != f'{kind}:[{info[kind + "-namespace"]}]'
                        or kernel == os.readlink(f'/proc/self/ns/{kind}')):
                    raise ValueError(f'Harmless probe {kind} namespace did not match its isolated identity.')
            if _pidfd_exited(candidate) or self.process.poll() is not None:
                raise ValueError('Bubblewrap probe left the owned monitor during verification.')
        except BaseException:
            os.close(candidate)
            raise
        self.pidfd = candidate
        self.probe_pid = pid
        self.namespace = f'mnt:[{info["mnt-namespace"]}]'

    def observe_worker_paths(self, token, observation_id, plan, staging_sha256):
        self._owned(token)
        if (self.paths is None or observation_id != self.observation_id or plan != self.plan
                or staging_sha256 != self.mounts.staging.sha256 or self.release_attempted or self.killed):
            raise ValueError('Foreign or expired harmless probe path report.')
        return WorkerPathStartupObservation(
            token, observation_id, plan.sha256, staging_sha256, self._live_namespace(),
            time.monotonic(), True, self.paths,
        )

    def _write(self, raw):
        if len(raw) > 4096 or os.write(self.process.stdin.fileno(), raw) != len(raw):
            raise OSError('Incomplete harmless probe control write.')

    def release(self, token, plan_digest, observation_id):
        self._owned(token)
        if (self.release_attempted or self.killed or plan_digest != self.plan.sha256
                or not self.observation_id or observation_id != self.observation_id):
            raise ValueError('Harmless probe release is unavailable.')
        self.release_attempted = True
        self._live_namespace()
        self._write(RELEASE)
        self.release_written = True

    def send(self, token, raw):
        self._owned(token)
        if self.worker_lifecycle:
            if not self.release_written or self.killed or self.control_messages >= 3:
                raise ValueError('Harmless worker control is unavailable.')
            self._write(raw)
            self.control_messages += 1
            if self.control_messages == 1:
                self.configure_written = True
                self.configured_at = time.monotonic()
            elif self.control_messages == 3:
                self.process.stdin.close()
            return
        if not self.release_written or self.configure_written or self.killed:
            raise ValueError('Harmless probe only accepts one CONFIGURE after release.')
        self._write(raw)
        self.configure_written = True
        self.configured_at = time.monotonic()
        self.process.stdin.close()

    def _terminate(self):
        self.killed = True
        if self.pidfd is not None:
            if not _pidfd_exited(self.pidfd):
                try:
                    signal.pidfd_send_signal(self.pidfd, signal.SIGKILL)
                except ProcessLookupError:
                    if not _pidfd_exited(self.pidfd):
                        raise
        elif self.process is not None and self.process.poll() is None:
            # The fixed Bubblewrap child is tied to the monitor's lifetime.
            self.process.kill()

    def kill(self, token):
        self._owned(token)
        self._terminate()

    def poll_exit(self, token):
        self._owned(token)
        return self.process.poll()

    def reaped(self, token):
        return (self.poll_exit(token) is not None and self.pidfd is not None
                and _pidfd_exited(self.pidfd)
                and (self.descendant_pidfd is None or _pidfd_exited(self.descendant_pidfd)))

    def _expire_workload(self, supervisor, now):
        if self.challenge is None or self.killed or self.configured_at is None:
            return
        deadline = self.configured_at + WORKLOAD_SECONDS
        if now >= deadline:
            supervisor.fail('Harmless containment workload deadline.')
            self.record('harmless_workload_deadline', {
                'configured_at': self.configured_at, 'deadline': deadline, 'expired_at': now,
            })

    def drain(self, supervisor, deadline):
        if self.process is None or supervisor.done:
            return
        streams = {self.process.stdout.fileno(): 'stdout', self.process.stderr.fileno(): 'stderr'}
        poll = select.poll()
        for fd in streams:
            poll.register(fd, select.POLLIN)
        received = 0
        while not supervisor.done and time.monotonic() < deadline:
            self._expire_workload(supervisor, time.monotonic())
            ready = poll.poll(25)
            now = time.monotonic()
            if now >= deadline:
                break
            self._expire_workload(supervisor, now)
            for fd, _ in ready:
                raw = os.read(fd, 4096)
                stream = streams[fd]
                if not raw:
                    poll.unregister(fd)
                    (supervisor.output_eof if stream == 'stdout' else supervisor.stderr_eof)()
                    continue
                received += len(raw)
                if received > _STREAM_CAP:
                    raise ValueError('Harmless probe output exceeded its capture limit.')
                if stream == 'stderr':
                    supervisor.stderr(raw)
                    if not supervisor.primary:
                        supervisor.fail('Harmless probe produced stderr.')
                elif self.release_written:
                    supervisor.receive(raw)
                else:
                    supervisor.record('harmless_unreleased_stdout', {'bytes_hex': raw.hex()})
                    if not supervisor.primary:
                        supervisor.fail('Unexpected harmless probe output before release.')
            if self.worker_lifecycle and supervisor.state == 'RUNNING':
                supervisor.stop()
            supervisor.poll()
        if not supervisor.done:
            raise TimeoutError('Harmless probe collection deadline.')

    def close(self):
        errors = []
        if self.process is not None:
            if self.process.poll() is None:
                try:
                    self._terminate()
                except OSError as exc:
                    errors.append(f'termination: {exc}')
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    errors.append('Harmless monitor did not reap within the cleanup deadline.')
                    try:
                        self.process.kill()
                        self.process.wait(timeout=1)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        errors.append(f'monitor cleanup: {exc}')
            for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                try:
                    stream.close()
                except OSError as exc:
                    errors.append(f'pipe close: {exc}')
        if self.pidfd is not None:
            self.probe_exited = _pidfd_exited(self.pidfd)
            if not self.probe_exited:
                errors.append('Harmless probe exit not observed.')
        if self.descendant_pidfd is not None:
            self.descendant_exited = _pidfd_exited(self.descendant_pidfd)
            if not self.descendant_exited:
                errors.append('Harmless descendant exit not observed.')
        for fd in (self.descendant_pidfd, self.pidfd, self.proc_fd, self.info_fd):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError as exc:
                    errors.append(f'cleanup descriptor close: {exc}')
        return tuple(errors)


def run_harmless_startup(plan: LaunchPlan, *, core_file: str, edition_file: str) -> HarmlessStartupResult:
    """Exercise one startup and teardown with exact inert fixture bytes."""
    return _run_harmless_probe(plan, core_file=core_file, edition_file=edition_file)


def run_harmless_worker_startup(plan: LaunchPlan, *, core_file: str, edition_file: str) -> HarmlessStartupResult:
    """Launch the shared D1 worker through the fixture's real startup gate."""
    return _run_harmless_probe(plan, core_file=core_file, edition_file=edition_file, worker_lifecycle=True)


def _run_harmless_probe(plan, *, core_file, edition_file, challenge=None, worker_lifecycle=False):
    if type(plan) is not LaunchPlan:
        raise ValueError('Exact D1 launch plan required.')
    plan.validate()
    if ((plan.request.core_sha256, plan.request.content_sha256)
            != (sha256(CORE_FIXTURE).hexdigest(), sha256(CONTENT_FIXTURE).hexdigest())):
        raise ValueError('Only inert D1 probe artifacts are allowed.')
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise RuntimeError('D1 harmless startup requires unprivileged Linux.')
    info = os.stat(_BWRAP)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
            or info.st_mode & (stat.S_ISUID | stat.S_ISGID | stat.S_IWGRP | stat.S_IWOTH)):
        raise RuntimeError('D1 requires the unprivileged system Bubblewrap.')

    with worker_artifact_mounts(plan, core_file=core_file, edition_file=edition_file) as mounts:
        authority = _HarmlessAuthority(plan, mounts, challenge, worker_lifecycle=worker_lifecycle)
        evidence = _MemoryEvidence()
        supervisor = WorkerPathSupervisor(
            plan, authority, evidence, time.monotonic, staging=mounts.staging,
            observe_worker_paths=authority.observe_worker_paths,
        )
        authority.record = supervisor.record
        deadline = time.monotonic() + 8
        scope = {'boundary_properties': 'fixture-only', 'operational_qualification': False}
        if worker_lifecycle:
            scope['workload'] = 'd1-worker-headless'
        if challenge is not None:
            scope['containment_scenario'] = challenge.scenario
            scope['setup_seconds'] = SETUP_SECONDS
            scope['workload_seconds'] = WORKLOAD_SECONDS
        supervisor.record('harmless_startup_scope', scope)
        watchdog = watchdog_error = None
        try:
            with ExitStack() as helpers:
                supervisor.begin()
                observer = None
                if challenge is not None and challenge.scenario in WATCHDOG_SCENARIOS:
                    if authority.pidfd is None or not authority.configure_written:
                        raise ValueError('No released owned fixture to supervise with the watchdog.')
                    from .harmless_watchdog import arm_fixture_watchdog
                    observer = helpers.enter_context(arm_fixture_watchdog(
                        authority.pidfd, run_id=plan.request.run_id, scenario=challenge.scenario,
                    ))
                authority.drain(supervisor, deadline)
                if observer is not None:
                    watchdog = observer.collect()
        except Exception as exc:
            if supervisor.done:
                watchdog_error = f'Harmless watchdog evidence or cleanup failed: {exc}'
            else:
                supervisor.fail(f'harmless probe collection: {exc}')
        finally:
            cleanup = authority.close()
        if not supervisor.done:
            supervisor.evidence_errors.append('Harmless startup final evidence incomplete.')
            supervisor._finalize()
        exit_code = None if authority.process is None else authority.process.returncode
        return HarmlessStartupResult(authority.probe_pid, authority.namespace, authority.release_written,
                                     authority.configure_written, authority.probe_exited, exit_code,
                                     supervisor.final_record, tuple(evidence.records), cleanup,
                                     authority.descendant_pid, authority.descendant_exited, watchdog, watchdog_error)


@dataclass(frozen=True)
class HarmlessContainmentResult:
    scenario: str
    startup: HarmlessStartupResult
    elapsed_seconds: float
    host_canary_unchanged: bool
    host_listener_reachable_before: bool
    host_listener_reachable_after: bool


def _host_loopback_control(listener):
    # The positive control reaches only the listener created for this run.
    token = os.urandom(16)
    try:
        with socket.create_connection(listener.getsockname(), timeout=1) as client:
            client.sendall(token)
            peer, _ = listener.accept()
            with peer:
                peer.settimeout(1)
                return peer.recv(len(token), socket.MSG_WAITALL) == token
    except OSError:
        return False


def run_harmless_containment(plan: LaunchPlan, *, core_file: str, edition_file: str,
                             scenario: str = 'complete') -> HarmlessContainmentResult:
    """Exercise containment of one fixed probe against disposable host controls."""
    if type(scenario) is not str or scenario not in SCENARIOS:
        raise ValueError('Unknown harmless containment scenario.')
    started = time.monotonic()
    with (
        tempfile.TemporaryDirectory(prefix='retrovault-d1-containment-', dir='/tmp') as root,
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener,
    ):
        canary = Path(root) / 'host-only'
        before = os.urandom(32)
        canary.write_bytes(before)
        listener.bind(('127.0.0.1', 0))
        listener.listen(2)
        listener.settimeout(1)
        reachable_before = _host_loopback_control(listener)
        if not reachable_before:
            raise RuntimeError('Host loopback control failed before containment run.')
        challenge = ContainmentChallenge(str(canary), listener.getsockname()[1], os.getpid(), scenario)
        challenge.validate()
        startup = _run_harmless_probe(plan, core_file=core_file, edition_file=edition_file,
                                      challenge=challenge)
        try:
            with canary.open('rb') as check:
                unchanged = check.read(len(before) + 1) == before
        except OSError:
            unchanged = False
        reachable_after = _host_loopback_control(listener)
        elapsed = time.monotonic() - started
        return HarmlessContainmentResult(scenario, startup, elapsed,
                                         unchanged, reachable_before, reachable_after)
