"""Offline regression for the one SSH process allowed by the Library proof.

Run as a standalone isolated process. ssh -V only reads the local version.
"""
import json
from pathlib import Path
import subprocess
import sys
from threading import get_ident
from types import SimpleNamespace


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from play_library import LaunchAudit

    argv = ['/usr/bin/ssh', '-V']
    env = {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'}
    opening = (argv[0], argv, None, env)
    spawning = (argv[0], argv, env)
    cases = []

    def fresh():
        context = SimpleNamespace(argv=argv, used=True, process=None, opening_thread=get_ident())
        return LaunchAudit(context, [], [])

    def reject(label, guard, name, args):
        try:
            guard(name, args)
        except RuntimeError:
            assert guard.faults == [name]
            cases.append(label)
            return
        raise AssertionError(label)

    reject('unpaired', fresh(), 'os.posix_spawn', spawning)
    for field, value in [('opening_thread', None), ('opening_thread', -1), ('used', False), ('process', 1)]:
        guard = fresh()
        setattr(guard.channel, field, value)
        reject(f'{field}={value}', guard, 'subprocess.Popen', opening)
    for label, args in [('cwd', (argv[0], argv, '/', env)),
                        ('file', ('/bin/sh', argv, None, env)),
                        ('env', (argv[0], argv, None, {})),
                        ('argv', (argv[0], argv + ['other'], None, env))]:
        reject(label, fresh(), 'subprocess.Popen', args)
    for label, args in [('file', ('/bin/sh', argv, env)),
                        ('argv', (argv[0], argv + ['other'], env)),
                        ('env', (argv[0], argv, {}))]:
        guard = fresh()
        guard('subprocess.Popen', opening)
        reject('spawn-'+label, guard, 'os.posix_spawn', args)
    for name in ('subprocess.Popen', 'os.posix_spawn'):
        guard = fresh()
        guard('subprocess.Popen', opening)
        guard('os.posix_spawn', spawning)
        assert guard.spawn_seen and guard.started == [argv[0]]
        reject('duplicate-'+name, guard, name, opening if name == 'subprocess.Popen' else spawning)
    for name in ('socket.connect', 'ctypes.dlopen', 'os.exec', 'os.system'):
        reject(name, fresh(), name, ())
    guard = fresh()
    guard('subprocess.Popen', opening)
    guard.channel.opening_thread = None
    reject('late-spawn', guard, 'os.posix_spawn', spawning)
    guard = fresh()
    sys.addaudithook(guard)
    try:
        check = guard.channel.process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            close_fds=True, bufsize=0, env=env)
    finally:
        guard.channel.opening_thread = None
    out, err = check.communicate(timeout=5)
    assert check.returncode == 0 and not out and err.startswith(b'OpenSSH_')
    assert guard.started == [argv[0]] and not guard.faults
    cases.append('local-version')
    print(json.dumps({'passed': cases, 'spawn_event': guard.spawn_seen, 'starts': guard.started}))


if __name__ == '__main__':
    if not __debug__ or not sys.flags.isolated:
        raise SystemExit('Use isolated Python with assertions')
    main()
