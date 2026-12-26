"""Prepare or verify a private, socket-activated repository. Never publish or start a unit."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from config.paths import cache_home, data_home
from services import file_guard
from services.emulators import core_manager, core_source
from services.libretro_runtime import desktop_catalog


SOURCE = 'retrovault-core-source'
LISTENER = SOURCE + '.socket'
SERVICE = SOURCE + '@.service'
LEDGER = '3659a72058579118b45fb6ea4703ef3abc53174512c4b1e514f5fb6d8303927e'


def _sha(data):
    return sha256(data).hexdigest()


def _encode(row):
    return (json.dumps(row, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def catalog():
    """Each unique binary must match the independently retained gameplay ledger."""
    raw = file_guard.read(ROOT/'qualification/d1/core-expansion/VERIFIED.json', limit=1024**2)
    if _sha(raw) != LEDGER:
        raise ValueError('The direct-play ledger has changed.')
    records = json.loads(raw)
    pins = {}
    if set(records['routes']) != set(desktop_catalog.ROUTES):
        raise ValueError('Unexpected routes.')
    for route in desktop_catalog.ROUTES:
        row = records['routes'][route]
        build = records['builds'][row['core']]
        pin = desktop_catalog.entry(route).artifact
        if (not core_manager.verified_for_direct_play(route)
                or row['template'] != desktop_catalog.template_digest(route)
                or (pin.filename, pin.size, pin.sha256) != (build['file'], build['bytes'], build['sha256'])
                or pins.setdefault(pin.sha256, pin) != pin):
            raise ValueError('Unapproved artifact for ' + route)
    if len(pins) != len(records['builds']) or len({p.filename for p in pins.values()}) != len(pins):
        raise ValueError('Duplicate or missing source objects.')
    return pins


def _inventory(pins):
    return _encode({k: [v.filename, v.size] for k, v in pins.items()})


def _input(artifact):
    choices = [data_home()/'retrovault/libretro/cores'/artifact.filename,
               cache_home()/'retrovault-core-builds'/artifact.sha256/artifact.filename]
    for path in choices:
        try:
            payload = file_guard.read(path, limit=artifact.size)
        except FileNotFoundError:
            continue
        if len(payload) != artifact.size or _sha(payload) != artifact.sha256:
            raise ValueError('Source artifact differs from its pin: ' + artifact.filename)
        return payload
    raise ValueError('Missing exact source artifact: ' + artifact.filename)


def _certificate(scratch, role):
    cert, key = scratch/(role + '.pem'), scratch/(role + '-key.pem')
    command = ['/usr/bin/openssl', 'req', '-x509', '-newkey', 'rsa:3072', '-sha256',
               '-noenc', '-days', '1095', '-subj', '/CN=RetroVault private ' + role,
               '-addext', 'basicConstraints=critical,CA:FALSE',
               '-addext', 'keyUsage=critical,digitalSignature',
               '-addext', 'extendedKeyUsage=' + role + 'Auth',
               '-keyout', str(key), '-out', str(cert)]
    if role == 'server':
        command.extend(['-addext', 'subjectAltName=IP:127.0.0.1'])
    subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True,
                   env={'LANG': 'C', 'PATH': '/usr/bin:/bin'}, timeout=30)
    return file_guard.read(cert, 8192), file_guard.read(key, 8192)


def units(connection):
    listener = f"""[Unit]
Description=RetroVault private core downloads on this computer

[Socket]
ListenStream=127.0.0.1:{connection.port}
Accept=yes
MaxConnections=4
TriggerLimitIntervalSec=10s
TriggerLimitBurst=120

[Install]
WantedBy=sockets.target
"""
    service = f"""[Unit]
Description=One verified RetroVault core transfer

[Service]
ExecStart=/usr/bin/python3 -I -S -B %h/.local/share/{SOURCE}/serve.py {_sha(_encode(asdict(connection)))}
StandardInput=socket
StandardOutput=journal
StandardError=journal
SyslogIdentifier={SOURCE}
UMask=0077
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX
RestrictSUIDSGID=yes
LockPersonality=yes
LimitCORE=0
TasksMax=4
MemoryMax=192M
MemorySwapMax=0
RuntimeMaxSec=40s
TimeoutStopSec=2s
"""
    return {LISTENER: listener.encode('ascii'), SERVICE: service.encode('ascii')}


def _paths():
    root = data_home()
    if root != Path.home()/'.local/share' or os.geteuid() == 0 or os.getuid() != os.geteuid():
        raise ValueError('Use the ordinary desktop account with its normal data location.')
    return root/SOURCE, core_source.access_home(), root/'systemd/user'


def _handler():
    return file_guard.read(Path(__file__).with_name('serve_managed_core.py'), 64 * 1024)


def prepare(pins, port):
    root, access, unit_dir = _paths()
    if not 1024 <= port <= 65535:
        raise ValueError('Expected an unprivileged port.')
    for target in (root, access, unit_dir/LISTENER, unit_dir/SERVICE):
        try:
            target.lstat()
        except FileNotFoundError:
            continue
        raise FileExistsError('Preserve the existing source and inspect it first: ' + str(target))
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', port))
    for artifact in pins.values():
        _input(artifact)
    inventory = _inventory(pins)
    with TemporaryDirectory(prefix='.core-cert-', dir=data_home()) as scratch:
        server, server_key = _certificate(Path(scratch), 'server')
        client, client_key = _certificate(Path(scratch), 'client')
    connection = core_source.Connection(port, _sha(server), _sha(client), _sha(inventory))
    shared = {'server.pem': server, 'client.pem': client, 'inventory.json': inventory,
              'connection.json': _encode(asdict(connection))}
    # Publish credentials last, after the entire independent store is readable.
    with file_guard.directory(data_home()) as parent:
        with parent.child(SOURCE, create=True, exclusive=True) as folder:
            for name, data in {**shared, 'server-key.pem': server_key, 'serve.py': _handler()}.items():
                folder.write(name, data, expected=None, mode=0o600)
            for digest, artifact in pins.items():
                with folder.child(digest, create=True, exclusive=True) as sub:
                    sub.write(artifact.filename, _input(artifact), expected=None, mode=0o600)
                os.fsync(folder.fd)
        with file_guard.directory(unit_dir, create=True) as unit:
            for name, data in units(connection).items():
                unit.write(name, data, expected=None, mode=0o600)
        with parent.child(access.name, create=True, exclusive=True) as checkout:
            for name, data in {'client-key.pem': client_key, **shared}.items():
                checkout.write(name, data, expected=None, mode=0o600)
        os.fsync(parent.fd)


def verify(pins):
    root, access, unit_dir = _paths()
    inventory = _inventory(pins)
    with file_guard.directory(access) as client, file_guard.directory(root) as server:
        pair = core_source.Connection.load(client)
        if (core_source.Connection.load(server) != pair or _sha(inventory) != pair.inventory
                or server.read('serve.py', 65536) != _handler()):
            raise ValueError('Source metadata or server code mismatch.')
        pair.credentials()
        public = {'client.pem', 'server.pem', 'inventory.json', 'connection.json'}
        if (set(os.listdir(client.fd)) != public | {'client-key.pem'}
                or set(os.listdir(server.fd)) != public | {'server-key.pem', 'serve.py'} | set(pins)):
            raise ValueError('Unexpected source entries.')
        for name in public:
            if server.read(name, 262144) != client.read(name, 262144):
                raise ValueError('Source pairing mismatch.')
        if (server.read('inventory.json', 262144) != inventory
                or server.read('connection.json', 512) != _encode(asdict(pair))):
            raise ValueError('Incorrect inventory or connection.')
        for folder, role in ((server, 'server'), (client, 'client')):
            for name in public | {role+'-key.pem'}:
                core_source._protected(folder.info(name))
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.load_cert_chain(folder.path/(role+'.pem'), folder.path/(role+'-key.pem'))
        for digest, artifact in pins.items():
            with server.child(digest) as sub:
                core_source._protected(os.fstat(sub.fd))
                if set(os.listdir(sub.fd)) != {artifact.filename}:
                    raise ValueError('Unexpected object folder contents.')
                core_source._protected(sub.info(artifact.filename))
                data = sub.read(artifact.filename, artifact.size)
                if len(data) != artifact.size or _sha(data) != digest:
                    raise ValueError('Private object verification failed.')
        for name, data in units(pair).items():
            if file_guard.read(unit_dir/name, 8192) != data:
                raise ValueError('The installed user unit differs: ' + name)
        return {'objects': len(pins), 'bytes': sum(pin.size for pin in pins.values()),
                'inventory': pair.inventory, 'server': pair.server, 'base': pair.base,
                'handler': _sha(_handler()), 'units': {n: _sha(v) for n, v in units(pair).items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(required=True, dest='action')
    command.add_parser('prepare').add_argument('--port', required=True, type=int)
    command.add_parser('verify')
    args = parser.parse_args()
    os.umask(0o077)
    pins = catalog()
    if args.action == 'prepare':
        prepare(pins, args.port)
    print(json.dumps(verify(pins), indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
