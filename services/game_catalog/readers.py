"""Bounded readers for game facts, image references and Libretro database metadata.

No media URLs, executable names, arguments, scripts or destination paths from an
input file are ever run or interpreted. The database never contains game bytes.
"""
from contextlib import contextmanager
from hashlib import sha1
from io import BytesIO
from pathlib import Path
import struct
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile

from .pins import DATABASES

XML_LIMITS = {'Metadata.xml': 1024 << 20, 'Mame.xml': 160 << 20, 'Platforms.xml': 16 << 20, 'Files.xml': 96 << 20}
MAX_ARCHIVE = 224 << 20
GAME_FIELDS = {
    'Game': frozenset(('DatabaseID', 'Platform', 'Name', 'ReleaseYear', 'ReleaseDate', 'Developer', 'ReleaseType')),
    'GameAlternateName': frozenset(('DatabaseID', 'AlternateName', 'Region')),
    'GameImage': frozenset(('DatabaseID', 'FileName', 'Type', 'Region', 'CRC32')),
    'MameFile': frozenset(('Name', 'Source', 'FileName', 'IsNonArcade', 'Year', 'Publisher',
                           'IsHack', 'IsPrototype', 'IsBootleg')),
    'Platform': frozenset(('Name', 'Category', 'Manufacturer')),
}


@contextmanager
def archive(path):
    """Stream by name. Never unpack any member, even in a temporary directory."""
    if Path(path).stat().st_size > MAX_ARCHIVE:
        raise ValueError('The directory download was too large.')
    with _verified_zip(path) as z:
        yield z


@contextmanager
def archive_bytes(raw):
    """Apply the same limits to an already bounded, detached metadata download."""
    if not isinstance(raw, (bytes, bytearray)) or not 0 < len(raw) <= MAX_ARCHIVE:
        raise ValueError('The directory download had an unexpected size.')
    with BytesIO(raw) as stream, _verified_zip(stream) as z:
        yield z


@contextmanager
def _verified_zip(path):
    try:
        with ZipFile(path) as z:
            seen = set()
            for entry in z.infolist():
                name = entry.filename
                if (name not in XML_LIMITS or name in seen or entry.file_size > XML_LIMITS[name]
                        or entry.flag_bits & 1 or entry.compress_type not in (0, 8)):
                    raise ValueError('Unexpected game directory member.')
                seen.add(name)
            if 'Metadata.xml' not in seen:
                raise ValueError('Missing game index.')
            yield z
    except (BadZipFile, expat.ExpatError, EOFError, RuntimeError) as exc:
        raise ValueError('The downloaded game directory was incomplete or unreadable.') from exc


def entries(stream, fields=GAME_FIELDS):
    """Incremental parsing, no DTDs, entity expansion or arbitrary nested records."""
    parser = expat.ParserCreate('UTF-8')
    parser.buffer_text = True
    parser.buffer_size = 8192
    pending = []
    depth = 0
    kind = ''
    key = ''
    row = {}

    def reject(*_):
        raise ValueError('Unexpected game directory structure.')

    def start(tag, attrs):
        nonlocal depth, kind, key
        depth += 1
        if depth > 3 or (depth == 1 and tag != 'LaunchBox'):
            reject()
        if depth == 2:
            kind = tag
        if depth == 3 and tag in fields.get(kind, ()):
            if tag in row:
                reject()
            key = tag
            row[key] = ''

    def end(_):
        nonlocal depth, key, row, kind
        if depth == 3:
            key = ''
        elif depth == 2:
            if kind in fields:
                pending.append((kind, row))
            kind, row = '', {}
        depth -= 1

    def characters(text):
        if key:
            if len(text) + len(row[key]) > 8192:
                reject()
            row[key] += text

    parser.StartDoctypeDeclHandler = parser.ExternalEntityRefHandler = reject
    parser.EntityDeclHandler = reject
    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler = characters
    while raw := stream.read(131072):
        parser.Parse(raw, False)
        yield from pending
        pending.clear()
    parser.Parse(b'', True)
    yield from pending


def blob_id(data):
    return sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest()


def verify_database(system, raw):
    size, digest = DATABASES[system]
    if len(raw) != size or blob_id(raw) != digest:
        raise ValueError(f'The {system} list does not match the Systems snapshot.')


class _RDB:
    """The small MessagePack subset in Libretro's RARCHDB snapshot."""
    def __init__(self, raw):
        self.data = raw
        self.pos = 16

    def take(self, n):
        if n > 1048576 or self.pos + n > len(self.data):
            raise ValueError('Incomplete database value.')
        start = self.pos
        self.pos += n
        return self.data[start:self.pos]

    def number(self, size):
        return int.from_bytes(self.take(size), 'big')

    def read(self, depth=0):
        if self.pos >= len(self.data):
            raise ValueError('Incomplete database record.')
        tag = self.data[self.pos]
        self.pos += 1
        if tag < 0x80:
            return tag
        if tag >= 0xe0:
            return tag - 256
        if tag == 0xc0:
            return None
        if 0x80 <= tag < 0x90 or tag in (0xde, 0xdf):
            size = tag & 15 if tag < 0x90 else self.number(2 if tag == 0xde else 4)
            if depth or size > 96:
                raise ValueError('Invalid database record.')
            result = {}
            for _ in range(size):
                name = self.read(1)
                # The official databases repeat serial for many optical discs.
                # We don't use serials. Never resolve duplicate title/ROM keys
                # by silently accepting the last copy.
                if not isinstance(name, str) or (name in result and name != 'serial'):
                    raise ValueError('Invalid database field.')
                result[name] = self.read(1)
            return result
        if 0xa0 <= tag < 0xc0 or 0xd9 <= tag <= 0xdb:
            size = tag & 31 if tag < 0xc0 else self.number(1 << (tag - 0xd9))
            return self.take(size).decode('utf-8', 'replace')
        if 0xc4 <= tag <= 0xc6:
            return self.take(self.number(1 << (tag - 0xc4)))
        if 0xcc <= tag <= 0xd3:
            return int.from_bytes(self.take(1 << ((tag - 0xcc) % 4)), 'big', signed=tag >= 0xd0)
        if tag in (0xc2, 0xc3):
            return tag == 0xc3
        raise ValueError(f'Unsupported database type {tag:#x}.')


def records(raw):
    if not raw.startswith(b'RARCHDB\0') or len(raw) < 17:
        raise ValueError('Invalid database header.')
    end, = struct.unpack_from('>Q', raw, 8)
    if not 17 <= end < len(raw) or raw[end-1] != 0xc0:
        raise ValueError('Invalid database boundary.')
    stream = _RDB(raw)
    count = 0
    while stream.pos < end - 1:
        record = stream.read()
        if not isinstance(record, dict):
            raise ValueError('Unexpected game record.')
        count += 1
        yield record
    if stream.pos != end - 1 or stream.read() is not None or stream.read() != {'count': count} or stream.pos != len(raw):
        raise ValueError('The game list was incomplete.')
