"""Read-only host observations for the manager-owned D1 workload."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import errno
import os
import re
import stat
import time

from .models import Limits


HOST_MOUNT = '/sys/fs/cgroup'
TASK_LIMIT = 32
MANAGED_SLICE = 'system-rvquald1workload.slice'
MANAGED_SLICE_GROUP = f'/system.slice/{MANAGED_SLICE}'
MANAGED_SERVICE = 'rvqual-workload-d1-managed.service'
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
_MAX_FILE = 8192
_MAX_MOUNTINFO = 1024 * 1024
_MAX_ENTRIES = 4096
_MAX_DEPTH = 4
_MAX_PIDS = 128
_MAX_UINT = 2**64 - 1
_NAME = r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}'


class CgroupEvidenceError(ValueError):
    """The expected cgroup or a consistent observation was unavailable."""


class CgroupSampleChanged(CgroupEvidenceError):
    """A second bounded sample is needed during a membership transition."""


@dataclass(frozen=True)
class CgroupObservation:
    control_group: str
    device: int
    inode: int
    kernel_mount: bool
    sample_started_ns: int
    sample_finished_ns: int
    memory_max: int | None
    memory_swap_max: int | None
    pids_max: int | None
    cpu_quota: int | None
    cpu_period: int
    cpu_max_burst: int
    limits_match: bool
    populated: bool
    empty: bool
    tasks: int
    processes: tuple[int, ...]
    members: tuple[tuple[str, tuple[int, ...]], ...]
    memory_current: int
    memory_peak: int
    memory_events: tuple[tuple[str, int], ...]
    pids_events: tuple[tuple[str, int], ...]
    cpu_stat: tuple[tuple[str, int], ...]


def _identity(info):
    return info.st_dev, info.st_ino


def _read_bounded(stream, maximum):
    data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise CgroupEvidenceError('Cgroup observation exceeded a read bound.')
    return data


def _mount_id(fd):
    with open('/proc/self/fdinfo/' + str(fd), 'rb') as stream:
        fields = _read_bounded(stream, _MAX_FILE).splitlines()
    identifiers = [field[7:].strip() for field in fields if field.startswith(b'mnt_id:')]
    if len(identifiers) != 1:
        raise CgroupEvidenceError('Cgroup mount identity is unavailable.')
    return _uint(identifiers[0])


def _host_cgroup_mount(fd):
    identifier = _mount_id(fd)
    with open('/proc/self/mountinfo', 'rb') as stream:
        for line in _read_bounded(stream, _MAX_MOUNTINFO).splitlines():
            head, separator, tail = line.partition(b' - ')
            prefix, suffix = head.split(), tail.split()
            if prefix and prefix[0] == str(identifier).encode('ascii'):
                if (separator and len(prefix) >= 6 and len(suffix) >= 3
                        and prefix[3:5] == [b'/', os.fsencode(HOST_MOUNT)]
                        and suffix[0] == b'cgroup2'):
                    if {b'memory_localevents', b'pids_localevents'} & set(suffix[2].split(b',')):
                        raise CgroupEvidenceError('Controller events are restricted to local cgroups.')
                    return identifier
                break
    raise CgroupEvidenceError('The observer requires the host cgroup-v2 mount.')


def _read_cgroup_file(fd, name):
    with ExitStack() as handles:
        file_fd = os.open(name, _FILE_FLAGS, dir_fd=fd)
        handles.callback(os.close, file_fd)
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise CgroupEvidenceError(f'{name} is not a regular cgroup file.')
        stream = handles.enter_context(os.fdopen(file_fd, 'rb', closefd=False))
        return _read_bounded(stream, _MAX_FILE)


def _uint(token):
    if not token.isdigit() or len(token) > 20 or int(token) > _MAX_UINT:
        raise CgroupEvidenceError('Malformed cgroup counter.')
    return int(token)


def _limit(token):
    return None if token == b'max' else _uint(token)


def _counters(fd, name, required):
    counters = {}
    for line in _read_cgroup_file(fd, name).splitlines():
        fields = line.split()
        if len(fields) != 2 or not re.fullmatch(rb'[a-zA-Z0-9_.-]{1,64}', fields[0]):
            raise CgroupEvidenceError(f'Malformed {name} counters.')
        field, value = fields
        if field in counters:
            raise CgroupEvidenceError(f'Repeated {name} counter.')
        counters[field] = _uint(value)
    if not required <= counters.keys():
        raise CgroupEvidenceError(f'Required {name} counters are missing.')
    return counters


def _counter_pairs(values):
    return tuple((key.decode('ascii'), value) for key, value in sorted(values.items()))


def _limits(fd):
    cpu = _read_cgroup_file(fd, 'cpu.max').split()
    if len(cpu) != 2:
        raise CgroupEvidenceError('Malformed cpu.max.')
    quota, period = _limit(cpu[0]), _uint(cpu[1])
    if not 1000 <= period <= 1_000_000 or (quota is not None and quota < 1000):
        raise CgroupEvidenceError('Invalid CPU bandwidth settings.')
    return (
        _limit(_read_cgroup_file(fd, 'memory.max').strip()),
        _limit(_read_cgroup_file(fd, 'memory.swap.max').strip()),
        _limit(_read_cgroup_file(fd, 'pids.max').strip()),
        quota,
        period,
        _uint(_read_cgroup_file(fd, 'cpu.max.burst').strip()),
    )


def _population(fd):
    populated = _counters(fd, 'cgroup.events', {b'populated'})[b'populated']
    tasks = _uint(_read_cgroup_file(fd, 'pids.current').strip())
    if populated not in (0, 1):
        raise CgroupEvidenceError('Invalid cgroup population indicator.')
    return bool(populated), tasks


def _members(root_fd, device, mount_id, *, service_leaf=None):
    members = []
    all_pids = set()
    entry_count = 0

    def visit(fd, path, depth):
        nonlocal entry_count
        if (depth > _MAX_DEPTH or os.fstat(fd).st_dev != device
                or mount_id is not None and _mount_id(fd) != mount_id):
            raise CgroupEvidenceError('Unexpected mount or nesting in the workload tree.')
        if _read_cgroup_file(fd, 'cgroup.type').strip() != b'domain':
            raise CgroupEvidenceError('Workload observation requires domain cgroups.')
        local = []
        for line in _read_cgroup_file(fd, 'cgroup.procs').splitlines():
            pid = _uint(line)
            if not 0 < pid < 2**31 or pid in all_pids or len(all_pids) >= _MAX_PIDS:
                raise CgroupEvidenceError('Unexpected or repeated workload process identifier.')
            all_pids.add(pid)
            local.append(pid)
        if service_leaf is not None and path == '.' and local:
            raise CgroupEvidenceError('A process is outside the pinned service leaf.')
        members.append((path, tuple(sorted(local))))

        with os.scandir(fd) as entries:
            for entry in entries:
                entry_count += 1
                if entry_count > _MAX_ENTRIES:
                    raise CgroupEvidenceError('Workload cgroup inventory exceeded its entry bound.')
                if entry.is_symlink():
                    raise CgroupEvidenceError('Unexpected symlink in the workload cgroup.')
                if entry.is_dir(follow_symlinks=False):
                    if not re.fullmatch(_NAME, entry.name):
                        raise CgroupEvidenceError('Unexpected workload cgroup name.')
                    if service_leaf is not None and (depth != 0 or entry.name != service_leaf[0]):
                        raise CgroupEvidenceError('A foreign cgroup is inside the retained slice.')
                    name = entry.name
                    try:
                        with ExitStack() as handles:
                            child = os.open(name, _DIR_FLAGS, dir_fd=fd)
                            handles.callback(os.close, child)
                            if service_leaf is not None and _identity(os.fstat(child)) != service_leaf[1]:
                                raise CgroupEvidenceError('The managed service leaf was replaced.')
                            visit(child, name if path == '.' else path + '/' + name, depth + 1)
                            if (service_leaf is not None
                                    and _identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) != service_leaf[1]):
                                raise CgroupEvidenceError('The managed service leaf was replaced.')
                    except OSError as exc:
                        if service_leaf is not None and exc.errno in (errno.ENOENT, errno.ENODEV, errno.ESTALE):
                            try:
                                os.stat(name, dir_fd=fd, follow_symlinks=False)
                            except FileNotFoundError:
                                raise CgroupSampleChanged('The pinned service leaf disappeared during a slice sample.') from exc
                        raise

    visit(root_fd, '.', 0)
    return tuple(sorted(members)), tuple(sorted(all_pids))


class _WorkloadCgroup:
    def __init__(self, path, root_fd, slice_name, parent_fd, name, fd, mount_id, handles, *, retained=False):
        self._path = path
        self._root_fd = root_fd
        self._slice_name = slice_name
        self._parent_fd = parent_fd
        self._parent_identity = _identity(os.fstat(parent_fd))
        self._name = name
        self._fd = fd
        self._mount_id = mount_id
        self._identity = _identity(os.fstat(fd))
        self._handles = handles
        self._retained = retained
        self._service_leaf = None

    @property
    def binding(self):
        return {'control_group': self._path, 'device': self._identity[0],
                'inode': self._identity[1], 'mount_id': self._mount_id}

    def _require_identity(self):
        parent = os.stat(self._slice_name, dir_fd=self._root_fd, follow_symlinks=False)
        current = os.stat(self._name, dir_fd=self._parent_fd, follow_symlinks=False)
        if (not stat.S_ISDIR(parent.st_mode) or _identity(parent) != self._parent_identity
                or not stat.S_ISDIR(current.st_mode) or _identity(current) != self._identity):
            raise CgroupEvidenceError('The workload cgroup identity changed.')

    def pin_service_leaf(self, name):
        """Bind the only service leaf allowed within the retained slice."""
        if not self._retained or self._fd is None or self._service_leaf is not None or name != MANAGED_SERVICE:
            raise CgroupEvidenceError('Invalid managed workload service binding.')
        self._require_identity()
        with ExitStack() as handles:
            fd = os.open(name, _DIR_FLAGS, dir_fd=self._fd)
            handles.callback(os.close, fd)
            identity = _identity(os.fstat(fd))
            if (identity[0] != self._identity[0]
                    or (self._mount_id is not None and _mount_id(fd) != self._mount_id)
                    or _identity(os.stat(name, dir_fd=self._fd, follow_symlinks=False)) != identity):
                raise CgroupEvidenceError('The managed service leaf identity changed.')
            self._require_identity()
            self._handles.enter_context(handles.pop_all())
        self._service_leaf = name, identity
        return {'control_group': f'{self._path}/{name}', 'device': identity[0],
                'inode': identity[1], 'mount_id': self._mount_id}

    def observe(self):
        """Collect a stable bracketed sample. The caller owns checks against expected PIDs."""
        if self._fd is None:
            raise CgroupEvidenceError('The workload cgroup observer is closed.')
        if self._retained and self._service_leaf is None:
            raise CgroupEvidenceError('The retained slice has no pinned service leaf.')
        fd = self._fd
        device, inode = self._identity
        started = time.monotonic_ns()
        try:
            self._require_identity()
            populated, tasks = _population(fd)
            limits = _limits(fd)
            members, processes = _members(fd, device, self._mount_id, service_leaf=self._service_leaf)
            memory = _uint(_read_cgroup_file(fd, 'memory.current').strip())
            peak = _uint(_read_cgroup_file(fd, 'memory.peak').strip())
            memory_events = _counters(fd, 'memory.events', {b'max', b'oom', b'oom_kill'})
            pids_events = _counters(fd, 'pids.events', {b'max'})
            cpu_stat = _counters(fd, 'cpu.stat', {b'usage_usec', b'nr_periods', b'nr_throttled'})
            if ((members, processes) != _members(fd, device, self._mount_id, service_leaf=self._service_leaf)
                    or (populated, tasks) != _population(fd) or limits != _limits(fd)
                    or populated != bool(processes)
                    or len(processes) > tasks):
                raise CgroupSampleChanged('Workload cgroup changed or produced conflicting evidence.')
            self._require_identity()
        except OSError as exc:
            raise CgroupEvidenceError(
                f'Workload cgroup evidence became unavailable (errno {exc.errno}): {exc.strerror}.'
            ) from exc

        memory_max, swap_max, pids_max, quota, period, burst = limits
        return CgroupObservation(
            self._path, device, inode, self._mount_id is not None,
            started, time.monotonic_ns(),
            memory_max, swap_max, pids_max, quota, period, burst,
            limits == (Limits().memory_bytes, 0, TASK_LIMIT, period, period, 0),
            populated, not populated and tasks == 0, tasks, processes, members, memory, peak,
            _counter_pairs(memory_events), _counter_pairs(pids_events), _counter_pairs(cpu_stat),
        )


def open_workload_cgroup(control_group, *, mount_root=HOST_MOUNT, slice_name='system.slice'):
    """Pin the cgroup for an exact system-manager ControlGroup value.

    A disposable alternate mount root supplies fixture observations only.
    A disappeared cgroup cannot establish that its process tree emptied.
    """
    if (type(slice_name) is not str or not re.fullmatch(_NAME + r'\.slice', slice_name)
            or type(control_group) is not str):
        raise CgroupEvidenceError('Invalid system-manager cgroup path.')
    prefix = '/' + slice_name + '/'
    name = control_group.removeprefix(prefix)
    if not control_group.startswith(prefix) or not re.fullmatch(_NAME + r'\.service', name):
        raise CgroupEvidenceError('Workload cgroup requires one exact service under its approved slice.')
    return _open_cgroup(control_group, mount_root, slice_name, name)


def open_managed_workload_slice(control_group, *, mount_root=HOST_MOUNT):
    """Pin the retained boundary without trusting an arbitrary slice path."""
    if control_group != MANAGED_SLICE_GROUP:
        raise CgroupEvidenceError('Invalid retained workload slice path.')
    return _open_cgroup(control_group, mount_root, 'system.slice', MANAGED_SLICE, retained=True)


@contextmanager
def _open_cgroup(control_group, mount_root, slice_name, name, *, retained=False):
    absolute = os.fspath(mount_root)
    if not isinstance(absolute, str) or not absolute.startswith('/'):
        raise CgroupEvidenceError('Invalid cgroup mount root.')
    components = absolute[1:].split('/')
    if any(part in ('', '.', '..') or '\0' in part for part in components):
        raise CgroupEvidenceError('Cgroup mount root requires a direct absolute path.')

    with ExitStack() as handles:
        try:
            root = os.open('/', _DIR_FLAGS)
            handles.callback(os.close, root)
            for component in components:
                root = os.open(component, _DIR_FLAGS, dir_fd=root)
                handles.callback(os.close, root)
            mount_id = _host_cgroup_mount(root) if absolute == HOST_MOUNT else None
            parent = os.open(slice_name, _DIR_FLAGS, dir_fd=root)
            handles.callback(os.close, parent)
            fd = os.open(name, _DIR_FLAGS, dir_fd=parent)
            handles.callback(os.close, fd)
            if mount_id is not None and (_mount_id(parent) != mount_id or _mount_id(fd) != mount_id):
                raise CgroupEvidenceError('Workload cgroup crossed the host mount boundary.')
            observer = _WorkloadCgroup(
                control_group, root, slice_name, parent, name, fd, mount_id, handles, retained=retained
            )
        except OSError as exc:
            raise CgroupEvidenceError('Cannot open the expected workload cgroup.') from exc
        try:
            yield observer
        finally:
            observer._fd = None
