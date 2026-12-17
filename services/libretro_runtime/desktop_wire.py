"""Single-reader, single-writer frames over one transient service's private pipes."""
from hashlib import sha256
import os
import select
import struct

from .library_admission import canonical, document
from .library_stream import remaining
from .models import Limits
from .save_limits import MAX_SRAM_BYTES, MAX_STATE_BYTES

_LIMIT = Limits()
_CAP = 8192
_MAX = {'STARTUP': MAX_SRAM_BYTES, 'STATE': MAX_STATE_BYTES, 'RESULT': MAX_STATE_BYTES,
        'CLOSED': MAX_SRAM_BYTES, 'FRAME': 3 * _LIMIT.width * _LIMIT.height + 4 * _LIMIT.audio_frames}
_TYPES = {'HELD', 'CHECK', 'CHECKED', 'READY', 'START', 'INPUT', 'STOP', 'FAULT', *_MAX}


def write_all(fd, data, deadline):
    view = memoryview(data)
    while view:
        if not select.select([], [fd], [], remaining(deadline))[1]:
            raise TimeoutError('Desktop worker write expired')
        n = os.write(fd, view[:65536])
        if n <= 0:
            raise ConnectionError('Desktop worker stopped reading')
        view = view[n:]
    remaining(deadline)


def _read(fd, count, deadline):
    out = bytearray()
    while len(out) < count:
        if not select.select([fd], [], [], remaining(deadline))[0]:
            raise TimeoutError('Desktop worker read expired')
        part = os.read(fd, min(65536, count - len(out)))
        if not part:
            raise ConnectionError('Desktop worker stream ended prematurely')
        out.extend(part)
    remaining(deadline)
    return bytes(out)


def _check(kind, fields, count):
    if (type(kind) is not str or kind not in _TYPES or type(fields) is not dict or
            type(count) is not int or not 0 <= count <= _MAX.get(kind, 0)):
        raise ValueError('Invalid worker message or size')


class Wire:
    def __init__(self, reader_fd, writer_fd):
        self.reader, self.writer = reader_fd, writer_fd
        for fd in (reader_fd, writer_fd):
            os.set_blocking(fd, False)
        self.sent = self.received = 0
        self.failed = False

    def ready(self):
        return bool(select.select([self.reader], [], [], 0)[0])

    def send(self, kind, fields, deadline_ns, payload=b''):
        if self.failed or type(payload) is not bytes:
            raise ValueError('Invalid payload or spent worker stream')
        try:
            _check(kind, fields, len(payload))
            raw = canonical(dict(kind=kind, seq=self.sent + 1, fields=fields, size=len(payload),
                                 sha256=sha256(payload).hexdigest()))
            if len(raw) > _CAP:
                raise ValueError('Worker metadata too large')
            write_all(self.writer, struct.pack('!I', len(raw)) + raw, deadline_ns)
            write_all(self.writer, payload, deadline_ns)
            self.sent += 1
        except BaseException:
            self.failed = True
            raise

    def receive(self, deadline_ns):
        if self.failed:
            raise ConnectionError('Spent worker stream')
        try:
            size, = struct.unpack('!I', _read(self.reader, 4, deadline_ns))
            if not 0 < size <= _CAP:
                raise ValueError('Invalid worker header length')
            row = document(_read(self.reader, size, deadline_ns), _CAP)
            if (row.keys() != {'kind', 'seq', 'fields', 'size', 'sha256'}
                    or type(row['seq']) is not int or row['seq'] != self.received + 1):
                raise ValueError('Invalid or out-of-order worker message')
            _check(row['kind'], row['fields'], row['size'])
            data = _read(self.reader, row['size'], deadline_ns)
            if row['sha256'] != sha256(data).hexdigest():
                raise ValueError('Worker payload digest differs')
            self.received += 1
            return row['kind'], row['fields'], data
        except BaseException:
            self.failed = True
            raise
