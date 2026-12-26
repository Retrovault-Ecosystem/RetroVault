"""Read-only discovery of complete optical discs and floppy sets.

Use the first image (or the user's playlist) as the persistent Library
identity. Never rewrite descriptors or build files in a source directory.
"""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

from services.file_guard import directory, read, regular
from .import_files import _lines, _local_name, cue_tracks
from .media_formats import (FORMATS, OPTICAL, PLAYLISTS, SHEETS, SYSTEMS, candidates,
                            folder_hint, identify)


MAX_MEDIA = 64
MAX_TRACKS = 1024


def media_for(game):
    """Only a set created by this scanner may take the disk launch path."""
    value = getattr(game, 'media_set', None)
    return value if isinstance(value, MediaSet) else None


# Avoid treating every emulator BIOS, download or application image as a game.
_CONTEXTUAL = {'.bin', '.img', '.mdf', '.do', '.po', '.dup', '.dim', '.nib', '.ima', '.dms'}
_TRACK_TYPES = {'.bin', '.wav', '.wave', '.raw', '.iso', '.img', '.flac', '.ogg', '.mp3',
                '.aif', '.aiff', '.ape', '.ecm', '.pcm', '.mpc', '.wma', '.mdf', '.sub'}
_LABEL = re.compile(
    r'(?:(?P<open>[\[(])|(?<![a-z0-9]))\s*(?P<kind>disc|disk(?:ette)?|cd|dvd|floppy|side)'
    r'[\s_.#-]*(?P<number>0*[1-9][0-9]?|[a-z])'
    r'(?:[\s_.-]+of[\s_.-]+(?P<total>0*[1-9][0-9]?))?'
    r'(?P<close>\s*[\])])?(?![a-z0-9])', re.I)
_SPLIT = re.compile(r'\s+')


def safe_path(path):
    """Also reject delimiters understood by individual cores' playlist parsers."""
    value = str(path)
    try:
        length = len(value.encode('utf-8'))
    except UnicodeError:
        return False
    return (path.is_absolute() and '..' not in path.parts and length <= 1024
            and not any(c in value for c in '\n\r\0\\|#":')
            and all(ord(c) >= 32 for c in value) and not value.endswith(' '))


def playlist(path, *, contents=None):
    entries = []
    data = contents if contents is not None else read(path, 64 << 10, single=False)
    for line in _lines(data):
        text = line.strip()
        if not text or text.startswith('#'):
            continue
        # Never forward #COMMAND, network URLs, shell syntax, nested playlists,
        # parent references or arbitrary other files to an emulator.
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        if text.startswith('/'):
            text = str(Path(text).relative_to(path.parent))
        local = _local_name(text)
        if not local or not safe_path(path.parent / local):
            raise ValueError('Only local game files inside the playlist folder can be used.')
        item = path.parent / local
        if item.suffix.lower() not in FORMATS:
            raise ValueError('This list contains a file that is not a supported disc or floppy.')
        if item in entries:
            raise ValueError(f'The same file was listed twice: {item.name}.')
        entries.append(item)
        if len(entries) > MAX_MEDIA:
            raise ValueError('Too many discs in one list.')
    if not entries:
        raise ValueError('The disc list is empty.')
    return tuple(entries)


def track_names(path, *, contents=None):
    """Return exact filenames, in order. No directory or archive traversal."""
    ext = path.suffix.lower()
    if ext in ('.ccd', '.mds'):
        return (path.with_suffix('.img' if ext == '.ccd' else '.mdf').name,)
    if ext not in SHEETS:
        return ()
    raw = contents if contents is not None else read(path, 256 << 10, single=False)
    if ext == '.cue':
        return cue_tracks(raw)
    lines = [line.strip() for line in _lines(raw) if line.strip()]
    if ext == '.gdi':
        if not lines or not lines[0].isdecimal() or len(lines[0]) > 3 or int(lines[0]) != len(lines)-1:
            raise ValueError('The Dreamcast track count does not match the list.')
        lines = lines[1:]
    names = {}
    for i, line in enumerate(lines, 1):
        if ext == '.gdi':
            entry = re.fullmatch(r'(\d+)\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|([^\s"]+))\s+\d+', line)
            if not entry or entry[1].lstrip('0') != str(i):
                raise ValueError('Invalid Dreamcast track entry.')
            name = entry[2] or entry[3]
        else:
            if not re.match(r'(?:FILE|AUDIOFILE|DATAFILE)\b', line, re.I):
                continue
            entry = re.match(r'(?:FILE|AUDIOFILE|DATAFILE)\s+(?:"([^"]+)"|([^\s"]+))(?:\s|$)', line, re.I)
            if not entry:
                raise ValueError('Invalid disc track entry.')
            name = entry[1] or entry[2]
        names[name] = None
        if len(names) > 256:
            raise ValueError('Too many tracks on one disc.')
    if not names:
        raise ValueError('No track names were found.')
    return tuple(names)


def local_track(path, name):
    local = _local_name(name)
    if (not local or not safe_path(path.parent / local)
            or Path(local).suffix.casefold() not in _TRACK_TYPES):
        return None
    return path.parent / local


def _stamp(path):
    try:
        with directory(path.parent) as folder, regular(folder.fd, path.name, single=False) as (_, st):
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    except FileNotFoundError:
        return ()
    except (ValueError, OSError):
        return None


@dataclass(frozen=True, slots=True)
class MediaSet:
    anchor: Path
    title: str
    paths: tuple[Path, ...]
    system: str
    problem: str
    stamps: tuple
    missing: tuple[str, ...] = ()
    # Each record names a validated member, uncompressed size and CRC. Virtual
    # paths below the archive file are never opened by the regular reader.
    packed: tuple = ()
    member: str = ''

    @property
    def multiple(self):
        return len(self.paths) > 1 or Path(self.member or self.anchor).suffix.lower() in PLAYLISTS or bool(self.missing)

    @property
    def choices(self):
        return candidates(self.paths)

    @property
    def players(self):
        system = SYSTEMS.get(self.system)
        return system.eligible({p.suffix.lower()[1:] for p in self.paths}) if system else ()

    @property
    def core(self):
        return next(iter(self.players), '')

    @property
    def route(self):
        return f'media.{self.system}.{self.core}' if self.core else 'media.unknown'

    @property
    def label(self):
        noun = 'disc' if any(p.suffix.lower() in OPTICAL for p in self.paths) else 'floppy disk'
        count = len(self.paths)
        label = f'{count} {noun}{"s" if count != 1 else ""}'
        return label + (' found · incomplete set' if self.missing else '')

    def verify(self, *, for_play=False):
        if for_play:
            if self.problem:
                raise ValueError(self.problem)
            if self.missing:
                raise ValueError('The set is incomplete. Missing: ' + ', '.join(self.missing))
            if not self.paths or not self.core or self.system not in self.choices:
                raise ValueError('Choose a compatible system for this set.')
            for _, member, size, crc in self.packed:
                if not size or crc is None:
                    raise ValueError(f'Missing or unverified file inside the archive: {member}.')
            if not self.packed and not set(self.paths).issubset(dict(self.stamps)):
                raise ValueError('Some disks do not belong to this selection. Refresh the Library.')
        for path, before in self.stamps:
            now = _stamp(path)
            if now != before:
                raise ValueError(f'{path.name} changed. Refresh the Library before continuing.')
            if for_play and (not now or not now[2]):
                raise ValueError(f'Missing, empty or inaccessible game file: {path.name}.')


@dataclass(frozen=True, slots=True)
class _Part:
    folder: Path
    title: str
    kind: str
    order: tuple
    totals: tuple
    path: Path


def _part(path):
    """Strip only explicit disc/disk/side indices. Keep region, language and revision."""
    name = path.stem
    folder = path.parent
    matches = list(_LABEL.finditer(name))
    if not matches:
        marker = _LABEL.fullmatch(folder.name)
        if marker:
            matches, folder = [marker], folder.parent
        else:
            return None
    else:
        if len(matches) > 2:
            return None
        for m in reversed(matches):
            if bool(m['open']) != bool(m['close']):
                return None
            after = name[m.end():].strip(' -_.')
            if not m['open'] and after and not re.fullmatch(r'(?:\s*(?:\([^()]*\)|\[[^\[\]]*\]))+', after):
                # An unbracketed title like "Side A Story" isn't a disk marker.
                return None
            name = name[:m.start()].rstrip(' ._-') + ' ' + name[m.end():].lstrip(' ._-')
        if _LABEL.fullmatch(folder.name):
            folder = folder.parent
    name = _SPLIT.sub(' ', name).strip(' ._-')
    if not name:
        name = folder.name
    if not name:
        return None
    kind = []
    order, totals = [], []
    for m in matches:
        typ, index = m['kind'].lower(), m['number'].lower()
        label = 'side' if typ == 'side' else 'disk' if typ.startswith('disk') or typ == 'floppy' else 'disc'
        kind.append(label + ('-letter' if index.isalpha() else ''))
        order.append(1 + ord(index) - ord('a') if index.isalpha() else int(index))
        totals.append(int(m['total'] or 0))
    return _Part(folder, name, '/'.join(kind), tuple(order), tuple(totals), path)


def _numbered(parts):
    """Reject ambiguous duplicates, gaps and inconsistent advertised totals."""
    parts.sort(key=lambda p: (p.order, str(p.path)))
    paths = tuple(p.path for p in parts)
    if len(paths) > MAX_MEDIA:
        return paths[:MAX_MEDIA], (), 'Too many numbered files for a single game.'
    if len({p.order for p in parts}) != len(parts):
        return paths, (), 'Two files claim the same disc or side. Check the editions in this folder.'
    missing = []
    first = parts[0]
    for depth, kind in enumerate(first.kind.split('/')):
        groups = defaultdict(list)
        for p in parts:
            groups[p.order[:depth]].append(p)
        for prefix, entries in groups.items():
            totals = {entry.totals[depth] for entry in entries if entry.totals[depth]}
            indices = {entry.order[depth] for entry in entries}
            end = next(iter(totals), max(indices))
            if end > MAX_MEDIA or len(totals) > 1 or end < max(indices):
                return paths, (), 'The disc numbers and total count do not agree.'
            for index in sorted(set(range(1, end+1)) - indices):
                label = kind.split('-')[0].title()
                code = chr(64+index) if kind.endswith('-letter') else str(index)
                missing.append((f'Disk {prefix[0]} · ' if prefix else '') + f'{label} {code}')
    return paths, tuple(missing), ''


def _release_groups(parts):
    """A mix of image formats is fine when one player can read every part.

    Two full dumps of a release (e.g. both CHD and CUE) must remain
    separate. Never fill a numbering gap with an ambiguous second copy.
    """
    formats = defaultdict(list)
    for part in parts:
        formats[part.path.suffix.lower()].append(part)
    if (len(formats) > 1 and len({p.order for p in parts}) == len(parts)
            and candidates([p.path for p in parts])):
        yield parts
    else:
        yield from formats.values()


def collect_media(paths, control=None, *, bundle=None):
    """Return one playable row per set, plus other source files claimed by that row."""
    claimed, sets = set(), {}
    references, errors, stamps = {}, {}, {}
    available = set(paths)

    def check():
        if control is not None:
            control.check()

    def stamp(path):
        if path not in stamps:
            stamps[path] = bundle.info(path) if bundle else _stamp(path)
        return stamps[path]

    def tracks(path):
        if path.suffix.lower() not in SHEETS or path in references:
            return
        stamp(path)
        names = []
        try:
            for raw in track_names(path, contents=bundle.text(path) if bundle else None):
                file = local_track(path, raw)
                if not file:
                    errors[path] = f'Unsafe or unsupported track reference in {path.name}.'
                else:
                    names.append(file)
        except (OSError, ValueError):
            errors[path] = f'Could not read the track list in {path.name}.'
        references[path] = tuple(names)

    def add(anchor, title, images, problem='', missing=()):
        files = dict.fromkeys((anchor, *images))
        for image in images:
            check()
            tracks(image)
            files.update(dict.fromkeys(references.get(image, ())))
            problem = problem or errors.get(image, '')
            if len(files) > MAX_TRACKS + MAX_MEDIA:
                problem = 'Too many tracks in this set.'
                break
        if not all(safe_path(file) for file in files):
            problem = 'The file name cannot safely be used in a disc list.'
        system, conflict = identify(images, references, inspect=not bundle) if images else ('', '')
        if not system and not problem and not missing and len(images) == 1 and anchor == images[0]:
            if anchor.suffix.lower() in _CONTEXTUAL:
                return
        # Ordinary verified cartridges and stand-alone floppy images keep their
        # current managed route. Only a set needs the disk control interface.
        if (not bundle and anchor == images[0] and len(images) == 1 and not missing and not problem
                and anchor.suffix.lower() in ('.adf', '.st')):
            return
        pins = tuple((file, stamp(file)) for file in files)
        sets[anchor] = MediaSet(anchor, title, images, system, problem or conflict, pins, missing)
        # A gap or duplicate blocks the entire set. Do not let members escape
        # as independent launch actions just because the set is incomplete.
        claimed.update(files.keys() - {anchor})

    for path in paths:
        check()
        if path.suffix.lower() in SHEETS:
            tracks(path)
    for path in paths:
        check()
        if path.suffix.lower() not in PLAYLISTS:
            continue
        stamp(path)
        try:
            images = playlist(path, contents=bundle.text(path) if bundle else None)
        except (ValueError, OSError) as error:
            # A generic music playlist is not a game.
            try:
                data = _lines(bundle.text(path) if bundle else read(path, 64 << 10, single=False))
            except (ValueError, OSError):
                data = []
            if folder_hint(path) or any(Path(line.strip().strip('"')).suffix.lower() in FORMATS for line in data):
                sets[path] = MediaSet(path, path.stem, (), '', f'Check {path.name}. {error}', ((path, stamp(path)),))
            continue
        add(path, path.stem, images)
    for linked in references.values():
        claimed.update(linked)
    numbered = defaultdict(list)
    for path in paths:
        check()
        ext = path.suffix.lower()
        if path in claimed or ext in PLAYLISTS:
            continue
        part = _part(path)
        if part:
            key = part.folder, part.title.casefold(), part.kind
            numbered[key].append(part)
        elif ext not in _CONTEXTUAL or folder_hint(path):
            add(path, path.stem, (path,))
    for release in numbered.values():
        for parts in _release_groups(release):
            check()
            paths_in_set, missing, problem = _numbered(parts)
            first = parts[0]
            add(first.path, first.title, paths_in_set, problem, missing)
    if bundle:
        sets = {path: bundle.bind(media) for path, media in sets.items()}
    return sets, claimed.intersection(available)
