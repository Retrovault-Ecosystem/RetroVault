"""Runs only inside the private desktop worker mount and PID namespaces."""
from hashlib import sha256
import os
from pathlib import Path
import sys
from time import monotonic_ns

from .desktop_wire import Wire
from .library_admission import CartridgeTemplate, verify_context


def verify_private(path, size, digest):
    if not os.statvfs(path).f_flag & os.ST_RDONLY:
        raise ValueError('Worker mount is writable')
    with open(path, 'rb') as source:
        data = source.read(size + 1)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise ValueError('Worker artifact mismatch')


def check_environment():
    status = dict(x.split(':', 1) for x in Path('/proc/self/status').read_text().splitlines())
    if (os.getpid() != 2 or os.getuid() == 0 or int(status['NoNewPrivs']) != 1
            or any(int(status[k], 16) for k in ('CapEff', 'CapPrm', 'CapBnd', 'CapInh', 'CapAmb'))
            or any(set(map(int, status[k].split())) != {v} for k, v in
                   [('Uid', os.getuid()), ('Gid', os.getgid())])
            or not set(map(int, status['Groups'].split())) <= {os.getgid(), 65534}
            or not os.statvfs('/').f_flag & os.ST_RDONLY
            or set(os.listdir('/')) != {'d1', 'dev', 'proc', 'lib64', 'lib', 'usr'}
            or set(os.listdir('/dev')) != {'null'}
            or set(p.split(':')[0].strip() for p in Path('/proc/net/dev').read_text().splitlines()[2:]) != {'lo'}):
        raise RuntimeError('Desktop worker sandbox checks failed')


def main():
    # Keep native stdout diagnostics separate from the framed stdout stream.
    fd = os.dup(1)
    os.dup2(2, 1)
    wire = Wire(0, fd)
    deadline, template_pin, plan_pin, mode = sys.argv[1:]
    deadline = int(deadline)
    try:
        check_environment()
        template = CartridgeTemplate.decode(Path('/d1/template').read_bytes(), template_pin)
        plan = verify_context(template, Path('/d1/context').read_bytes(), expected_plan_sha256=plan_pin,
                              startup_deadline_ns=deadline, now_ns=monotonic_ns())
        for args in template.private_objects():
            verify_private(*args)
        if os.statvfs(plan.request.core_path).f_flag & os.ST_NOEXEC:
            raise ValueError('The admitted core mapping forbids execution')
        if sha256(Path('/d1/worker.zip').read_bytes()).hexdigest() != plan.runtime_tree_sha256:
            raise ValueError('Desktop worker archive changed')
        from .desktop_worker import play
        wire.send('HELD', {'plan': plan.sha256, 'mode': mode}, deadline)
        if mode == 'check':
            if wire.receive(deadline) != ('CHECK', {}, b''):
                raise ValueError('No native operations in check mode')
            wire.send('CHECKED', {'plan': plan.sha256}, deadline)
        elif mode == 'play':
            play(wire, plan, deadline)
        else:
            raise ValueError('Unknown desktop worker mode')
    except Exception as exc:
        try:
            wire.send('FAULT', {'error': str(exc)[:512]}, monotonic_ns() + 250_000_000)
        except (OSError, ValueError):
            pass
        raise
    finally:
        os.close(fd)
