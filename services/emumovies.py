"""Opt-in media from the official download site or the user's own files.

No account data, Sync API credentials or remote filenames enter the settings.
An archive is an index of pictures and clips, never a directory to unpack.
"""
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
from hashlib import sha256
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic

from config.paths import data_home
from services import file_guard, media_archive
from services.emulators.models import (
    ATARI_2600, GAME_GEAR, GB, GBA, GBC, MASTER_SYSTEM, N64, NDS, NEO_GEO, PSX, SG1000,
)
from services.artwork.collection import FORMATS, MAX_BYTES, image_type, key_for
from services.library.canonicalization import edition_title, title_key
from services.library.game_variants import VariantClassifier
from services.media_catalog import BOX_PACKS
from services.media_paks import (
    GENESIS, MAX_CLIP_BYTES, MAX_FRAME_BYTES, NES, SNES, SOURCES, frame_dimensions,
)

ROOT = 'https://emumovies.com/files/'
_CATALOGS = {
    NES: '1353-nintendo-entertainment-system-famicom',
    SNES: '1195-nintendo-super-nintendo-super-famicom',
    GENESIS: '1940-sega-genesis-mega-drive',
}
MAX_DOWNLOAD = 4 * 1024**3
MAX_SELECTION = 2500
CLIPS = ('video', 'theme')
BORDERS = ('bezel', 'overlay')

# Official collection pages, never unattended file URLs. The site controls
# membership, transfer limits, package confirmation and any choice of parts.
MEMBER_PACKS = {
    NES: {'front': ROOT + 'file/34-nintendo-entertainment-system-boxes-2d-pack-2409/',
          'back': ROOT + 'file/2709-nintendo-entertainment-system-boxes-back-pack-1863/',
          'render': BOX_PACKS[NES][1], 'cart': ROOT + 'file/1996-nintendo-nes-2d-cartridges-pack/',
          'video': SOURCES[NES]},
    SNES: {'render': BOX_PACKS[SNES][1], 'video': SOURCES[SNES],
           'front': ROOT + 'file/1600-super-nintendo-entertainment-system-boxes-2d-pack-1885/'},
    GENESIS: {'render': BOX_PACKS[GENESIS][1], 'video': SOURCES[GENESIS],
              'front': ROOT + 'file/1744-sega-genesis-boxes-2d-pack-1308/'},
    MASTER_SYSTEM: {'render': ROOT + 'file/2007-master-system-3d-boxes-pack/',
                    'video': ROOT + 'file/2570-sega-master-system-video-snaps-pack-sq/'},
    GAME_GEAR: {'render': ROOT + 'file/2530-sega-game-gear-3d-boxes-pack/',
                'cart': ROOT + 'file/4451-sega-game-gear-2d-carts-pack/',
                'video': ROOT + 'file/2569-sega-game-gear-video-snaps-pack-sq/'},
    SG1000: {'front': ROOT + 'file/699-sega-sg-1000-boxes-2d-pack-95/'},
    NEO_GEO: {'front': ROOT + 'file/3686-snk-neo-geo-aes-2d-boxes-pack/',
              'play': ROOT + 'file/3629-snk-neo-geo-aes-gameplay-snaps-pack/'},
    'platform.arcade': {'cabinet': ROOT + 'file/548-mame-cabinets-pack/',
                        'video': ROOT + 'file/2214-mame-arcade-video-snaps-pack-3862/'},
    'libretro.snk.neo.geo.cd': {'render': ROOT + 'file/4202-snk-neo-geo-cd-3d-box-pack/'},
    GB: {'video': ROOT + 'file/2093-sq-nintendo-game-boy-video-snaps-pack/'},
    GBC: {'video': ROOT + 'file/2476-nintendo-game-boy-color-video-snaps-pack-sq/'},
    GBA: {'render': ROOT + 'file/750-nintendo-game-boy-advance-boxes-3d-pack-1661/',
          'video': ROOT + 'file/2663-game-boy-advance-video-snaps-pack-sq/'},
    N64: {'render': ROOT + 'file/4593-nintendo-64-boxes-3d-pack-402/',
          'video': ROOT + 'file/2058-sq-nintendo-64-video-snaps-pack/'},
    NDS: {'render': ROOT + 'file/4606-nintendo-ds-boxes-3d-pack-3151/'},
    ATARI_2600: {'render': ROOT + 'file/604-atari-2600-3d-boxes-pack/'},
    PSX: {'render': ROOT + 'file/2003-sony-playstation-3d-boxes-pack/'},
}


def catalog_url(kind, platform, role=''):
    if kind in BORDERS:
        return SOURCES['emumovies']
    if kind == 'video' and platform in _CATALOGS:
        return SOURCES[platform]
    if kind == 'theme' and platform in (NES, SNES):
        return ROOT + ('category/2506-themed-videos/' if platform == NES else 'category/2058-themed-videos/')
    if kind == 'art' and role == 'render' and platform in BOX_PACKS:
        return BOX_PACKS[platform][1]
    return ROOT + 'category/' + _CATALOGS[platform] + '/' if platform in _CATALOGS else ROOT


@dataclass(frozen=True)
class Member:
    index: int
    name: str
    size: int

    def supports(self, kind):
        ext = Path(self.name).suffix.lower()
        if kind in CLIPS:
            return ext == '.mp4' and 12 <= self.size <= MAX_CLIP_BYTES
        if kind in BORDERS:
            return ext == '.png' and 33 <= self.size <= MAX_FRAME_BYTES
        return kind == 'art' and ext in FORMATS and 32 <= self.size <= MAX_BYTES


@dataclass(frozen=True)
class Pack:
    path: Path
    name: str
    info: object
    members: tuple


@contextmanager
def _source(path, expected=None):
    if not path.is_absolute():
        raise ValueError('Choose a local file.')
    with file_guard.directory(path.parent) as directory:
        info = directory.info(path.name)
        if expected is not None:
            file_guard.require(path.name, expected, info)
        if info is None or not 0 < info.st_size <= MAX_DOWNLOAD:
            raise ValueError('Choose one file up to 4 GB.')
        with file_guard.regular(directory.fd, path.name, expected=info) as (handle, _):
            yield handle, info
        directory.check()


def _unpack(handle, suffix, indexes, output, stopped):
    # A fixed, isolated Python entry point. No shell, URL, archive paths or
    # password prompts. Limit native parsing separately from the desktop.
    args = ['/usr/bin/python3', '-ISB', str(Path(media_archive.__file__).absolute()),
            suffix, *(str(i) for i in indexes)]
    with subprocess.Popen(args, stdin=handle, stdout=output, stderr=subprocess.DEVNULL,
                          env={'LANG': 'C.UTF-8'}, cwd='/') as child:
        until = monotonic() + 150
        try:
            while child.poll() is None:
                if stopped():
                    raise ValueError('Cancelled.')
                if monotonic() > until:
                    raise ValueError('Reading the collection took too long. Choose a smaller file.')
                try:
                    child.wait(timeout=.12)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        if child.returncode == 3:
            raise ValueError('Archive support is unavailable. Choose a single picture or MP4 instead.')
        if child.returncode:
            raise ValueError('Cannot read this pack. Choose an intact ZIP, 7z or RAR without passwords or links.')
    output.seek(0)


def inspect_file(path, name=None, stopped=lambda: False):
    path = Path(path)
    name = path.name if name is None else name
    media_archive.check_name(name)
    if '/' in name:
        raise ValueError('Choose a single downloaded file.')
    suffix = Path(name).suffix.lower()
    with _source(path) as (handle, info):
        if suffix in media_archive.PACKS:
            with tempfile.TemporaryFile() as output:
                _unpack(handle, suffix, (), output, stopped)
                import json
                raw = output.read(media_archive.MAX_INDEX + 1)
            if len(raw) > media_archive.MAX_INDEX:
                raise ValueError('This file list is too big.')
            entries = json.loads(raw)
        else:
            entries = [(name, info.st_size)]
    rows = []
    for index, (label, size) in enumerate(entries):
        media_archive.check_name(label)
        if type(size) is not int or not 0 <= size <= media_archive.MAX_CONTENT:
            raise ValueError('Invalid size in this collection.')
        rows.append(Member(index, label, size))
    return Pack(path, name, info, tuple(rows))


def _title(stem):
    return title_key(edition_title(VariantClassifier.canonical_title(stem)))


def matches(members, games, system):
    """Return unique title matches only. Never guess between editions or sequels."""
    by_name = defaultdict(dict)
    for game in games:
        if game.rvdb_platform_id != system or not key_for(game):
            continue
        names = [game.name, Path(game.rom).stem]
        names.extend(Path(row['rom']).stem for row in (game.variants or ())
                     if isinstance(row, dict) and row.get('rom'))
        for name in names:
            if key := _title(name):
                by_name[key][id(game)] = game
    results = {}
    for member in members:
        hits = by_name.get(_title(Path(member.name).stem))
        if hits and len(hits) == 1:
            results[member.index] = next(iter(hits.values()))
    return results


def _check_movie(data):
    """Only complete self-contained MP4 containers. Never accept a playlist as a movie."""
    offset, atoms = 0, set()
    for _ in range(65536):
        if offset == len(data):
            break
        length = int.from_bytes(data[offset:offset+4], 'big')
        atom = data[offset+4:offset+8]
        if not offset and (atom != b'ftyp' or length < 16):
            raise ValueError('This file does not start with a valid MP4 header.')
        minimum = 8
        if length == 1:
            length = int.from_bytes(data[offset+8:offset+16], 'big')
            minimum = 16
        elif length == 0 and atom == b'mdat':
            length = len(data) - offset
        if length < minimum or offset + length > len(data):
            raise ValueError('This MP4 looks incomplete.')
        if length > minimum:
            atoms.add(atom)
        offset += length
    if offset != len(data) or not {b'moov', b'mdat'} <= atoms:
        raise ValueError('Choose a complete MP4 clip with movie and playback data.')


def validate(kind, data):
    if kind == 'art':
        image_type(data)
    elif kind in BORDERS:
        frame_dimensions(data)
    elif kind in CLIPS:
        _check_movie(data)
    else:
        raise ValueError('Choose a media type.')


def selected_members(pack, indexes, kind):
    order = tuple(indexes)
    if (not order or len(order) > MAX_SELECTION or any(
            type(index) is not int or not 0 <= index < len(pack.members) for index in order)
            or len(set(order)) != len(order)):
        raise ValueError(f'Choose between 1 and {MAX_SELECTION:,} items.')
    rows = tuple(pack.members[i] for i in sorted(order))
    if not all(row.supports(kind) for row in rows):
        raise ValueError('Choose a file that fits this media type.')
    if sum(r.size for r in rows) > media_archive.MAX_BATCH:
        raise ValueError('Select up to 512 MB at a time. Choose fewer items.')
    return rows


def prepare(pack, indexes, kind, stopped=lambda: False):
    """Reopen the same file. Verify all lengths before returning an anonymous spool."""
    rows = selected_members(pack, indexes, kind)
    total = sum(r.size for r in rows)
    if shutil.disk_usage(tempfile.gettempdir()).free < total + 128 * 1024**2:
        raise ValueError('There is not enough temporary space. Select fewer files.')
    output = tempfile.TemporaryFile()
    try:
        with _source(pack.path, pack.info) as (handle, _):
            suffix = Path(pack.name).suffix.lower()
            if suffix in media_archive.PACKS:
                _unpack(handle, suffix, (r.index for r in rows), output, stopped)
            else:
                while block := handle.read(1024**2):
                    if stopped() or output.tell() + len(block) > total:
                        raise ValueError('Cancelled or file changed.')
                    output.write(block)
        if output.seek(0, 2) != total:
            raise ValueError('The download did not contain the expected number of bytes.')
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def _retain(directory, filename, data):
    with file_guard.directory(directory, create=True, lock=fcntl.LOCK_EX) as folder:
        if folder.info(filename) is None:
            folder.write(filename, data, expected=None)
        if folder.read(filename, limit=len(data)) != data:
            raise ValueError('A file already exists here with different contents.')
    return directory / filename


def keep_clip(data):
    if not 12 <= len(data) <= MAX_CLIP_BYTES:
        raise ValueError('Choose an individual MP4 up to 128 MB.')
    _check_movie(data)
    root = data_home() / 'retrovault' / 'media' / 'movies'
    return _retain(root, sha256(data).hexdigest() + '.mp4', data)


def overlay_folder(config):
    directory = config.get('paths', {}).get('overlays', {}).get('directory', '')
    if not directory or not Path(directory).expanduser().is_absolute():
        raise ValueError('Choose an overlay folder in Settings first.')
    return Path(directory).expanduser()


def overlay_root(config):
    return overlay_folder(config) / 'EmuMovies'


def overlay_files(name, digest):
    """Generate a plain local static overlay. Never copy third-party configuration."""
    label = re.sub('[^A-Za-z0-9 -]', ' ', Path(name).stem)
    label = ' '.join(label.split())[:60].strip(' -') or 'Overlay'
    stem = label + ' - ' + digest[:16]
    image = stem + '.png'
    config = (f'overlays = 1\noverlay0_overlay = "{image}"\n'
              'overlay0_full_screen = true\noverlay0_descs = 0\n').encode()
    return image, stem + '.cfg', config


def keep_overlay(directory, name, data):
    frame_dimensions(data)
    image, filename, config = overlay_files(name, sha256(data).hexdigest())
    _retain(directory, image, data)
    return _retain(directory, filename, config)
