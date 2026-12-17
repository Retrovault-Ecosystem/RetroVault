"""Single-use, unprivileged desktop units. No host display, network or user files in the worker."""
from dataclasses import asdict, dataclass
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import select
import stat
import subprocess
import time
from threading import Thread
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

from .desktop_wire import Wire, write_all
from .library_admission import canonical, encode_context, identifier
from .library_stream import remaining
from .models import Limits


PYTHON = '/usr/bin/python3.14'
SYSTEMCTL = '/usr/bin/systemctl'
SYSTEMD = '/usr/bin/systemd-run'
BWRAP = '/usr/bin/bwrap'
# Only interactive play is open-ended. The no-load check keeps its existing
# hard service limit in addition to its short startup and teardown deadlines.
_RUNTIME_MAX = {'play': 'infinity', 'check': '4h 30s'}
_TOOLS = (PYTHON, SYSTEMCTL, SYSTEMD, BWRAP)
_ROOT = Path(__file__).parent
# Worker archive has no App, installer, tests, user config, GUI or launch controls.
_MODULES = ('__init__ abi audio cleanup_diagnostics core core_acquisition core_profiles desktop_entry desktop_wire desktop_worker '
            'environment gameplay_trace input launch_boundary library_admission library_stream library_supervisor '
            'models pcm_resample profiled_protocol profiled_request protocol save_limits socket_io video '
            'worker_clock worker_persistence worker_save_transport').split()
_ENTRY = 'import sys;sys.path.insert(0,"/d1/worker.zip");from services.libretro_runtime.desktop_entry import main;main()'
# The parent passes only fixed data destinations and digests. No user file paths,
# executable names or shell text come from the cartridge or the UI.
_BOOTSTRAP = """
import fcntl, hashlib, json, os, sys, time
deadline = int(sys.argv[1])
a = json.loads(sys.argv[2])
spec = json.loads(sys.argv[3])
for dest, size, expected in spec:
    fd = os.memfd_create('d1', os.MFD_ALLOW_SEALING)
    h = hashlib.sha256()
    while size > 0:
        if time.monotonic_ns() >= deadline:
            raise TimeoutError('Service transfer expired')
        block = os.read(0, min(65536, size))
        if not block or os.write(fd, block) != len(block):
            raise OSError('Service transfer incomplete')
        h.update(block)
        size -= len(block)
    if h.hexdigest() != expected:
        raise ValueError('Service transfer differs')
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW |
                fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
    os.lseek(fd, 0, os.SEEK_SET)
    os.set_inheritable(fd, True)
    a.extend(['--ro-bind-data', str(fd), dest])
a.extend(['--remount-ro', '/', '--', *sys.argv[4:]])
os.execv(a[0], a)
"""


def environment():
    uid = os.geteuid()
    if not uid or os.getuid() != uid:
        raise PermissionError('A normal desktop account is required.')
    runtime = Path('/run/user') / str(uid)
    info = runtime.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077
            or not stat.S_ISSOCK((runtime/'systemd/private').lstat().st_mode)):
        raise PermissionError('The user service manager is unavailable.')
    for item in _TOOLS:
        file = Path(item).stat()
        if file.st_uid != 0 or not stat.S_ISREG(file.st_mode) or file.st_mode & 0o022:
            raise PermissionError('Untrusted desktop service tool.')
    return dict(XDG_RUNTIME_DIR=str(runtime), PATH='/usr/bin:/bin', LANG='C.UTF-8',
                DBUS_SESSION_BUS_ADDRESS='unix:path=' + str(runtime/'bus'))


def _runtime():
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as z:
        z.writestr(ZipInfo('services/__init__.py'), b'')
        for module in _MODULES:
            source = _ROOT/(module+'.py')
            if source.is_symlink():
                raise ValueError('Unexpected linked worker module')
            z.writestr(ZipInfo('services/libretro_runtime/' + source.name), source.read_bytes())
    return buffer.getvalue()


def _digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class TrialTicket:
    run_id: str
    boot: str
    candidate_sha256: str
    template_sha256: str
    runtime_sha256: str
    worker_source_sha256: str
    mode: str

    @property
    def sha256(self):
        return _digest(canonical(asdict(self)))


def unit_name(run):
    if not identifier(run):
        raise ValueError('Invalid desktop run identity')
    return f'retrovault-play-{run}.service'


def _systemctl(args, deadline):
    try:
        result = subprocess.run([SYSTEMCTL, '--user', *args], env=environment(), stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=min(2, remaining(deadline)))
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError('User service manager did not respond') from exc
    if result.returncode:
        raise RuntimeError('User service readback failed: ' + result.stderr[:400])
    return result.stdout


def _show(unit, deadline):
    keys = ('LoadState', 'ActiveState', 'ControlGroup', 'InvocationID', 'MainPID',
            'KillMode', 'RuntimeMaxUSec', 'NoNewPrivileges')
    rows = dict(line.split('=', 1) for line in _systemctl(
        ['show', unit, '--property=' + ','.join(keys)], deadline).splitlines())
    if rows.keys() != set(keys):
        raise ValueError('Incomplete service identity')
    return rows


def inactive(run, deadline):
    name = unit_name(run)
    row = _show(name, deadline)
    expected = Path('/sys/fs/cgroup/user.slice') / f'user-{os.getuid()}.slice' / (
        f'user@{os.getuid()}.service/app.slice') / name
    try:
        expected.stat()
    except FileNotFoundError:
        return (row['LoadState'] == 'not-found' and row['ActiveState'] == 'inactive'
                and row['ControlGroup'] == '' and row['MainPID'] == '0' and not row['InvocationID'])
    return False


def _sandbox():
    return [BWRAP, '--unshare-user', '--unshare-ipc', '--unshare-pid', '--unshare-net',
            '--unshare-uts', '--unshare-cgroup', '--disable-userns', '--new-session',
            '--die-with-parent', '--cap-drop', 'ALL', '--clearenv', '--ro-bind', '/usr/lib', '/usr/lib',
            '--ro-bind', PYTHON, PYTHON, '--symlink', 'usr/lib', '/lib',
            '--ro-bind', '/usr/lib64', '/usr/lib64', '--symlink', 'usr/lib64', '/lib64',
            '--proc', '/proc', '--remount-ro', '/proc', '--ro-bind', '/dev/null', '/dev/null',
            '--dir', '/d1/save', '--dir', '/d1/system']


def _inspect(unit, deadline, mode):
    row = _show(unit, deadline)
    uid = os.getuid()
    expected = f'/user.slice/user-{uid}.slice/user@{uid}.service/app.slice/{unit}'
    if (row['LoadState'] != 'loaded' or row['ActiveState'] != 'active' or row['ControlGroup'] != expected
            or row['KillMode'] != 'control-group' or row['NoNewPrivileges'] != 'yes'
            or row['RuntimeMaxUSec'] != _RUNTIME_MAX[mode] or not identifier(row['InvocationID'])):
        raise RuntimeError(f'Service did not enforce the desktop constraints: {row}')
    group = Path('/sys/fs/cgroup'+expected)
    for file, required in (('memory.max', str(Limits().memory_bytes)), ('memory.swap.max', '0'),
                           ('pids.max', '16'), ('cpu.max', '150000 100000')):
        if (group/file).read_text().strip() != required:
            raise RuntimeError('Service limit differs: ' + file)
    pids = {int(s) for s in (group/'cgroup.procs').read_text().split()}
    leader = int(row['MainPID'])
    if len(pids) != 3 or leader not in pids:
        raise RuntimeError('Unexpected service membership before admission')
    workers = []
    for pid in pids:
        proc = Path('/proc') / str(pid)
        info = dict(line.split(':', 1) for line in (proc/'status').read_text().splitlines())
        if (set(map(int, info['Uid'].split())) != {uid} or int(info['NoNewPrivs']) != 1
                or (pid != leader and int(info['PPid']) not in pids)):
            raise ValueError('Desktop process ownership differs')
        if info['Name'].strip() == 'python3.14':
            workers.append(pid)
            if (int(info['NSpid'].split()[-1]) != 2 or any(int(info[k],16) for k in
                    ('CapInh', 'CapPrm', 'CapEff', 'CapBnd', 'CapAmb'))):
                raise RuntimeError('Worker privilege check failed')
        elif info['Name'].strip() != 'bwrap':
            raise RuntimeError('Unexpected service process')
    if len(workers) != 1 or workers[0] == leader:
        raise RuntimeError('Cannot identify the admitted worker')
    return row['InvocationID'], workers[0]


class Sandbox:
    def __init__(self, template, core, content, *, check=False):
        self.template = template
        self.archive = _runtime()
        self.core = core
        self.content = content
        request = template.request
        if (request.core_sha256 != _digest(core) or request.content_sha256 != _digest(content)
                or len(core) != request.selected_core.size or len(content) != template.content_bytes):
            raise ValueError('Cartridge or core changed before service admission.')
        self.ticket = TrialTicket(uuid4().hex, Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                                  template.candidate_sha256, template.sha256, _digest(self.archive),
                                  _digest((_ROOT/'desktop_worker.py').read_bytes()), 'check' if check else 'play')
        self.unit = unit_name(self.ticket.run_id)
        self.plan = template.bind(run_id=self.ticket.run_id, runtime_tree_sha256=self.ticket.runtime_sha256,
                                  worker_source_sha256=self.ticket.worker_source_sha256,
                                  admission_receipt_sha256=self.ticket.sha256)
        self.proc = self.wire = self.invocation = self.worker_pid = self.pidfd = None
        self.stderr = bytearray()
        self.overflow = self.closed = False
        self._reader = self.diagnostic_error = None

    def _diagnostics(self):
        try:
            while block := self.proc.stderr.read(4096):
                room = 16384 - len(self.stderr)
                self.stderr.extend(block[:room])
                if len(block) > room:
                    self.overflow = True
        except OSError as exc:
            self.diagnostic_error = f'Desktop diagnostic capture failed: {exc}'
            self.proc.stderr.close()

    def start(self, deadline):
        if self.proc is not None or self.closed:
            raise RuntimeError('Single-use service already attempted')
        ticket = self.ticket
        context = encode_context(self.template, self.plan, startup_deadline_ns=deadline, now_ns=time.monotonic_ns())
        artifacts = [('/d1/worker.zip', self.archive), ('/d1/template', self.template.raw), ('/d1/context', context),
                     (self.plan.request.core_path, self.core), (self.plan.request.content_path, self.content)]
        metadata = [(path, len(data), _digest(data)) for path, data in artifacts]
        command = [SYSTEMD, '--user', '--pipe', '--wait', '--quiet', '--collect', '--expand-environment=no',
                   '--unit='+self.unit, '-p', 'RuntimeMaxSec='+_RUNTIME_MAX[ticket.mode], '-p', 'TimeoutStopSec=2',
                   '-p', 'MemoryMax=512M', '-p', 'MemorySwapMax=0', '-p', 'TasksMax=16', '-p', 'CPUQuota=150%',
                   '-p', 'KillMode=control-group', '-p', 'NoNewPrivileges=yes', '-p', 'UMask=0077',
                   '-p', 'LimitCORE=0', '--', PYTHON, '-I', '-B', '-S', '-c', _BOOTSTRAP,
                   str(deadline), canonical(_sandbox()).decode(), canonical(metadata).decode(),
                   PYTHON, '-I', '-B', '-S', '-c', _ENTRY, str(deadline), self.template.sha256,
                   self.plan.sha256, ticket.mode]
        self.proc = subprocess.Popen(command, cwd='/', env=environment(), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        reader = Thread(target=self._diagnostics, name='D1 diagnostics', daemon=True)
        reader.start()
        self._reader = reader
        self.wire = Wire(self.proc.stdout.fileno(), self.proc.stdin.fileno())
        for _, data in artifacts:
            write_all(self.wire.writer, data, deadline)
        self.archive = self.content = self.core = None
        if self.wire.receive(deadline) != ('HELD', {'plan': self.plan.sha256, 'mode': ticket.mode}, b''):
            raise ValueError('Sandbox refused held desktop plan')
        self.invocation, self.worker_pid = _inspect(self.unit, deadline, ticket.mode)
        self.pidfd = os.pidfd_open(self.worker_pid)
        self.confirm(deadline)

    def confirm(self, deadline):
        if (self.proc.poll() is not None or self.pidfd is None or select.select([self.pidfd], [], [], 0)[0]
                or _inspect(self.unit, deadline, self.ticket.mode) != (self.invocation, self.worker_pid)):
            raise RuntimeError('Desktop service changed before startup')

    def close(self, deadline, *, abort=False):
        if self.closed:
            return self.proc.returncode
        if self.proc is None:
            raise RuntimeError('Desktop service was not dispatched')
        self.proc.stdin.close()
        if self._reader is None:
            # No transfer can start before the diagnostic reader is running.
            self.proc.stderr.close()
        if abort and self.invocation and self.proc.poll() is None:
            row = _show(self.unit, deadline)
            if self.invocation and row['InvocationID'] == self.invocation and row['ActiveState'] == 'active':
                _systemctl(['stop', '--no-block', self.unit], deadline)
        try:
            status = self.proc.wait(timeout=remaining(deadline))
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError('Service exit is unconfirmed') from exc
        if self._reader is not None:
            self._reader.join(remaining(deadline))
            if self._reader.is_alive():
                raise TimeoutError('Diagnostic drain deadline')
        if self.pidfd is not None and not select.select([self.pidfd], [], [], 0)[0]:
            raise RuntimeError('Worker still alive')
        while not inactive(self.ticket.run_id, deadline):
            time.sleep(min(0.02, remaining(deadline)))
        self.proc.stdout.close()
        self.proc.stderr.close()
        if self.pidfd is not None:
            os.close(self.pidfd)
            self.pidfd = None
        self.closed = True
        return status

    def verify_no_load(self):
        deadline = time.monotonic_ns() + Limits().startup_seconds * 1_000_000_000
        if self.ticket.mode != 'check':
            raise ValueError('Check mode required')
        try:
            self.start(deadline)
            self.wire.send('CHECK', {}, deadline)
            if self.wire.receive(deadline) != ('CHECKED', {'plan':self.plan.sha256}, b''):
                raise ValueError('Service preflight response differs')
        finally:
            if self.proc is not None:
                self.close(time.monotonic_ns()+5_000_000_000)
        if self.proc.returncode or self.stderr or self.overflow or self.diagnostic_error:
            raise RuntimeError('Service preflight failed')
