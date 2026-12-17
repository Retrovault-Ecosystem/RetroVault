"""Same-target backups; never infer format compatibility or relocate saves."""
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import fcntl
import struct
import uuid
import zipfile
import zlib

from services import file_guard as guard


# These limits apply to one local cartridge recovery point. Keep the regular
# application independent of the managed worker and its storage format.
_MIB = 1024 * 1024
SAVE_LIMITS = {'sram': 8 * _MIB, 'state': 32 * _MIB}
METADATA_LIMIT = 64 * 1024
# Room for an incompressible DEFLATE stream, in addition to the raw limit.
_PACKING_OVERHEAD = 64 * 1024
_CHUNK = 64 * 1024


def _check_size(size, limit, label):
    if size > limit:
        amount = f'{limit // _MIB} MiB' if limit % _MIB == 0 else f'{limit // 1024} KiB'
        raise ValueError(f'{label} exceeds the {amount} limit.')


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate fields in save metadata.')
    return result


def decode_metadata(data):
    _check_size(len(data), METADATA_LIMIT, 'Save metadata')
    try:
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError('Invalid save metadata.') from exc
    if not isinstance(value, dict) or type(value.get('version')) is not int:
        raise ValueError('Save metadata requires an integer version.')
    return value


def encode_metadata(value):
    # All write-side fields are scalar. Reject oversized values before JSON
    # escaping, then check the actual on-disk size against the read budget.
    _check_size(sum(len(v) for v in value.values() if isinstance(v, str)),
                METADATA_LIMIT, 'Save metadata')
    data = json.dumps(value, sort_keys=True).encode('utf-8')
    _check_size(len(data), METADATA_LIMIT, 'Save metadata')
    return data


@dataclass(frozen=True)
class SaveTarget:
    path: Path
    local_file_id: str
    backend: str
    core: str
    kind: str
    runtime_sha256: str
    content_sha256: str

    def contract(self):
        if (not all(isinstance(v, str) and v for v in (self.local_file_id, self.backend, self.core))
                or not isinstance(self.kind, str) or self.kind not in SAVE_LIMITS):
            raise ValueError('Save recovery requires an unambiguous edition/backend/core/kind.')
        for value in (self.runtime_sha256, self.content_sha256):
            if (not isinstance(value, str) or len(value) != 64
                    or any(char not in '0123456789abcdef' for char in value)):
                raise ValueError('Save recovery requires verified runtime and content SHA-256.')
        result = asdict(self)
        result['path'] = str(self.path.absolute())
        return result


@contextmanager
def _open_regular(path, limit, label):
    path = Path(path)
    with guard.directory(path.parent) as folder:
        with guard.regular(folder.fd, path.name) as (handle, before):
            _check_size(before.st_size, limit, label)
            yield handle, before.st_size
        folder.check()


def _stream_save(source, size, output=None):
    """Hash the same chunks we back up, without holding a second save in RAM."""
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        block = source.read(min(_CHUNK, remaining))
        if not block:
            raise ValueError('Selected save was truncated during recovery.')
        remaining -= len(block)
        digest.update(block)
        if output is not None:
            output.write(block)
    return digest.hexdigest()


class _ZipIndex:
    """Bound the eager directory read *before* zipfile constructs ZipInfo objects."""

    def __init__(self, source):
        self._source = source
        self.seek = source.seek
        self.tell = source.tell
        self.seekable = source.seekable

    def read(self, size=-1):
        # zipfile may also search the final 65,535 bytes plus a 22-byte footer.
        if size < 0 or size > METADATA_LIMIT + 22:
            raise ValueError('Save backup directory is too large.')
        return self._source.read(size)


# The v1 writer produces two seekable entries with ordinary local ZIP headers.
_LOCAL_HEADER = struct.Struct('<4s5H3I2H')


def _member_offsets(source, bundle, limit):
    members = sorted(bundle.infolist(), key=lambda entry: entry.header_offset)
    if (sorted(entry.orig_filename for entry in members) != ['manifest.json', 'save.bin']
            or any(entry.filename != entry.orig_filename for entry in members)):
        raise ValueError('Invalid save backup members.')
    offsets = {}
    position = 0
    for entry in members:
        budget = limit if entry.filename == 'save.bin' else METADATA_LIMIT
        _check_size(entry.file_size, budget, entry.filename)
        _check_size(entry.compress_size, budget + _PACKING_OVERHEAD, 'Packed ' + entry.filename)
        if (entry.header_offset != position or entry.flag_bits & ~0x800
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or (entry.compress_type == zipfile.ZIP_STORED and entry.file_size != entry.compress_size)):
            raise ValueError('Unsupported save backup entry.')
        source.seek(position)
        header = source.read(_LOCAL_HEADER.size)
        if len(header) != _LOCAL_HEADER.size:
            raise ValueError('Truncated save backup header.')
        sig, _, flags, method, _, _, crc, packed, size, name_size, extra_size = _LOCAL_HEADER.unpack(header)
        if ((sig, flags, method, crc, packed, size) !=
                (b'PK\x03\x04', entry.flag_bits, entry.compress_type, entry.CRC, entry.compress_size, entry.file_size)
                or name_size != len(entry.filename) or source.read(name_size) != entry.filename.encode('ascii')):
            raise ValueError('Save backup header does not match its directory.')
        offsets[entry.filename] = source.tell() + extra_size
        position = offsets[entry.filename] + packed
    if position != bundle.start_dir:
        raise ValueError('Inconsistent save backup layout.')
    return offsets


def _read_member(source, entry, offset):
    # ZipExtFile clips output to the declared size. Check actual DEFLATE EOF
    # and the extra byte ourselves, including when a prefix has a valid CRC.
    source.seek(offset)
    decoder = zlib.decompressobj(-zlib.MAX_WBITS) if entry.compress_type == zipfile.ZIP_DEFLATED else None
    data = bytearray()
    remaining = entry.compress_size
    while remaining:
        block = source.read(min(_CHUNK, remaining))
        if not block:
            raise ValueError('Truncated save backup.')
        remaining -= len(block)
        if decoder is None:
            data.extend(block)
            continue
        while block:
            budget = min(_CHUNK, entry.file_size - len(data) + 1)
            data.extend(decoder.decompress(block, budget))
            if decoder.unused_data or len(data) > entry.file_size:
                raise ValueError('Compressed save exceeds its declared size.')
            block = decoder.unconsumed_tail
    if (len(data) != entry.file_size or (decoder is not None and not decoder.eof)
            or zlib.crc32(data) != entry.CRC):
        raise ValueError('Damaged save backup member.')
    return data


def _restore_payload(backup, contract):
    limit = SAVE_LIMITS[contract['kind']]
    # Two packed members (each with expansion allowance) plus ZIP metadata.
    max_archive = limit + 2 * METADATA_LIMIT + 2 * _PACKING_OVERHEAD
    mismatch = 'Backup does not match this edition, backend, runtime and destination.'
    try:
        with _open_regular(backup, max_archive, 'Save backup') as (source, size):
            with zipfile.ZipFile(_ZipIndex(source)) as bundle:
                offsets = _member_offsets(source, bundle, limit)
                _check_size(size - sum(m.compress_size for m in bundle.infolist()),
                            METADATA_LIMIT, 'Save backup headers')
                manifest = decode_metadata(_read_member(
                    source, bundle.getinfo('manifest.json'), offsets['manifest.json']))
                digest = manifest.pop('sha256', None)
                if manifest != {**contract, 'version': 1} or not isinstance(digest, str):
                    raise ValueError(mismatch)
                payload = _read_member(source, bundle.getinfo('save.bin'), offsets['save.bin'])
                if digest != hashlib.sha256(payload).hexdigest():
                    raise ValueError(mismatch)
                return payload
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError, struct.error) as exc:
        raise ValueError('Invalid or unsupported save backup.') from exc


def _verify_backup(stream, size, manifest, save_size):
    """Check the written safety copy against the live source before publishing it."""
    _check_size(size, save_size + 2 * METADATA_LIMIT, 'Written backup')
    try:
        with zipfile.ZipFile(_ZipIndex(stream)) as bundle:
            offsets = _member_offsets(stream, bundle, save_size)
            entry = bundle.getinfo('save.bin')
            if (entry.compress_type != zipfile.ZIP_STORED or entry.file_size != save_size
                    or size - sum(m.compress_size for m in bundle.infolist()) > METADATA_LIMIT
                    or _read_member(stream, bundle.getinfo('manifest.json'), offsets['manifest.json'])
                    != encode_metadata(manifest)):
                raise guard.Changed('Written backup does not match the selected save')
            with bundle.open(entry) as source:
                if _stream_save(source, save_size) != manifest['sha256'] or source.read(1):
                    raise guard.Changed('Written backup contents changed')
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError, struct.error) as exc:
        raise guard.Changed('Cannot verify the written backup') from exc


class SaveRecovery:
    """All operations share the process owner's lock with launch and Stop.

    Callers supply one inspected target, never a directory/wildcard or guessed
    legacy destination. Backups are same-target, same-runtime recovery points.
    """
    def __init__(self, session, backup_root):
        self.session = session
        self.backup_root = Path(backup_root).absolute()

    def inspect(self, target):
        with self.session.idle_file_access():
            contract = target.contract()
            with _open_regular(target.path, SAVE_LIMITS[target.kind], 'Selected save') as (handle, size):
                return {**contract, 'size': size, 'sha256': _stream_save(handle, size)}

    def _backup(self, target, folder, source, current):
        manifest = {**target.contract(), 'version': 1}
        _check_size(current.st_size, SAVE_LIMITS[target.kind], 'Selected save')
        encode_metadata({**manifest, 'sha256': '0' * 64})

        def check_source():
            folder.check()
            folder.verify(target.path.name, current)
            guard.require(target.path.name, current, os.fstat(source.fileno()))

        def check_backup(stream, size):
            _verify_backup(stream, size, manifest, current.st_size)

        check_source()
        name = uuid.uuid4().hex + '.rvsave'
        with guard.directory(self.backup_root, create=True) as backups:
            with backups.writer(name, expected=None, check=check_source, validate=check_backup,
                                prefix='.save-') as pending:
                with zipfile.ZipFile(pending.stream, 'w') as bundle:
                    with bundle.open('save.bin', 'w') as output:
                        manifest['sha256'] = _stream_save(source, current.st_size, output)
                    bundle.writestr('manifest.json', encode_metadata(manifest))
            return backups.path / name, pending.published, backups.original

    def backup(self, target):
        with self.session.idle_file_access(), guard.directory(target.path.parent, lock=fcntl.LOCK_SH) as folder:
            with guard.regular(folder.fd, target.path.name) as (source, current):
                path, _, _ = self._backup(target, folder, source, current)
                return path

    def restore(self, target, backup, *, confirm=None):
        """Pin the selected file through confirmation without blocking a launch."""
        path = Path(target.path).absolute()
        with guard.directory(path.parent) as folder, ExitStack() as pinned:
            with self.session.idle_file_access():
                contract = target.contract()
                source, current = pinned.enter_context(guard.regular(folder.fd, path.name))
                _check_size(current.st_size, SAVE_LIMITS[target.kind], 'Selected save')
                payload = _restore_payload(backup, contract)

            # Never hold the session or directory lock while showing a dialog.
            if confirm is not None and confirm(current.st_size, len(payload)) is not True:
                return None

            with self.session.idle_file_access():
                fcntl.flock(folder.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                safety, saved, location = self._backup(target, folder, source, current)
                pinned.close()  # Last check of the still-open original save.

                def check_safety():
                    with guard.directory(safety.parent) as parent:
                        if parent.original != location:
                            raise guard.Changed('Safety backup directory changed')
                        parent.verify(safety.name, saved)

                warning = ''
                with folder.writer(path.name, expected=current, prefix='.save-', check=check_safety,
                                   digest=hashlib.sha256(payload).digest()) as pending:
                    handle = pending.stream
                    if handle.write(payload) != len(payload):
                        raise OSError('Incomplete restore write')
                    try:
                        os.fchmod(handle.fileno(), current.st_mode & 0o777)
                    except OSError as exc:
                        warning = str(exc)
                return {'restored': str(path), 'safety_backup': str(safety), 'permission_warning': warning}
