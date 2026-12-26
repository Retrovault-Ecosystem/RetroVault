"""Disc sets inside ZIP or 7z. Inventory first, copy only the chosen set on Play.

Archive names never become extractor arguments for a destination directory.
A normal arcade ZIP or a single managed 7z cartridge stays on its old path.
"""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import stat
import struct
from time import monotonic
from zipfile import BadZipFile, ZipFile
from zlib import crc32, error as CompressionError

from config.paths import cache_home
from services.file_guard import directory, regular
from services.retroarch.archive_runtime import ArchiveRuntime, _Member
from .media_formats import FORMATS, PLAYLISTS, folder_hint
from .media_sets import (MAX_MEDIA, _TRACK_TYPES, _numbered, _part, _stamp, collect_media,
                         safe_path)


_LIMIT = 16 << 30
_TEXT_BUDGET = 2 << 20
_INDEX_LIMIT = 4 << 20
_MAX_FILES = 8192
_EXTENSIONS = FORMATS | PLAYLISTS | _TRACK_TYPES
# Unlabelled binary blobs in an archive often belong to an arcade board.
_IDENTIFIERS = (FORMATS | PLAYLISTS) - {'.bin', '.img', '.do', '.po', '.dup', '.mdf', '.dim', '.nib', '.ima'}


class _DiskRuntime(ArchiveRuntime):
    PLAYABLE_EXTENSIONS = ArchiveRuntime.PLAYABLE_EXTENSIONS | _TRACK_TYPES


def _zip_index(stream, size):
    # Bound central-directory allocation before ZipFile reads the metadata.
    stream.seek(max(0, size - 65557))
    tail = stream.read(65557)
    offset = tail.rfind(b'PK\x05\x06')
    if offset < 0 or len(tail)-offset < 22:
        return None
    number, start, count, total, length, position, comment = struct.unpack_from('<4H2IH',tail,offset+4)
    if (number or start or count != total or total > _MAX_FILES or length > _INDEX_LIMIT
            or offset+22+comment != len(tail) or position + length != size-22-comment):
        return None
    return ZipFile(stream, 'r')


def _zip_members(archive):
    seen, files = set(), {}
    for info in archive.infolist():
        name = info.filename
        if name in seen or info.orig_filename != name:
            raise ValueError('Duplicate or invalid names in the game archive.')
        seen.add(name)
        if (info.is_dir() or not ArchiveRuntime._member_is_safe(name)
                or info.flag_bits & 1 or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                or info.compress_type not in (0, 8)
                or not 0 < info.file_size <= _LIMIT):
            continue
        if Path(name).suffix.lower() in _EXTENSIONS or ArchiveRuntime.playable_name(name):
            files[name] = _Member(info.file_size, info.CRC)
    return files


class _Bundle:
    def __init__(self, source, control):
        self.source, self.control = source, control
        self.budget = _TEXT_BUDGET
        self.archive = self.runtime = None
        self.before = _stamp(source)
        self.entries = {}
        self.cache = {}

    def info(self, path):
        name = path.relative_to(self.source).as_posix()
        entry = self.entries.get(name)
        return (self.source, name, entry.size, entry.crc) if entry else (self.source, name, 0, None)

    def bind(self, media):
        member = media.anchor.relative_to(self.source).as_posix()
        return replace(media, anchor=self.source, stamps=((self.source, self.before),), member=member,
                       packed=tuple(item for _, item in media.stamps))

    def deliver(self, name, write, *, seconds=120):
        entry = self.entries[name]
        count = checksum = 0

        def collect(data):
            nonlocal count, checksum
            count += len(data)
            if count > entry.size:
                raise ValueError('Game archive entry exceeds its declared size.')
            checksum = crc32(data, checksum)
            written = write(data)
            if written is not None and written != len(data):
                raise OSError('Incomplete disk copy.')
        if self.archive is not None:
            deadline = monotonic() + seconds
            with self.archive.open(name) as stream:
                for data in iter(lambda: stream.read(256 << 10), b''):
                    if self.control:
                        self.control.check()
                    if monotonic() > deadline:
                        raise TimeoutError('Reading the selected disk took too long.')
                    collect(data)
        else:
            self.runtime._stream(self.source, ['x', '-so', '-i!' + name], entry.size,
                                 collect, seconds, self.control)
        if entry.crc is None or not entry.matches(count, checksum):
            raise ValueError('The selected disk does not match the archive listing.')

    def text(self, path):
        if path.suffix.lower() in ('.ccd', '.mds'):
            return b''
        if path in self.cache:
            return self.cache[path]
        _, name, size, crc = self.info(path)
        if (not size or crc is None or size > min(self.budget, 256 << 10)
                or path.suffix.lower() in PLAYLISTS and size > 64 << 10
                or len(self.cache) >= MAX_MEDIA):
            raise ValueError('The track list is unavailable or too large.')
        self.budget -= size
        data = bytearray()
        self.deliver(name, data.extend, seconds=30)
        self.cache[path] = bytes(data)
        return self.cache[path]


@contextmanager
def _open(source, control=None):
    bundle = _Bundle(source, control)
    if not bundle.before or not 0 < bundle.before[2] <= _LIMIT:
        raise ValueError('The disk archive is not a readable local file.')
    if source.suffix.lower() == '.zip':
        with directory(source.parent) as root, regular(root.fd, source.name, single=False) as (stream, st):
            archive = _zip_index(stream, st.st_size)
            if archive is not None:
                with archive:
                    bundle.archive = archive
                    bundle.entries = _zip_members(archive)
                    yield bundle
            else:
                yield bundle
    else:
        bundle.runtime = _DiskRuntime()
        if not bundle.runtime.executable:
            raise ValueError('7-Zip is needed to open this set.')
        bundle.entries = bundle.runtime._list_members(source, control=control)
        yield bundle
    if _stamp(source) != bundle.before:
        raise ValueError('The game archive changed. Refresh the Library.')


def scan_archive(source, preferred, control):
    if source.suffix.lower() == '.7z':
        ext = Path(preferred or '').suffix.lower()
        if ext not in FORMATS | PLAYLISTS or ext == '.bin' and not folder_hint(source):
            return ()
    try:
        with _open(source, control) as bundle:
            members = tuple(bundle.entries)
            images = [source / name for name in members if Path(name).suffix.lower() in FORMATS | PLAYLISTS]
            if not (images and (folder_hint(source) or any(p.suffix.lower() in _IDENTIFIERS for p in images))):
                return ()
            if len(images) == 1 and source.suffix.lower() == '.7z' and images[0].suffix.lower() in ('.adf', '.st') and not _part(source):
                return ()
            if any(Path(name).suffix.lower() not in _EXTENSIONS | {'.exe'} for name in members):
                return ()  # Keep mixed cartridge collections on the existing member picker.
            sets, _ = collect_media(images, control, bundle=bundle)
            return tuple(sets.values())
    except (OSError, ValueError, BadZipFile, RuntimeError, NotImplementedError):
        if control is not None:
            control.check()
        if source.suffix.lower() != '.zip':
            raise
        return ()  # Ordinary arcade ZIPs are passed through intact.


def bundle_groups(archives):
    """Group separately packed, explicitly numbered discs without flattening either archive."""
    groups = {}
    for source, editions in archives.items():
        part = _part(source)
        if (not part or len(editions) != 1 or len(editions[0].paths) != 1
                or editions[0].problem):
            yield source, editions
            continue
        media = editions[0]
        inner = _part(media.paths[0])
        if inner and inner.order != part.order:
            yield source, (replace(media, problem='The archive and disk numbers disagree.'),)
            continue
        key = part.folder, part.title.casefold(), part.kind, media.system, media.paths[0].suffix.lower()
        groups.setdefault(key, []).append(part)
    for parts in groups.values():
        paths, missing, problem = _numbered(parts)
        images = [archives[p][0] for p in paths]
        yield paths[0], (replace(images[0], title=parts[0].title,
                                 paths=tuple(m.paths[0] for m in images), problem=problem,
                                 stamps=tuple(entry for m in images for entry in m.stamps),
                                 packed=tuple(entry for m in images for entry in m.packed),
                                 missing=missing),)


def _validate(folder, name, entry, control=None):
    # A cached extracted file is disposable. Never overwrite or trust a stale copy.
    with regular(folder.fd, name) as (stream, st):
        if st.st_size != entry.size:
            raise ValueError(f'The cached disk has changed: {name}')
        checksum = 0
        for data in iter(lambda: stream.read(512 << 10), b''):
            if control is not None:
                control.check()
            checksum = crc32(data, checksum)
        if entry.crc is None or checksum != entry.crc:
            raise ValueError(f'The cached disk no longer matches the archive: {name}')


def unpack(media, *, control=None):
    """Publish only a validated manifest of this release. No extract-all operations."""
    try:
        return _unpack(media, control)
    except (BadZipFile, CompressionError, EOFError) as exc:
        raise ValueError('The selected disk archive is unreadable or damaged.') from exc


def _unpack(media, control):
    if not media.packed:
        return media
    media.verify(for_play=True)
    if sum(item[2] for item in media.packed) > _LIMIT:
        raise ValueError('This extracted set exceeds the 16 GiB safety limit.')
    mapped, stamps = {}, []
    for source, before in media.stamps:
        prefix = sha256((str(source) + repr(before)).encode()).hexdigest()[:32]
        root = cache_home() / 'retrovault' / 'disk-files' / prefix
        with _open(source, control) as bundle:
            if bundle.before != before:
                raise ValueError('The game archive changed. Refresh the Library.')
            for owner, name, size, crc in media.packed:
                if owner != source:
                    continue
                if control is not None:
                    control.report('Preparing game files')
                path = root / name
                entry = bundle.entries.get(name)
                if (not safe_path(path) or not ArchiveRuntime._member_is_safe(name)
                        or path.suffix.lower() not in _EXTENSIONS
                        or not entry or (size, crc) != (entry.size, entry.crc)):
                    raise ValueError(f'Archive file changed or unsafe: {name}')
                with directory(path.parent, create=True) as folder:
                    if folder.info(path.name) is None:
                        space = os.fstatvfs(folder.fd)
                        if space.f_bavail * space.f_frsize < size + (128 << 20):
                            raise ValueError('Free up space before playing this disk set.')
                        with folder.writer(path.name, expected=None, mode=0o600,
                                           check=control.check if control else None) as pending:
                            bundle.deliver(name, pending.stream.write)
                    else:
                        _validate(folder, path.name, entry, control)
                    folder.check()
                    mapped[source/name] = path
                    stamps.append((path, _stamp(path)))
    media.verify(for_play=True)
    if any(path not in mapped for path in media.paths):
        raise ValueError('Not all disk images could be prepared.')
    return replace(media, paths=tuple(mapped[p] for p in media.paths), packed=(), stamps=tuple(stamps))
