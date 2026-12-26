"""One read-only HTTPS request on an inherited user socket. Standard library only."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import sys


_GET = re.compile(rb'GET /cores/([0-9a-f]{64})/([a-z0-9][a-z0-9_-]{0,63}_libretro\.so) HTTP/1\.1\r\n')
_OPEN = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK


def private(info):
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError('The core repository must be private.')


def read(folder, name, limit, digest=None):
    if '/' in name or name in ('', '.', '..'):
        raise ValueError('Invalid object name.')
    before = os.stat(name, dir_fd=folder, follow_symlinks=False)
    private(before)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not 0 < before.st_size <= limit:
        raise ValueError('Unexpected source file.')
    with os.fdopen(os.open(name, _OPEN, dir_fd=folder), 'rb') as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError('Source changed during read.')
        payload = stream.read(before.st_size + 1)
    if len(payload) != before.st_size or (digest and sha256(payload).hexdigest() != digest):
        raise ValueError('The source differs from its approved hash.')
    return payload


def request(stream, port):
    """No absolute URLs, directory indices, ranges, request bodies or second request."""
    line = stream.readline(257)
    match = _GET.fullmatch(line)
    if not match:
        return None
    expected = f'127.0.0.1:{port}'.encode('ascii')
    host = None
    budget = 8192
    for _ in range(40):
        line = stream.readline(min(2049, budget + 1))
        budget -= len(line)
        if budget < 0 or len(line) > 2048 or not line.endswith(b'\r\n'):
            return None
        if line == b'\r\n':
            return tuple(word.decode('ascii') for word in match.groups()) if host == expected else None
        name, sep, value = line[:-2].partition(b':')
        if not sep or not re.fullmatch(rb'[a-zA-Z0-9-]+', name) or b'\0' in value:
            return None
        if name.lower() == b'host':
            if host is not None:
                return None
            host = value.strip()
        if name.lower() in (b'range', b'transfer-encoding', b'content-length', b'upgrade', b'expect'):
            return None
    return None


def object_bytes(folder, inventory, item):
    if item is None:
        return None
    digest, name = item
    row = inventory.get(digest)
    if not row or row[0] != name:
        return None
    size = row[1]
    if type(size) is not int or not 0 < size <= 64 * 1024**2:
        raise ValueError('Invalid core size.')
    fd = os.open(digest, _OPEN | os.O_DIRECTORY, dir_fd=folder)
    try:
        private(os.fstat(fd))
        payload = read(fd, name, size, digest)
        if len(payload) != size:
            raise ValueError('Unexpected core size.')
        return payload
    finally:
        os.close(fd)


def serve(raw, root, pin):
    if not re.fullmatch('[a-f0-9]{64}', pin) or raw.getpeername()[0] != '127.0.0.1':
        raise ValueError('Unexpected connection.')
    fd = os.open(root, _OPEN | os.O_DIRECTORY)
    try:
        private(os.fstat(fd))
        manifest = json.loads(read(fd, 'connection.json', 512, pin))
        if raw.getsockname() != ('127.0.0.1', manifest['port']):
            raise ValueError('Unexpected listener.')
        ca = read(fd, 'client.pem', 8192, manifest['client']).decode('ascii')
        read(fd, 'server.pem', 8192, manifest['server'])
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_3
        tls.verify_mode = ssl.CERT_REQUIRED
        tls.load_verify_locations(cadata=ca)
        tls.load_cert_chain(root/'server.pem', root/'server-key.pem')
        raw.settimeout(6)
        with tls.wrap_socket(raw, server_side=True) as conn:
            if conn.getpeercert(binary_form=True) != ssl.PEM_cert_to_DER_cert(ca):
                raise ValueError('Unknown client.')
            with conn.makefile('rb') as stream:
                item = request(stream, manifest['port'])
            try:
                inventory = json.loads(read(fd, 'inventory.json', 256 * 1024, manifest['inventory']))
                payload = object_bytes(fd, inventory, item)
            except (ValueError, OSError, TypeError, KeyError):
                # Signal a definite refusal. An unannounced close can make an
                # HTTP client replay an idempotent GET on a new connection.
                conn.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                print('The requested object failed verification.', flush=True)
                return
            if payload is None:
                conn.sendall(b'HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            else:
                conn.settimeout(15)
                conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n'
                             b'Cache-Control: no-store\r\nConnection: close\r\nContent-Length: '
                             + str(len(payload)).encode('ascii') + b'\r\n\r\n')
                conn.sendall(payload)
                print('Sent', item[0], len(payload), flush=True)
            try:
                conn.settimeout(0.5)
                conn.unwrap().close()
            except OSError:
                pass
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        with socket.socket(fileno=0) as connection:
            serve(connection, Path(__file__).parent, sys.argv[1])
    except (ssl.SSLError, ConnectionError, TimeoutError):
        print('Private connection declined or interrupted.', flush=True)
    except (ValueError, OSError, KeyError, TypeError):
        sys.exit('Core source integrity or service configuration check failed.')
