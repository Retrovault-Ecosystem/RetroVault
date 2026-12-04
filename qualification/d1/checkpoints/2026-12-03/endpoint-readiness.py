"""Prepare, verify, or retire the fixed endpoints on a separately authorized guest."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import grp
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import select
import socket
import stat
import struct
import subprocess
import sys
import time


ROOT = Path('/run/retrovault-d1-qt32')
OWNER = 'd1-managed-fceumm-32'
IO = ROOT / 'io'
FRONTEND = IO / 'pulse.sock'
BACKEND_DIR = Path('/run/retrovault-d1-pulse32')
BACKEND = BACKEND_DIR / 'native'
DYNAMIC_ROLE = 'rvd1q-pulse'
X_SOCKET = IO / '.X11-unix/X126'
FRAMEBUFFER = ROOT / 'capture/Xvfb_screen0'
X_UNIT = 'retrovault-d1-qt32-xvfb.service'
P_UNIT = 'retrovault-d1-qt32-pulse.service'
X_SERVER = '/usr/bin/Xvfb'
P_SERVER = '/usr/bin/pulseaudio'
PA_CONFIG = ROOT / 'pulse.pa'
DAEMON_CONFIG = ROOT / 'pulse-daemon.conf'
EMPTY_CONFIG = ROOT / 'empty-config'
XAUTH = IO / 'Xauthority'
COOKIE = IO / 'pulse-cookie'
CLIENT_CONFIG = IO / 'pulse-client.conf'
BOOT = Path('/proc/sys/kernel/random/boot_id')
DMI = Path('/sys/class/dmi/id/product_uuid')
MAC = Path('/sys/class/net/enp0s3/address')
MAX_RECEIPT = 32768
ENV = {'LANG': 'C', 'LC_ALL': 'C', 'PATH': '/usr/bin:/usr/sbin'}
CLIENT_ENV = {**ENV, 'PULSE_COOKIE': str(COOKIE), 'PULSE_SERVER': f'unix:{BACKEND}',
              'PULSE_CLIENTCONFIG': str(CLIENT_CONFIG), 'HOME': str(ROOT / 'home')}
DAEMON_ENV = {'PULSE_CONFIG': str(DAEMON_CONFIG), 'PULSE_RUNTIME_PATH': str(BACKEND_DIR),
              'PULSE_STATE_PATH': str(BACKEND_DIR / 'state'), 'XDG_RUNTIME_DIR': str(BACKEND_DIR),
              'XDG_CONFIG_HOME': str(EMPTY_CONFIG), 'HOME': str(BACKEND_DIR)}
X_ARGS = (X_SERVER, ':126', '-screen', '0', '800x750x24', '-nolisten', 'tcp', '-auth',
          str(XAUTH), '-noreset', '-fbdir', str(ROOT / 'capture'))
PULSE_ARGS = (P_SERVER, '--daemonize=no', '--fail=yes', '--exit-idle-time=-1',
              '--use-pid-file=no', '--system=no', '--disable-shm=yes',
              '--disallow-module-loading=yes', '--disallow-exit=yes', '-n', f'--file={PA_CONFIG}')
MODULES = {
    'module-null-sink': 'sink_name=d1test rate=48000 channels=2 channel_map=front-left,front-right '
                        'format=s16le sink_properties=device.description=RetroVault_D1_Null_Sink norewinds=true',
    'module-native-protocol-unix': f'socket={BACKEND} auth-cookie={COOKIE} auth-cookie-enabled=true '
                                   'auth-anonymous=false auth-group-enable=false srbchannel=false',
}
PA_BYTES = ('.fail\n' + '\n'.join(f'load-module {name} {args}' for name, args in MODULES.items())
            + '\nset-default-sink d1test\nset-default-source d1test.monitor\n').encode('ascii')
DAEMON_BYTES = (
    b'daemonize = no\nfail = yes\nallow-module-loading = no\nallow-exit = no\n'
    b'system-instance = no\nenable-shm = no\nenable-memfd = no\nload-default-script-file = no\n'
    b'high-priority = no\nrealtime-scheduling = no\n'
)
CLIENT_BYTES = b'autospawn = no\nenable-shm = no\n'
PINS = {
    X_SERVER: '4adf27968d6f78f329f88beb71cbd3d181fa2018850a95ae3716afae2ae236c9',
    P_SERVER: '6a67e8162ca4d26c509c36681f34284308c7280aa66ee7a261faa01020cd4ca2',
    '/usr/bin/pactl': '36b7dd2546c9beb6b45d6ed70f26268dc908ab047b18c55014bb51eb74b951eb',
    '/usr/bin/pacat': 'bc5d5853a18939d7d0ce9696e43ea4d095fa189d5c6bec4f73bdbcefdcb6a625',
    '/usr/bin/xauth': '1e8eb424e54585817cb06a9b1548a06bf5928c4f9033fe9c89676a9607c81868',
    '/usr/lib/pulse-17.0+dfsg1/modules/module-native-protocol-unix.so':
        'c92583f9a66ec79148085b1c7c3f64a0f87782eec6d29d87a0ec457caaeadb11',
    '/usr/lib/pulse-17.0+dfsg1/modules/module-null-sink.so':
        'cebb3a8aa4a310937a3e01facf5e2aa15804edc42123946915b651367cea312c',
    '/usr/lib/x86_64-linux-gnu/pulseaudio/libpulsecore-17.0.so':
        '345d6d9d6e86d92c26abc7cc32db328cadb27ecb2f9b6a2c9f202062fd17e098',
}
COMMON = {
    'Type': 'exec', 'KillMode': 'control-group', 'TimeoutStopSec': '3s', 'RuntimeMaxSec': '1800s',
    'NoNewPrivileges': 'yes', 'PrivateNetwork': 'yes', 'PrivateDevices': 'yes',
    'ProtectSystem': 'strict', 'ProtectHome': 'yes', 'RestrictAddressFamilies': 'AF_UNIX',
    'CapabilityBoundingSet': '', 'AmbientCapabilities': '',
}
PULSE_PROPERTIES = {
    'DynamicUser': 'yes', 'RuntimeDirectory': BACKEND_DIR.name, 'RuntimeDirectoryMode': '0700',
    'RuntimeDirectoryPreserve': 'no', 'UMask': '0077',
    'BindReadOnlyPaths': f'{EMPTY_CONFIG}:/etc/pulse',
    'UnsetEnvironment': 'LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT PULSE_SERVER PULSE_SINK PULSE_SOURCE '
                        'PULSE_CLIENTCONFIG PULSE_CONFIG_PATH PULSE_COOKIE',
}
UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
INVOCATION = re.compile(r'[0-9a-f]{32}')


def need(condition, diagnostic):
    if not condition:
        raise ValueError(diagnostic)


def token(path, limit=256):
    with path.open('rb') as source:
        raw = source.read(limit + 1)
    need(0 < len(raw) <= limit, f'Unbounded or empty observation: {path}')
    return raw


def identity(info):
    return {'device': info.st_dev, 'inode': info.st_ino, 'uid': info.st_uid, 'gid': info.st_gid,
            'mode': stat.S_IMODE(info.st_mode)}


def regular(path, mode, *, maximum=MAX_RECEIPT):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as source:
        before = os.fstat(fd)
        need(stat.S_ISREG(before.st_mode) and before.st_uid == before.st_gid == 0
             and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == mode
             and 0 < before.st_size <= maximum, f'Unprotected file: {path}')
        raw = source.read(maximum + 1)
        named = path.lstat()
        need(len(raw) == before.st_size and identity(named) == identity(before)
             and named.st_size == before.st_size and named.st_ctime_ns == before.st_ctime_ns,
             f'Input changed while reading: {path}')
    return raw, before


def atomic_new(path, raw, mode=0o600):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with os.fdopen(os.open(path, flags, 0o600), 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fchown(stream.fileno(), 0, 0)
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('ascii')


def read_json(path):
    raw, _ = regular(path, 0o600)
    value = json.loads(raw)
    need(raw == encoded(value), f'Endpoint receipt is not canonical: {path}')
    return value


def command(*args, env=ENV, data=None, timeout=5, require_empty_stderr=False):
    result = subprocess.run(args, capture_output=True, timeout=timeout, input=data, env=env,
                            cwd='/', check=False)
    need(result.returncode == 0 and len(result.stdout) <= MAX_RECEIPT
         and len(result.stderr) <= MAX_RECEIPT, f'Bounded endpoint command failed: {args[0]}')
    need(not require_empty_stderr or not result.stderr, f'Endpoint evidence command emitted diagnostics: {args[0]}')
    return result.stdout


def absent(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return False


def guest(dmi, mac, boot):
    need(os.getresuid() == os.getresgid() == (0, 0, 0)
         and UUID.fullmatch(dmi) and UUID.fullmatch(boot)
         and re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac)
         and all(token(path).decode('ascii').strip() == expected
                 for path, expected in ((DMI, dmi), (MAC, mac), (BOOT, boot))),
         'The exact approved guest and boot are required')


def tooling():
    for name, expected in PINS.items():
        path = Path(name)
        info = path.lstat()
        need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_mode & 0o022 == 0
             and sha256(token(path, 16 * 1024 * 1024)).hexdigest() == expected,
             f'Unapproved endpoint program or module: {name}')
    need(Path('/usr/bin/parec').is_symlink() and os.readlink('/usr/bin/parec') == 'pacat',
         'Unapproved recorder executable alias')


def manager(unit, *keys):
    output = command('/usr/bin/systemctl', '--system', '--no-pager', '--no-ask-password',
                     'show', unit, *('-p' + key for key in keys)).decode('ascii').splitlines()
    values = dict(line.split('=', 1) for line in output)
    need(set(values) == set(keys) and len(output) == len(keys), f'Invalid unit receipt: {unit}')
    return values


def run_unit(unit, user, group, properties, environment, argv):
    launch = ['/usr/bin/systemd-run', '--no-ask-password', '--unit=' + unit,
              '--property=User=' + user, '--property=Group=' + group]
    launch.extend(f'--property={key}={value}' for key, value in (COMMON | properties).items())
    launch.extend(f'--setenv={key}={value}' for key, value in (ENV | environment).items())
    command(*launch, *argv, timeout=10)


def nss_free():
    for lookup in (pwd.getpwnam, grp.getgrnam):
        try:
            lookup(DYNAMIC_ROLE)
        except KeyError:
            continue
        raise ValueError('Dedicated Pulse identity was already allocated')


def role_identity(is_pulse):
    admin = pwd.getpwnam('d1admin')
    if not is_pulse:
        return admin.pw_uid, admin.pw_gid
    account = pwd.getpwnam(DYNAMIC_ROLE)
    group = grp.getgrnam(DYNAMIC_ROLE)
    need(61184 <= account.pw_uid <= 65519
         and account.pw_uid not in (0, 65534, admin.pw_uid, 60321, 60322, 60323)
         and account.pw_gid == group.gr_gid == account.pw_uid
         and account.pw_gid not in (0, 65534, admin.pw_gid, 60321, 60322, 60323)
         and not group.gr_mem, 'Pulse does not have a unique dedicated guest identity')
    return account.pw_uid, account.pw_gid


def live_unit(unit, argv):
    keys = ('MainPID', 'InvocationID', 'ActiveState', 'SubState', 'User', 'Group',
            'PrivateNetwork', 'NoNewPrivileges', 'Transient', 'DynamicUser', 'ControlGroup')
    values = manager(unit, *keys)
    pulse = unit == P_UNIT
    user = DYNAMIC_ROLE if pulse else 'd1admin'
    uid, gid = role_identity(pulse)
    group = DYNAMIC_ROLE if pulse else grp.getgrgid(gid).gr_name
    invocation = values['InvocationID']
    need(values['ActiveState'] == 'active' and values['SubState'] == 'running'
         and values['User'] == user and values['Group'] == group
         and values['PrivateNetwork'] == values['NoNewPrivileges'] == values['Transient'] == 'yes'
         and values['DynamicUser'] == ('yes' if pulse else 'no')
         and INVOCATION.fullmatch(invocation) and invocation != '0' * 32
         and values['ControlGroup'] == f'/system.slice/{unit}',
         f'Effective endpoint properties differ: {unit}')
    pid = int(values['MainPID'])
    need(pid > 1, f'Endpoint main PID differs: {unit}')
    proc = Path('/proc') / str(pid)
    status = dict(line.split(b':', 1) for line in token(proc / 'status', 16384).splitlines() if b':' in line)
    need(status[b'Uid'].split() == [str(uid).encode()] * 4
         and status[b'Gid'].split() == [str(gid).encode()] * 4 and status[b'NoNewPrivs'].strip() == b'1'
         and int(status[b'CapEff'], 16) == 0 and (not pulse or not status[b'Groups'].split()
                                                or status[b'Groups'].split() == [str(gid).encode()])
         and (proc / 'exe').readlink() == Path(argv[0])
         and identity((proc / 'exe').stat()) == identity(Path(argv[0]).stat())
         and token(proc / 'cmdline', 4096) == b'\0'.join(arg.encode() for arg in argv) + b'\0'
         and token(proc / 'cgroup', 4096) == f'0::/system.slice/{unit}\n'.encode(),
         f'Endpoint process identity or arguments differ: {unit}')
    if pulse:
        actual_environment = dict(row.split(b'=', 1) for row in token(proc / 'environ', 8192).split(b'\0') if row)
        need(all(actual_environment.get(key.encode()) == value.encode() for key, value in DAEMON_ENV.items())
             and not any(key in actual_environment for key in (b'LD_PRELOAD', b'LD_LIBRARY_PATH', b'PULSE_SERVER'))
             and not list((proc / 'root/etc/pulse').iterdir()),
             'Dedicated Pulse configuration or environment differs')
        policy = manager(unit, 'RuntimeDirectory', 'RuntimeDirectoryMode', 'RuntimeDirectoryPreserve')
        need(policy == {'RuntimeDirectory': BACKEND_DIR.name, 'RuntimeDirectoryMode': '0700',
                        'RuntimeDirectoryPreserve': 'no'}, 'Dedicated Pulse runtime-directory policy differs')
    start = token(proc / 'stat', 4096).rsplit(b')', 1)[1].split()[19]
    values.update(executable=argv[0], process_uid=uid, process_gid=gid, process_start_ticks=int(start))
    return values


def checked_socket(path, owner, mode):
    info = path.lstat()
    need(stat.S_ISSOCK(info.st_mode) and (info.st_uid, info.st_gid) ==
         (owner['process_uid'], owner['process_gid']) and stat.S_IMODE(info.st_mode) == mode,
         f'Endpoint socket identity differs: {path}')
    stream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
    stream.settimeout(1)
    try:
        stream.connect(str(path))
        pid, uid, gid = struct.unpack('=iII', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        need((pid, uid, gid) == (int(owner['MainPID']), info.st_uid, info.st_gid)
             and identity(path.lstat()) == identity(info), f'Endpoint peer or socket changed: {path}')
    except BaseException:
        stream.close()
        raise
    return stream, {'path': str(path), 'device': info.st_dev, 'inode': info.st_ino,
                    'uid': uid, 'gid': gid, 'peer_pid': pid}


def receive(stream, count, deadline):
    result = bytearray()
    while len(result) < count:
        remaining = deadline - time.monotonic()
        need(remaining > 0, 'X11 reply exceeded the readiness deadline')
        stream.settimeout(remaining)
        chunk = stream.recv(count - len(result))
        need(bool(chunk), 'Short X11 reply')
        result.extend(chunk)
    return bytes(result)


def x_readiness(owner):
    stream, receipt = checked_socket(X_SOCKET, owner, 0o777)
    with stream:
        rows = command('/usr/bin/xauth', '-f', str(XAUTH), 'list').decode('ascii').splitlines()
        need(rows and rows[0].split()[-2] == 'MIT-MAGIC-COOKIE-1', 'Xauthority cookie is absent')
        cookie = bytes.fromhex(rows[0].split()[-1])
        need(len(cookie) == 16, 'Invalid Xauthority fixture cookie')
        stream.sendall(struct.pack('<BBHHHHH', ord('l'), 0, 11, 0, 18, 16, 0)
                       + b'MIT-MAGIC-COOKIE-1\0\0' + cookie)
        deadline = time.monotonic() + 1
        status, _, major, _, words = struct.unpack('<BBHHH', receive(stream, 8, deadline))
        need(status == 1 and major == 11 and 0 < words < 10000, 'Private X11 authenticated setup refused')
        setup = receive(stream, words * 4, deadline)
        vendor = struct.unpack_from('<H', setup, 16)[0]
        screen = 32 + (vendor + 3) // 4 * 4 + setup[21] * 8
        need(setup[20] == 1 and list(struct.unpack_from('<HH', setup, screen + 20)) == [800, 750]
             and setup[screen + 38] == 24, 'Xvfb private screen geometry differs')
    return receipt


def pulse_readiness(owner):
    info = BACKEND_DIR.lstat()
    expect = {'uid': owner['process_uid'], 'gid': owner['process_gid'], 'mode': 0o700}
    need(stat.S_ISDIR(info.st_mode) and all(identity(info)[key] == val for key, val in expect.items())
         and identity((Path('/proc') / owner['MainPID'] / 'root' / BACKEND_DIR.relative_to('/')).stat())
         == identity(info), 'Pulse backend is not the direct dedicated runtime directory')
    stream, receipt = checked_socket(BACKEND, owner, 0o600)
    stream.close()
    files = {PA_CONFIG: PA_BYTES, DAEMON_CONFIG: DAEMON_BYTES, CLIENT_CONFIG: CLIENT_BYTES}
    for path, data in files.items():
        need(regular(path, 0o444)[0] == data, f'Pulse config bytes differ: {path}')
    need(len(regular(COOKIE, 0o444)[0]) == 256 and not list(EMPTY_CONFIG.iterdir()),
         'Pulse cookie or empty configuration view differs')

    def pactl(*args):
        return command('/usr/bin/pactl', *args, env=CLIENT_ENV)

    modules = json.loads(pactl('--format=json', 'list', 'modules'))
    need(len(modules) == len(MODULES) and {item['name']: item['argument'] for item in modules} == MODULES,
         'Pulse has extra modules or module arguments differ')
    sinks = json.loads(pactl('--format=json', 'list', 'sinks'))
    sources = json.loads(pactl('--format=json', 'list', 'sources'))
    need(len(sinks) == len(sources) == 1 and sinks[0]['name'] == 'd1test'
         and sources[0]['name'] == 'd1test.monitor'
         and sinks[0]['sample_specification'] == sources[0]['sample_specification'] == 's16le 2ch 48000Hz'
         and pactl('get-default-sink').strip() == b'd1test'
         and pactl('get-default-source').strip() == b'd1test.monitor',
         'The sole Pulse sink or its monitor differs')
    for role in ('sink-inputs', 'source-outputs', 'samples'):
        need(json.loads(pactl('--format=json', 'list', role)) == [], f'Private Pulse {role} is not empty')
    policy = {'backend_directory': identity(info), 'config_sha256': sha256(PA_BYTES).hexdigest(),
              'daemon_conf_sha256': sha256(DAEMON_BYTES).hexdigest()}
    return receipt, policy


def immutable_record(path):
    info = path.lstat()
    result = identity(info)
    result['kind'] = stat.S_IFMT(info.st_mode)
    if stat.S_ISREG(info.st_mode):
        need(info.st_uid == 0, f'Protected endpoint record ownership changed: {path}')
        result['sha256'] = sha256(regular(path, stat.S_IMODE(info.st_mode))[0]).hexdigest()
    return result


def process_records():
    result = {}
    for unit, args in ((X_UNIT, X_ARGS), (P_UNIT, PULSE_ARGS)):
        actual = live_unit(unit, args)
        need(actual == read_json(ROOT / f'{unit}.started.json'), f'Endpoint invocation receipt differs: {unit}')
        result[unit] = actual
    return result[X_UNIT], result[P_UNIT]


def framebuffer_receipt(x):
    maximum = 3 * 1024 * 1024
    root = ROOT.lstat()
    directory = FRAMEBUFFER.parent
    owner = x['process_uid'], x['process_gid']
    need(stat.S_ISDIR(root.st_mode) and (root.st_uid, root.st_gid) == (0, 0)
         and stat.S_IMODE(root.st_mode) == 0o755, 'Framebuffer root is not protected')
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        parent = os.fstat(directory_fd)
        need(stat.S_ISDIR(parent.st_mode) and (parent.st_uid, parent.st_gid) == owner
             and stat.S_IMODE(parent.st_mode) == 0o700
             and identity(directory.lstat()) == identity(parent), 'Framebuffer parent identity differs')

        def stamp(value):
            return (identity(value), stat.S_IFMT(value.st_mode), value.st_nlink,
                    value.st_size, value.st_mtime_ns, value.st_ctime_ns)

        name = FRAMEBUFFER.name
        named = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        need(stat.S_ISREG(named.st_mode) and (named.st_uid, named.st_gid) == owner
             and named.st_nlink == 1 and not named.st_mode & 0o022
             and 800 * 750 * 4 <= named.st_size <= maximum, 'Framebuffer named identity differs')
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(name, flags, dir_fd=directory_fd), 'rb') as source:
            before = os.fstat(source.fileno())
            need(stamp(named) == stamp(before), 'Framebuffer changed before descriptor read')
            raw = source.read(before.st_size + 1)
            after = os.fstat(source.fileno())
            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            need(len(raw) == before.st_size and stamp(before) == stamp(after) == stamp(current)
                 and identity(directory.lstat()) == identity(parent)
                 and identity(ROOT.lstat()) == identity(root), 'Framebuffer readback or pathname changed')
        return {'path': str(FRAMEBUFFER), 'device': before.st_dev, 'inode': before.st_ino,
                'size': len(raw), 'sha256': sha256(raw).hexdigest()}
    finally:
        os.close(directory_fd)


def readiness(boot):
    need(regular(ROOT / 'owner', 0o400)[0] == f'{OWNER}\n{boot}\n'.encode(),
         'Endpoint owner belongs to a different boot')
    need(absent(FRONTEND), 'The managed relay frontend must be absent during endpoint readiness')
    tooling()
    x, pulse = process_records()
    regular(XAUTH, 0o444)
    x_receipt = x_readiness(x)
    pulse_receipt, policy = pulse_readiness(pulse)
    tcp = command('/usr/bin/ss', '-H', '-ltnp').decode('ascii')
    need(all(f'pid={item["MainPID"]},' not in tcp for item in (x, pulse)), 'Endpoint unexpectedly listens on TCP')
    capture = framebuffer_receipt(x)
    need(process_records() == (x, pulse), 'Endpoint identity changed during readiness')
    return {'boot_id': boot, 'xvfb': x, 'pulse': pulse, 'x_socket': x_receipt,
            'pulse_socket': pulse_receipt, 'pulse_policy': policy, 'x_screen': [800, 750], 'x_depth': 24,
            'pulse_sink': 'd1test', 'pulse_pcm': 's16le 2ch 48000Hz', 'monitor_source': 'd1test.monitor',
            'capture': capture, 'tcp_endpoint_listener': False}


def make_dir(path, mode, uid=0, gid=0):
    os.mkdir(path, 0o700)
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def up(boot):
    tooling()
    nss_free()
    need(all(absent(path) for path in (ROOT, BACKEND_DIR, Path('/run/private') / BACKEND_DIR.name)),
         'An endpoint root or Pulse backend already exists')
    for unit in (X_UNIT, P_UNIT):
        need(manager(unit, 'LoadState') == {'LoadState': 'not-found'}, f'Endpoint unit is already occupied: {unit}')
    uid, gid = role_identity(False)
    paths = ((ROOT, 0o755, 0, 0), (IO, 0o3775, 0, gid),
             (X_SOCKET.parent, 0o1777, 0, 0), (ROOT / 'capture', 0o700, uid, gid),
             (ROOT / 'home', 0o700, uid, gid), (EMPTY_CONFIG, 0o555, 0, 0))
    for path, mode, owner, group in paths:
        make_dir(path, mode, owner, group)
    atomic_new(ROOT / 'owner', f'{OWNER}\n{boot}\n'.encode(), 0o400)
    atomic_new(XAUTH, b'')
    command('/usr/bin/xauth', '-q', '-f', str(XAUTH), 'add', ':126', 'MIT-MAGIC-COOKIE-1', secrets.token_hex(16))
    xauth_records = command('/usr/bin/xauth', '-q', '-f', str(XAUTH), 'nlist', ':126')
    need(re.fullmatch(rb'[0-9a-f]{4}', xauth_records[:4]) and xauth_records.count(b'\n') == 1,
         'Unexpected generated fixture authority record')
    command('/usr/bin/xauth', '-q', '-f', str(XAUTH), 'nmerge', '-', data=b'ffff' + xauth_records[4:])
    auth = XAUTH.lstat()
    need(stat.S_ISREG(auth.st_mode) and auth.st_uid == 0 and auth.st_nlink == 1,
         'Generated Xauthority file changed identity')
    os.chown(XAUTH, 0, 0, follow_symlinks=False)
    os.chmod(XAUTH, 0o444, follow_symlinks=False)
    for path, raw in ((COOKIE, os.urandom(256)), (CLIENT_CONFIG, CLIENT_BYTES),
                      (PA_CONFIG, PA_BYTES), (DAEMON_CONFIG, DAEMON_BYTES)):
        atomic_new(path, raw, 0o444)
    files = (ROOT / 'owner', XAUTH, COOKIE, CLIENT_CONFIG, PA_CONFIG, DAEMON_CONFIG)
    tree = {str(path.relative_to(ROOT)): immutable_record(path) for path in (*[row[0] for row in paths], *files)}
    atomic_new(ROOT / 'setup-tree.json', encoded(tree))

    run_unit(X_UNIT, 'd1admin', grp.getgrgid(gid).gr_name,
             {'UMask': '0022', 'BindPaths': f'{IO}:/tmp', 'ReadWritePaths': f'{ROOT} /tmp'},
             {'HOME': str(ROOT / 'home')}, X_ARGS)
    atomic_new(ROOT / f'{X_UNIT}.started.json', encoded(live_unit(X_UNIT, X_ARGS)))
    run_unit(P_UNIT, DYNAMIC_ROLE, DYNAMIC_ROLE, PULSE_PROPERTIES, DAEMON_ENV, PULSE_ARGS)
    pulse = live_unit(P_UNIT, PULSE_ARGS)
    atomic_new(ROOT / f'{P_UNIT}.started.json', encoded(pulse))

    deadline = time.monotonic() + 5
    while any(absent(path) for path in (X_SOCKET, FRAMEBUFFER, BACKEND)):
        need(time.monotonic() < deadline, 'Private endpoint sockets did not appear within 5 seconds')
        time.sleep(0.05)
    backend, listener = BACKEND_DIR.lstat(), BACKEND.lstat()
    owners = pulse['process_uid'], pulse['process_gid']
    need(stat.S_ISDIR(backend.st_mode) and stat.S_IMODE(backend.st_mode) == 0o700
         and stat.S_ISSOCK(listener.st_mode)
         and (backend.st_uid, backend.st_gid) == (listener.st_uid, listener.st_gid) == owners,
         'Pulse backend ownership differs before narrowing socket mode')
    os.chmod(BACKEND, 0o600, follow_symlinks=False)
    need(identity(BACKEND.lstat()) == (identity(listener) | {'mode': 0o600}),
         'Pulse backend listener changed during mode confirmation')
    receipt = readiness(boot)
    volatile = {}
    for path in (X_SOCKET, FRAMEBUFFER, IO / '.X126-lock'):
        if not absent(path):
            info = path.lstat()
            x = receipt['xvfb']
            need((info.st_uid, info.st_gid) == (x['process_uid'], x['process_gid'])
                 and (stat.S_ISSOCK if path == X_SOCKET else stat.S_ISREG)(info.st_mode),
                 f'Unexpected endpoint-generated object: {path}')
            volatile[str(path.relative_to(ROOT))] = identity(info) | {'kind': stat.S_IFMT(info.st_mode)}
    atomic_new(ROOT / 'volatile-tree.json', encoded(volatile))
    return receipt


TEARDOWN_PARENT = Path('/var/lib/retrovault-d1-evidence')
TEARDOWN_UNITS = {P_UNIT: PULSE_ARGS, X_UNIT: X_ARGS}
UNIT_STATE = ('LoadState', 'ActiveState', 'MainPID', 'ControlPID', 'InvocationID', 'ControlGroup')
ENDPOINT_CGROUP = Path('/sys/fs/cgroup/system.slice')
UNIT_PROCESS_EXIT = '98e322203f7a4ed290d09fe03c09fe15'
STABLE_OBJECTS = {'.', 'io', 'io/.X11-unix', 'capture', 'home', 'empty-config', 'owner',
                  'io/Xauthority', 'io/pulse-cookie', 'io/pulse-client.conf', 'pulse.pa', 'pulse-daemon.conf'}
VOLATILE_OBJECTS = {'io/.X11-unix/X126', 'capture/Xvfb_screen0', 'io/.X126-lock'}
SETUP_RECEIPTS = {'setup-tree.json', 'volatile-tree.json', *(
    f'{unit}.started.json' for unit in TEARDOWN_UNITS)}
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def sync_directory(path):
    fd = os.open(path, DIRECTORY_FLAGS)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def locked_journal(boot):
    for parent in (*reversed(TEARDOWN_PARENT.parents), TEARDOWN_PARENT):
        info = parent.lstat()
        need(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0
             and not info.st_mode & 0o022, 'Unprotected endpoint teardown journal parent')
    need(TEARDOWN_PARENT.stat().st_dev != ROOT.parent.stat().st_dev,
         'Place the endpoint teardown journal on the durable guest filesystem')
    path = TEARDOWN_PARENT / f'{OWNER}-endpoint-teardown-{boot}'
    if absent(path):
        path.mkdir(mode=0o700)
        sync_directory(TEARDOWN_PARENT)
    fd = os.open(path, DIRECTORY_FLAGS)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(fd)
        need(info.st_uid == info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o700
             and identity(info) == identity(path.lstat()), 'Endpoint teardown journal identity differs')
        sync_directory(TEARDOWN_PARENT)
        os.fsync(fd)
        yield path
    finally:
        os.close(fd)


def commit_receipt(journal, name, record):
    # Publish only a fully written receipt. A crash may leave an unused
    # pending file, which never authorizes a stop or removal.
    target = journal / name
    need(absent(target), f'Endpoint teardown receipt already exists: {name}')
    temporary = journal / f'.pending-{secrets.token_hex(16)}'
    atomic_new(temporary, encoded(record))
    os.rename(temporary, target)
    sync_directory(journal)


def boot_binding(boot):
    result = {'boot': boot, 'dmi': token(DMI).decode('ascii').strip(),
              'mac': token(MAC).decode('ascii').strip()}
    guest(result['dmi'], result['mac'], result['boot'])
    return result


def verify_binding(binding):
    guest(binding['dmi'], binding['mac'], binding['boot'])
    need(absent(FRONTEND), 'The managed relay frontend still exists')


def cgroup_identity(unit):
    path = ENDPOINT_CGROUP / unit
    if absent(path):
        return None
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0,
         f'Endpoint cgroup has an unexpected identity: {unit}')
    return identity(info)


def original_process_absent(started):
    pid = int(started['MainPID'])
    try:
        ticks = token(Path('/proc') / str(pid) / 'stat', 4096).rsplit(b')', 1)[1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return True
    return int(ticks) != started['process_start_ticks']


def quiescent(unit, authority):
    started, expected_cgroup = authority['started'], authority['cgroup']
    current = manager(unit, *UNIT_STATE)
    invocations = ('', started['InvocationID']) if started else ('',)
    need(current['ActiveState'] == 'inactive' and current['MainPID'] == current['ControlPID'] == '0'
         and current['InvocationID'] in invocations
         and current['ControlGroup'] in ('', f'/system.slice/{unit}')
         and (started is not None or current['LoadState'] == 'not-found'),
         f'Endpoint manager did not confirm the exact unit quiescent: {unit}')
    observed_cgroup = cgroup_identity(unit)
    if observed_cgroup is not None:
        need(observed_cgroup == expected_cgroup, f'Endpoint cgroup was substituted: {unit}')
        group = ENDPOINT_CGROUP / unit
        need(b'populated 0' in token(group / 'cgroup.events').splitlines()
             and cgroup_identity(unit) == observed_cgroup, f'Endpoint cgroup remains in use: {unit}')
    need(started is None or original_process_absent(started),
         f'The original endpoint process is still present: {unit}')
    need(manager(unit, *UNIT_STATE) == current, f'Endpoint manager state changed during cleanup: {unit}')
    return {'manager': current, 'cgroup': observed_cgroup, 'original_process_absent': True}


def exit_record(unit, started, boot, minimum_ns):
    expected = {'UNIT': unit, 'INVOCATION_ID': started['InvocationID'], '_BOOT_ID': boot.replace('-', ''),
                '_PID': '1', 'COMMAND': 'ExecStart', 'MESSAGE_ID': UNIT_PROCESS_EXIT}
    fields = ','.join((*expected, '__MONOTONIC_TIMESTAMP', 'EXIT_CODE', 'EXIT_STATUS'))
    journal = command('/usr/bin/journalctl', '--system', '--no-pager', '--quiet', '-n', '16',
                      f'--boot={expected["_BOOT_ID"]}', '--output=json', f'--output-fields={fields}',
                      *(f'{name}={value}' for name, value in expected.items() if name != '_BOOT_ID'),
                      require_empty_stderr=True)
    rows = journal.splitlines()
    need(len(rows) == 1, f'Original same-boot PID 1 endpoint exit evidence is missing or ambiguous: {unit}')

    def unique_fields(pairs):
        result = dict(pairs)
        need(len(result) == len(pairs), f'Duplicate field in endpoint exit evidence: {unit}')
        return result

    record = json.loads(rows[0], object_pairs_hook=unique_fields)
    need(type(record) is dict and all(record.get(name) == value for name, value in expected.items()),
         f'Endpoint exit evidence does not identify the original invocation: {unit}')
    timestamp, status = record.get('__MONOTONIC_TIMESTAMP'), record.get('EXIT_STATUS')
    need(type(timestamp) is str and re.fullmatch(r'[0-9]{1,20}', timestamp)
         and minimum_ns // 1000 <= int(timestamp) <= time.monotonic_ns() // 1000
         and record.get('EXIT_CODE') in ('exited', 'killed', 'dumped')
         and type(status) is str and re.fullmatch(r'(?:0|[1-9][0-9]{0,2})', status)
         and int(status) <= 255, f'Invalid endpoint exit status or timing: {unit}')
    return {name: record[name] for name in fields.split(',')}


def observe_object(path, volatile):
    if volatile:
        info = path.lstat()
        return identity(info) | {'kind': stat.S_IFMT(info.st_mode)}
    return immutable_record(path)


def tree_readback(objects, volatile):
    # Only visit approved directories. An unknown child is never traversed.
    present = set()
    for name, expected in objects.items():
        path = ROOT / name
        if absent(path):
            continue
        need(observe_object(path, name in volatile) == expected,
             f'Endpoint object differs from the teardown journal: {path}')
        present.add(name)
        if expected['kind'] == stat.S_IFDIR:
            with os.scandir(path) as children:
                for child in children:
                    relative = str((path / child.name).relative_to(ROOT))
                    need(relative in objects, f'Unrecorded endpoint object remains: {relative}')
    return present


def prepare_teardown(binding):
    verify_binding(binding)
    need(regular(ROOT / 'owner', 0o400)[0] == f'{OWNER}\n{binding["boot"]}\n'.encode(),
         'Endpoint owner differs from the authorized boot')
    tree = read_json(ROOT / 'setup-tree.json')
    need(type(tree) is dict and tree.keys() == STABLE_OBJECTS,
         'Endpoint setup inventory differs')
    volatile_path = ROOT / 'volatile-tree.json'
    volatile = {} if absent(volatile_path) else read_json(volatile_path)
    need(type(volatile) is dict and volatile.keys() <= VOLATILE_OBJECTS,
         'Unrecorded endpoint-generated object')
    receipts = {name: immutable_record(ROOT / name) for name in SETUP_RECEIPTS if not absent(ROOT / name)}
    objects = tree | volatile | receipts
    need(tree_readback(objects, volatile) >= tree.keys() | receipts.keys(),
         'An endpoint setup object disappeared before teardown')
    units = {}
    for unit, argv in TEARDOWN_UNITS.items():
        record_path = ROOT / f'{unit}.started.json'
        started = None if absent(record_path) else read_json(record_path)
        active = manager(unit, 'ActiveState')['ActiveState'] == 'active'
        unit_cgroup = cgroup_identity(unit)
        if active:
            need(started is not None and live_unit(unit, argv) == started and unit_cgroup is not None,
                 f'Unrecorded or changed live endpoint requires intervention: {unit}')
        authority = {'started': started, 'cgroup': unit_cgroup}
        if not active:
            if started is not None:
                exit_record(unit, started, binding['boot'], 0)
            need(unit_cgroup is None, f'Unrecorded endpoint cgroup requires intervention: {unit}')
            quiescent(unit, authority)
        units[unit] = authority
    return {'version': 1, 'guest': binding, 'owner': OWNER, 'objects': objects,
            'volatile': sorted(volatile), 'units': units, 'root_parent': identity(ROOT.parent.lstat())}


def stop(unit, argv, journal, plan):
    authority = plan['units'][unit]
    started = authority['started']
    intent_path = journal / f'{unit}.stop-intent.json'
    done_path = journal / f'{unit}.stopped.json'
    state = manager(unit, 'ActiveState')['ActiveState']
    if absent(intent_path):
        mode = 'stop-live' if state == 'active' else 'observe-already-stopped'
        if mode == 'stop-live':
            need(started is not None and live_unit(unit, argv) == started
                 and cgroup_identity(unit) == authority['cgroup'], f'Endpoint invocation differs: {unit}')
        intent = {'unit': unit, 'authority': authority, 'mode': mode,
                  'not_before_ns': time.monotonic_ns() if mode == 'stop-live' else 0}
        commit_receipt(journal, intent_path.name, intent)
    intent = read_json(intent_path)
    need(intent['unit'] == unit and intent['authority'] == authority,
         f'Endpoint stop intent differs from the original plan: {unit}')
    if not absent(done_path):
        done = read_json(done_path)
        need(done['intent'] == intent, f'Endpoint stop receipt differs from the original intent: {unit}')
        quiescent(unit, authority)
        return
    verify_binding(plan['guest'])
    if state == 'active':
        need(intent['mode'] == 'stop-live' and started is not None
             and live_unit(unit, argv) == started and cgroup_identity(unit) == authority['cgroup'],
             f'Retry cannot prove the exact endpoint invocation is still active: {unit}')
        pidfd = os.pidfd_open(int(started['MainPID']))
        try:
            need(not select.select([pidfd], [], [], 0)[0] and live_unit(unit, argv) == started
                 and cgroup_identity(unit) == authority['cgroup'],
                 f'Endpoint PID or invocation changed before stop: {unit}')
            command('/usr/bin/systemctl', '--system', '--no-ask-password', 'stop', unit)
            need(bool(select.select([pidfd], [], [], 2)[0]), f'Pinned endpoint PID did not exit: {unit}')
        finally:
            os.close(pidfd)
        proof = {'mode': 'pinned-pidfd'}
    elif started is not None:
        proof = {'mode': 'manager-journal',
                 'exit': exit_record(unit, started, plan['guest']['boot'], intent['not_before_ns'])}
    else:
        proof = {'mode': 'no-recorded-invocation'}
    commit_receipt(journal, done_path.name, {'intent': intent, 'proof': proof,
                                           'quiescent': quiescent(unit, authority)})


def remove_object(journal, plan, index, name):
    path = ROOT / name
    expected = plan['objects'][name]
    intent_path = journal / f'object-{index:03d}.intent.json'
    done_path = journal / f'object-{index:03d}.removed.json'
    was_present = not absent(path)
    if absent(intent_path):
        need(was_present or name in plan['volatile'],
             f'An endpoint object disappeared without a removal intent: {name}')
        if was_present:
            need(observe_object(path, name in plan['volatile']) == expected,
                 f'Endpoint object identity changed: {name}')
        commit_receipt(journal, intent_path.name,
                       {'name': name, 'identity': expected, 'initially_present': was_present})
    intent = read_json(intent_path)
    need(intent['name'] == name and intent['identity'] == expected,
         f'Endpoint removal intent differs from the original plan: {name}')
    if not absent(done_path):
        need(read_json(done_path)['intent'] == intent and absent(path),
             f'Previously removed endpoint object reappeared or receipt changed: {name}')
        return
    verify_binding(plan['guest'])
    parent_name = None if name == '.' else str(path.parent.relative_to(ROOT))
    parent_pin = plan['root_parent'] if parent_name is None else {
        key: value for key, value in plan['objects'][parent_name].items() if key != 'kind'}
    if not absent(path.parent):
        parent = os.open(path.parent, DIRECTORY_FLAGS)
        try:
            need(identity(os.fstat(parent)) == identity(path.parent.lstat()) == parent_pin,
                 f'Endpoint removal parent identity changed: {name}')
            if not absent(path):
                need(intent['initially_present'], f'An endpoint-generated object reappeared: {name}')
                info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                need(identity(info) == identity(path.lstat())
                     and observe_object(path, name in plan['volatile']) == expected,
                     f'Endpoint object changed before removal: {name}')
                if expected['kind'] == stat.S_IFDIR:
                    os.rmdir(path.name, dir_fd=parent)
                else:
                    os.unlink(path.name, dir_fd=parent)
            os.fsync(parent)
        finally:
            os.close(parent)
    else:
        # The progress preflight requires the matching durable intent for
        # every missing directory in the planned tree before reaching here.
        need(parent_name is not None, 'The original endpoint root parent disappeared')
    need(absent(path), f'Endpoint object remains present: {name}')
    commit_receipt(journal, done_path.name, {'intent': intent, 'observed_absent': True})


def removal_progress(journal, plan, names):
    present = tree_readback(plan['objects'], plan['volatile'])
    for index, name in enumerate(names):
        intent_path = journal / f'object-{index:03d}.intent.json'
        done_path = journal / f'object-{index:03d}.removed.json'
        intent = None
        if not absent(intent_path):
            intent = read_json(intent_path)
            need(intent['name'] == name and intent['identity'] == plan['objects'][name]
                 and type(intent['initially_present']) is bool,
                 f'Endpoint removal intent differs from the original plan: {name}')
        need(name in present or intent is not None or name in plan['volatile'],
             f'An endpoint object disappeared without removal authority: {name}')
        if not absent(done_path):
            receipt = read_json(done_path)
            need(intent is not None and receipt == {'intent': intent, 'observed_absent': True}
                 and name not in present, f'Endpoint removal receipt or absence differs: {name}')


def down(boot):
    binding = boot_binding(boot)
    with locked_journal(boot) as journal:
        plan_path = journal / 'plan.json'
        if absent(plan_path):
            need(all(re.fullmatch(r'\.pending-[0-9a-f]{32}', path.name) for path in journal.iterdir()),
                 'Incomplete journal cannot bootstrap a new ownership plan')
            tooling()
            commit_receipt(journal, plan_path.name, prepare_teardown(binding))
        plan = read_json(plan_path)
        need(plan['version'] == 1 and plan['guest'] == binding and plan['owner'] == OWNER
             and plan['units'].keys() == TEARDOWN_UNITS.keys()
             and STABLE_OBJECTS <= plan['objects'].keys() <= STABLE_OBJECTS | VOLATILE_OBJECTS | SETUP_RECEIPTS
             and set(plan['volatile']) == plan['objects'].keys() & VOLATILE_OBJECTS
             and plan['root_parent'] == identity(ROOT.parent.lstat()),
             'Endpoint teardown ownership plan does not match this guest')
        verify_binding(binding)
        names = sorted(plan['objects'], key=lambda name: (name != '.', name.count('/'), name), reverse=True)
        removal_progress(journal, plan, names)
        completed = journal / 'completed.json'
        if not absent(completed):
            need(absent(ROOT) and all(not absent(journal / f'object-{index:03d}.removed.json')
                                      for index in range(len(names)))
                 and all(not absent(journal / f'{unit}.{suffix}.json') for unit in TEARDOWN_UNITS
                         for suffix in ('stop-intent', 'stopped')),
                 'Completed endpoint teardown lacks its original stop/removal evidence')
        for unit, argv in TEARDOWN_UNITS.items():
            stop(unit, argv, journal, plan)
        need(absent(BACKEND_DIR) and absent(Path('/run/private') / BACKEND_DIR.name),
             'systemd did not remove the exact Pulse runtime directory')
        nss_free()
        for index, name in enumerate(names):
            remove_object(journal, plan, index, name)
        for unit, authority in plan['units'].items():
            quiescent(unit, authority)
        verify_binding(binding)
        need(absent(ROOT) and absent(BACKEND_DIR) and absent(Path('/run/private') / BACKEND_DIR.name),
             'An endpoint directory still exists after teardown')
        nss_free()
        result = {'boot_id': boot, 'endpoint_root_absent': True, 'pulse_backend_directory_absent': True,
                  'roles_released': True, 'journal': str(journal)}
        if absent(completed):
            commit_receipt(journal, completed.name, result)
        need(read_json(completed) == result, 'Endpoint teardown completion receipt differs')
        return result


def main():
    args = sys.argv[1:]
    if len(args) == 3:
        action, (dmi, mac, boot) = 'readiness', args
    else:
        need(len(args) == 4 and args[0] in ('up', 'down'), 'Specify the exact approved DMI, MAC and boot')
        action, dmi, mac, boot = args
    guest(dmi, mac, boot)
    os.umask(0o077)
    report = {'readiness': readiness, 'up': up, 'down': down}[action](boot)
    guest(dmi, mac, boot)
    print(encoded(report).decode('ascii'), end='')


if __name__ == '__main__':
    main()
