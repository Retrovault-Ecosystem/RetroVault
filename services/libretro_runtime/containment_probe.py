"""Fixed containment checks for a disposable, harmless D1 workload."""

from dataclasses import dataclass
import errno
import os
import socket

from .launch_boundary import canonical


WATCHDOG_SCENARIOS = ('controller-death', 'heartbeat-expiry', 'watchdog-loss')
SCENARIOS = ('complete', 'setup-stall', 'workload-stall', 'credential-check', 'resource-limits',
             *WATCHDOG_SCENARIOS)
DESCENDANT_SCENARIOS = ('workload-stall', *WATCHDOG_SCENARIOS)
SETUP_SECONDS = 2.0
WORKLOAD_SECONDS = 2.0
_SAVE = '/d1/save/.harmless-containment'


@dataclass(frozen=True)
class ContainmentChallenge:
    host_canary: str
    host_port: int
    host_pid: int
    scenario: str

    def validate(self):
        if (not canonical(self.host_canary) or not self.host_canary.startswith('/tmp/')
                or type(self.host_port) is not int or not 1 <= self.host_port <= 65535
                or type(self.host_pid) is not int or self.host_pid <= 1
                or type(self.scenario) is not str or self.scenario not in SCENARIOS):
            raise ValueError('Invalid harmless containment challenge.')


def _missing(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    return False


def _descriptors():
    seen = []
    for name in os.listdir('/proc/self/fd'):
        if not name.isdecimal():
            continue
        fd = int(name)
        try:
            os.fstat(fd)
        except OSError as exc:
            if exc.errno != errno.EBADF:
                raise
        else:
            seen.append(fd)
    return sorted(seen)


def measure_containment(challenge: ContainmentChallenge) -> dict:
    """Run fixed checks inside the same namespace that holds the staged pair."""
    challenge.validate()
    if os.getpid() != 1:
        raise ValueError('Harmless probe is outside its private PID namespace.')
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.25)
        refused = connection.connect_ex(('127.0.0.1', challenge.host_port))
    interfaces = sorted(name for _, name in socket.if_nameindex())
    pids = sorted(int(name) for name in os.listdir('/proc') if name.isdecimal())
    with open('/proc/net/route', 'r', encoding='ascii') as routes:
        route_table = routes.read(4097)
    route_rows = route_table.splitlines()[1:]

    result = {
        'host_canary_absent': _missing(challenge.host_canary),
        'host_pid_absent': _missing(f'/proc/{challenge.host_pid}'),
        'root_read_only': bool(os.statvfs('/').f_flag & os.ST_RDONLY),
        'save_writable': False,
        'ipv4_loopback_errno': refused,
        'network_interfaces': interfaces,
        'no_external_ipv4_routes': len(route_table) <= 4096 and
        all(row.split() and row.split()[0] == 'lo' for row in route_rows),
        'visible_pids': pids,
        'open_descriptors': _descriptors(),
    }
    # Only the fixed name in the disposable private save mount is written.
    fd = os.open(_SAVE, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        raw = b'D1 private save fixture\n'
        result['save_writable'] = os.write(fd, raw) == len(raw) and os.pread(fd, len(raw) + 1, 0) == raw
    finally:
        try:
            os.close(fd)
        finally:
            os.unlink(_SAVE)
    result['save_cleanup'] = _missing(_SAVE)
    return result


def check_containment(report: dict) -> None:
    """Fail closed before release if a harmless containment check fails."""
    expected = {
        'host_canary_absent': True,
        'host_pid_absent': True,
        'root_read_only': True,
        'save_writable': True,
        'network_interfaces': ['lo'],
        'no_external_ipv4_routes': True,
        'visible_pids': [1],
        'open_descriptors': [0, 1, 2],
        'save_cleanup': True,
    }
    if type(report) is not dict or set(report) != set(expected) | {'ipv4_loopback_errno'}:
        raise ValueError('Incomplete harmless containment observation.')
    for name, wanted in expected.items():
        actual = report[name]
        if (type(actual) is not type(wanted) or actual != wanted
                or type(wanted) is list and any(type(a) is not type(b) for a, b in zip(actual, wanted))):
            raise ValueError(f'Harmless containment failed: {name}.')
    if (type(report['ipv4_loopback_errno']) is not int
            or report['ipv4_loopback_errno'] not in (errno.ECONNREFUSED, errno.ENETUNREACH)):
        raise ValueError('Harmless containment failed: host IPv4 listener was not refused.')
