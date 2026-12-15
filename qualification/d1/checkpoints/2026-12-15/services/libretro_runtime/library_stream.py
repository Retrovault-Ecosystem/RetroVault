"""Bounded, single-use Library records over an already authenticated byte stream.

The stream never selects an executable, a path, or a peer. Every message binds
a one-use run ticket, direction, sequence, type, length and payload digest.
Packets between the observer and the private worker stay on their own sockets.
"""

import os
import select
import struct
import time

from .launch_boundary import hex_digest
from .library_admission import canonical, document
from .save_limits import MAX_STATE_BYTES, MAX_SRAM_BYTES
from .worker_persistence import SavePayload

_HEADER = struct.Struct('!I')
_METADATA = 16384
_MAX = {'STARTUP': MAX_SRAM_BYTES, 'STATE': MAX_STATE_BYTES, 'RESULT': MAX_STATE_BYTES,
        'TERMINAL': MAX_SRAM_BYTES}
_FROM_LIBRARY = frozenset(('RESERVE', 'STARTUP', 'STATE', 'STOP', 'CHECKPOINT', 'FINALIZE'))
_FROM_MANAGER = frozenset(('BOUND', 'PLAYING', 'RESULT', 'STOPPING', 'OBSERVED', 'TERMINAL', 'RELEASED'))


def remaining(deadline_ns):
    left = deadline_ns - time.monotonic_ns()
    if left <= 0:
        raise TimeoutError('Library stream deadline expired')
    return left / 1_000_000_000


def result_fields(result):
    return {key: getattr(result, key) for key in ('operation', 'slot', 'sequence', 'request_sha256', 'status')}


class LibraryStream:
    """One owner with nonblocking descriptors. A partial send or read is final."""

    def __init__(self, reader, writer, ticket_sha256, *, manager=False):
        if (not hex_digest(ticket_sha256) or type(manager) is not bool or
                any(type(fd) is not int or fd < 0 for fd in (reader, writer))):
            raise ValueError('A pinned Library stream is required')
        self.reader, self.writer = reader, writer
        self.ticket = ticket_sha256
        self.outgoing, self.incoming = (_FROM_MANAGER, _FROM_LIBRARY) if manager else (_FROM_LIBRARY, _FROM_MANAGER)
        self.sent = self.received = 0
        self.failed = False
        for fd in (reader, writer):
            os.set_blocking(fd, False)

    def ready(self):
        return bool(select.select([self.reader], [], [], 0)[0])

    def _read(self, size, deadline):
        raw = bytearray()
        while len(raw) < size:
            if not select.select([self.reader], [], [], remaining(deadline))[0]:
                raise TimeoutError('Library read timed out')
            block = os.read(self.reader, min(65536, size - len(raw)))
            if not block:
                raise ConnectionError('Manager stream closed before record completion')
            raw.extend(block)
        remaining(deadline)
        return bytes(raw)

    def _write(self, raw, deadline):
        data = memoryview(raw)
        while data:
            if not select.select([], [self.writer], [], remaining(deadline))[1]:
                raise TimeoutError('Library write timed out')
            count = os.write(self.writer, data[:65536])
            if count <= 0:
                raise OSError('Library stream write did not advance')
            data = data[count:]
        remaining(deadline)

    def send(self, kind, fields, deadline, payload=None):
        if self.failed:
            raise ConnectionError('Library stream is spent')
        self.failed = True
        if kind not in self.outgoing or type(fields) is not dict or self.sent >= 512:
            raise ValueError('Invalid outbound Library message')
        if payload is not None:
            if type(payload) is not SavePayload:
                raise ValueError('Expected typed Library save bytes')
            payload.validate(_MAX.get(kind, 0))
        raw = canonical({'version': 1, 'ticket': self.ticket, 'sequence': self.sent + 1, 'kind': kind,
                         'fields': fields, 'size': payload.size if payload else 0,
                         'sha256': payload.sha256 if payload else None})
        if len(raw) > _METADATA:
            raise ValueError('Library metadata exceeds its bound')
        self._write(_HEADER.pack(len(raw)) + raw, deadline)
        if payload:
            self._write(payload.data, deadline)
        self.sent += 1
        self.failed = False

    def receive(self, kinds, deadline):
        if self.failed:
            raise ConnectionError('Library stream is spent')
        self.failed = True
        length, = _HEADER.unpack(self._read(_HEADER.size, deadline))
        if not 0 < length <= _METADATA or self.received >= 512:
            raise ValueError('Library frame or message count exceeds its bound')
        row = document(self._read(length, deadline), _METADATA)
        if (row.keys() != {'version', 'ticket', 'sequence', 'kind', 'fields', 'size', 'sha256'}
                or type(row['version']) is not int or row['version'] != 1 or row['ticket'] != self.ticket
                or type(row['sequence']) is not int or row['sequence'] != self.received + 1
                or type(row['kind']) is not str or row['kind'] not in self.incoming or row['kind'] not in kinds
                or type(row['fields']) is not dict or type(row['size']) is not int
                or not 0 <= row['size'] <= _MAX.get(row['kind'], 0)):
            raise ValueError('Unexpected Library frame, sequence, or ticket')
        payload = None
        if row['size']:
            if not hex_digest(row['sha256']):
                raise ValueError('Missing Library payload digest')
            payload = SavePayload(self._read(row['size'], deadline), row['size'], row['sha256'])
            payload.validate(_MAX[row['kind']])
        elif row['sha256'] is not None:
            raise ValueError('Spurious empty Library payload digest')
        self.received += 1
        self.failed = False
        return row['kind'], row['fields'], payload
