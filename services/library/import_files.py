"""Library arcade identification and import checks for companion files.

No game execution, writes or remote lookups. File presence only means an
exact, readable, nonempty regular file was observed in the indicated folder.
"""
from dataclasses import dataclass
from functools import lru_cache
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import stat
from zipfile import BadZipFile

from services.file_guard import directory, read, regular
from services.retroarch.archive_runtime import ArchiveRuntime
from .system_files import SystemFiles


@dataclass(frozen=True, slots=True)
class NeededFile:
    name: str
    purpose: str
    status: str
    location: str
    note: str = ''

    def description(self):
        return '\n'.join(filter(None, (f'{self.status}  ·  {self.name}', self.purpose,
                                       self.location, self.note)))


def _local_name(value):
    """Normalize harmless cue separators, never follow absolute or parent references."""
    value = value.replace('\\', '/')
    if value.startswith(('/', '~')) or ':' in value or len(value) > 1024:
        return None
    name = '/'.join(part for part in value.split('/') if part not in ('', '.'))
    if ArchiveRuntime._member_is_safe(name):
        return name
    return None


def _presence(path):
    try:
        with directory(path.parent) as folder, regular(folder.fd, path.name, single=False) as (_, st):
            return 'Found' if st.st_size else 'Check'
    except FileNotFoundError:
        return 'Missing'
    except (OSError, ValueError):
        return 'Check'


def _lines(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = data.decode('utf-16')
    else:
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1252')
    if '\x00' in text:
        raise ValueError('Not a text descriptor.')
    return text.splitlines()


def cue_tracks(data):
    names = {}
    for line in _lines(data):
        line = line.strip()
        if not re.match(r'FILE\b', line, re.I):
            continue
        match = re.fullmatch(r'FILE\s+(?:"([^"]+)"|([^"\s]+))\s+[a-z0-9_]+', line, re.I)
        if not match:
            raise ValueError('Invalid track line.')
        names[match[1] or match[2]] = None
        if len(names) > 256:
            raise ValueError('Excessive number of tracks.')
    if not names:
        raise ValueError('No named tracks.')
    return tuple(names)


@lru_cache(maxsize=1)
def _arcade_data():
    # Built by scripts/build_arcade_requirements.py. No user-supplied paths.
    raw = read(Path(__file__).with_name('arcade_files.json.gz'), 768 << 10, single=False)
    with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
        decoded = stream.read(4 << 20)
    if sha256(decoded).hexdigest() != '4eb2c86dc75431b13039711568bd461d5fe0168015a31ac8e9cb5bf17e48dbf4':
        raise ValueError('Arcade file index changed.')
    return json.loads(decoded)


def _arcade_index():
    return _arcade_data()['sets']


def fbneo_qsound_set(rom):
    """Match a complete Capcom set by directory, without extracting anything.

    Only a routing hint. The emulator still has to validate the actual chips.
    An unrelated, incomplete or ambiguous ZIP must not select another core.
    """
    from .disk_archives import _zip_index

    path = Path(rom)
    if path.suffix.casefold() != '.zip':
        return False
    try:
        expected = _arcade_data()['fbneo_qsound'].get(path.stem.casefold())
        if not expected:
            return False
        with directory(path.parent) as folder, regular(folder.fd, path.name, single=False) as (stream, info):
            archive = _zip_index(stream, info.st_size)
            if archive is None:
                return False
            with archive:
                members = archive.infolist()
                if not 0 < len(members) <= 128:
                    return False
                entries = []
                for item in members:
                    if (item.orig_filename != item.filename or not ArchiveRuntime._member_is_safe(item.filename)
                            or item.flag_bits & 1 or item.compress_type not in (0, 8)
                            or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)):
                        return False
                    entries.append((item.filename.casefold(), item.file_size, item.CRC))
            folder.verify(path.name, info)
            folder.check()
        payload = json.dumps(sorted(entries), separators=(',', ':')).encode()
        return sha256(payload).hexdigest() == expected
    except (BadZipFile, EOFError, OSError, ValueError, NotImplementedError):
        return False


def arcade_core(rom, current):
    """Keep explicit paths and working MAME layouts. Never retry a failed launch."""
    if current not in ('mame_libretro.so', 'fbneo_libretro.so'):
        return current
    path = Path(rom)
    if fbneo_qsound_set(path) and not any(
            _presence(path.parent / filename) == 'Found'
            for filename in ('qsound_hle.zip', 'qsound_hle.7z', 'qsound.zip', 'qsound.7z',
                             'qsound_hle/dl-1425.bin', 'qsound/dl-1425.bin', 'dl-1425.bin')):
        return 'fbneo_libretro.so'
    return 'mame_libretro.so'


def arcade_system(path):
    """A ZIP is a container. Only set metadata or arcade context identifies it."""
    from services.emulators.models import NEO_GEO
    stem = path.stem.casefold()
    try:
        data = _arcade_data()
    except (OSError, ValueError, EOFError):
        return None
    if stem in data['neo_geo']:
        return 'Neo Geo', NEO_GEO
    folder = re.sub(r'[^a-z0-9]', '', path.parent.name.casefold())
    if stem in data['sets'] or stem in data['titles'] or folder in ('arcade', 'mame', 'mamelibretro'):
        return 'Arcade', 'platform.arcade'
    return None


# Documented, full Neo Geo release names in the public game directory. These
# are keyed by the original set, never by a substring or the parent of a clone.
_BOX_NAMES = {
    '2020bb': 'Super Baseball 2020',
    'eightman': 'EightMan',
    'ganryu': 'Ganryu / Musashi Ganryuki',
    'mslug': 'Metal Slug',
    'pbobbl2n': 'Puzzle Bobble 2 / Bust-A-Move Again (Neo-Geo)',
    'ssideki4': 'The Ultimate 11: SNK Football Championship',
}


@dataclass(frozen=True, slots=True)
class ArcadeRelease:
    name: str
    kind: str
    box_title: str


def arcade_release(game):
    """One display and artwork identity shared by import, scan and refresh.

    Never change the archive name, physical identity or launch payload.
    """
    from services.emulators.models import NEO_GEO
    system = getattr(game, 'rvdb_platform_id', '')
    if system not in ('platform.arcade', NEO_GEO):
        return None
    path = Path(getattr(game, 'rom', '') or '')
    if path.suffix.casefold() != '.zip' or getattr(game, 'media_set', None):
        return None
    key = path.stem.casefold()
    try:
        data = _arcade_data()
    except (OSError, ValueError, EOFError):
        return None
    if key not in data['titles'] or (key in data['neo_geo']) != (system == NEO_GEO):
        return None
    title, kind = data['titles'][key]
    if kind:
        # A test build, hack or different set must never claim retail artwork.
        return ArcadeRelease(f'{title} ({kind} · {key})', kind, '')
    return ArcadeRelease(title, '', _BOX_NAMES.get(key, title) if system == NEO_GEO else title)


class ImportFileChecks:
    def __init__(self, config, runtime, control):
        self.system = SystemFiles(config)
        self.runtime = runtime
        self.control = control
        self._presence = {}
        self.companions = {}
        self._arcade = None

    def _check(self, root, name, purpose, *, condition='', where='', alternatives=()):
        self.control.check()
        location = str(root) if root else where
        if root is None:
            return NeededFile(name, purpose, 'Check', location, condition)
        status = 'Missing'
        for candidate in (name, *alternatives):
            relative = _local_name(candidate)
            if not relative:
                status = 'Check'
                continue
            path = root / relative
            if path not in self._presence:
                self._presence[path] = _presence(path)
            seen = self._presence[path]
            if seen == 'Found':
                return NeededFile(relative, purpose, seen, location, condition)
            if seen == 'Check':
                status = seen
        note = condition
        if status == 'Check':
            note = (note + ' Check the name and access to this file.').strip()
        elif condition:
            status = 'Check'
            note += ' Not found in this folder.'
        return NeededFile(name, purpose, status, location, note)

    def _tracks(self, source, member, members):
        from .media_sets import local_track, track_names
        try:
            tracks = (cue_tracks(self.runtime.cue_sheet(source, member, control=self.control))
                      if member else track_names(source))
        except (OSError, ValueError, RuntimeError):
            self.control.check()
            yield NeededFile(member or source.name, 'Disc track list', 'Check', str(source.parent),
                             'Could not read all track names. Check the original disc files.')
            return
        available = set(members)
        for raw in tracks:
            self.control.check()
            name = _local_name(raw)
            if not name or not local_track(source, name):
                yield NeededFile(raw, 'Disc track', 'Check', '',
                                 'This reference points outside the game folder or has an unsafe name. It was not opened.')
                continue
            if member:
                relative = str(PurePosixPath(member).parent / name)
                yield NeededFile(name, 'Disc track', 'Check', source.name,
                                 'This mixed archive could not be identified as a single disk set.')
                if relative in available:
                    self.companions[(source, relative)] = member
            else:
                result = self._check(source.parent, name, 'Disc track')
                yield result
                if result.status == 'Found':
                    self.companions[(source.parent / name, '')] = source.name

    def _media(self, media):
        from .media_sets import SHEETS
        for name in media.missing:
            yield NeededFile(name, 'Missing part of this set', 'Missing', str(media.anchor.parent))
        if media.packed:
            if media.problem:
                yield NeededFile(media.member, 'Disc list', 'Check', str(media.anchor), media.problem)
            for source, name, size, crc in media.packed:
                self.control.check()
                path = source / name
                purpose = (f'Part {media.paths.index(path) + 1} of {len(media.paths)}'
                           if path in media.paths else 'Disc track or list')
                status = 'Missing' if not size else 'Check' if crc is None else 'Included'
                yield NeededFile(name, purpose, status, str(source),
                                 'RetroVault checks these files when you press Play.')
            return
        track_warning = False
        for i, path in enumerate(media.paths, 1):
            if media.multiple:
                detail = ('Part of an incomplete set' if media.missing or media.problem
                          else f'Part {i} of {len(media.paths)} · opens as one game')
                yield self._check(path.parent, path.name, detail)
            if path.suffix.lower() in SHEETS:
                for track in self._tracks(path, '', ()):
                    track_warning |= track.status == 'Check'
                    yield track
        if media.problem and not track_warning:
            yield NeededFile(media.anchor.name, 'Disc list', 'Check', str(media.anchor.parent), media.problem)

    def _arcade_files(self, path, core=''):
        if self._arcade is None:
            try:
                self._arcade = _arcade_index()
            except (OSError, ValueError, EOFError):
                self._arcade = False
        if self._arcade is False:
            yield NeededFile(path.name, 'Arcade set', 'Check', '',
                             'The local arcade file list is unavailable. Check the set with your player.')
            return
        key = path.stem.casefold()
        parts = self._arcade.get(key, {})
        if key in _arcade_data()['neo_geo']:
            parts = {'bios': 'neogeo', 'parent': _arcade_data()['neo_geo'][key]}
        elif core == 'fbneo_libretro.so' and fbneo_qsound_set(path):
            # The selected non-split set already supplies everything FBNeo needs.
            return
        for label, dependency in (('Arcade BIOS', parts.get('bios')),
                                  ('Parent game', parts.get('parent')),
                                  *(('Device files', item) for item in parts.get('devices', []))):
            if dependency:
                note = ('For split sets. A standalone set can already contain these files.'
                        if label == 'Parent game' else 'Needed unless the game already includes these files.')
                result = self._check(path.parent, dependency + '.zip', label,
                                     condition=note, alternatives=(dependency + '.7z',))
                yield result
                if label != 'Parent game' and result.status == 'Found':
                    self.companions[(path.parent / result.name, '')] = path.name
        for disc in parts.get('discs', ()):
            name = disc + '.chd'
            alternate = [name]
            if parts.get('parent'):
                alternate.append(parts['parent'] + '/' + name)
            result = self._check(path.parent, f'{key}/{name}', 'Arcade disc image', alternatives=alternate)
            yield result
            if result.status == 'Found':
                self.companions[(path.parent / result.name, '')] = path.name

    def for_game(self, game, member, members, platform, platform_id, core, tags):
        source = Path(game.rom)
        extension = Path(member or source).suffix.lower()
        checks = []
        media = getattr(game, 'media_set', None)
        if media:
            checks.extend(self._media(media))
            platform_id = media.route
            core = media.core
            source = media.paths[0] if media.paths else source
        elif extension == '.cue':
            checks.extend(self._tracks(source, member, members))
        if extension == '.zip' and not member:
            checks.extend(self._arcade_files(source, core))
        files, directory, managed = self.system.for_game(source, '' if media else member,
                                                          platform, platform_id, core, tags)
        for file in files:
            where = ('Managed Libretro uses an isolated system folder. A copy elsewhere may be unavailable.'
                     if managed else 'Check your player’s system folder.')
            result = self._check(directory, file.name, file.purpose, condition=file.condition, where=where)
            checks.append(result)
            if result.status == 'Found':
                self.companions[(directory / result.name, '')] = source.name
        return tuple(sorted(checks, key=lambda item: ('Missing', 'Check', 'Found', 'Included').index(item.status)))
