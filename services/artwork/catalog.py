"""Two named artwork sources. Lookups stay local to an explicit download job.

Only platform and bucket names, public tree IDs and catalog image names are
used in requests. Never upload a Library, a file, a hash or a user-entered URL.
"""
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
from time import time
import unicodedata
from zlib import crc32
from urllib.parse import quote

from config.paths import cache_home
from services import file_guard
from services.library.game_variants import VariantClassifier
from .collection import BOXES, LIBRETRO, MAX_BYTES, InvalidImage, key_for, LOCAL

RAW = 'https://raw.githubusercontent.com/'
API = 'https://api.github.com/repos/'
CATALOG = RAW + 'Denarmo/launchbox-covers/main/data/'
SCANS = 'https://images.launchbox-app.com/'
GUID = re.compile(r'(?:r[1-9]\d?_)?[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\.(?:jpe?g|png)', re.ASCII | re.I)
OBJECT = re.compile('[0-9a-f]{40}')
MAX_INDEX = 24 * 1024 * 1024
FOLDERS = {'front': 'Named_Boxarts', 'title': 'Named_Titles', 'play': 'Named_Snaps', 'logo': 'Named_Logos'}
REGIONS = {'usa': 'North America', 'us': 'North America', 'u': 'North America',
           'north america': 'North America', 'united states': 'North America',
           'japan': 'Japan', 'j': 'Japan', 'europe': 'Europe', 'e': 'Europe',
           'world': 'World', 'w': 'World', 'south korea': 'Korea', 'the netherlands': 'Netherlands',
           'uk': 'United Kingdom', 'jp': 'Japan', 'eu': 'Europe'}
REGIONS.update({region.casefold(): region for region in (
    'Australia', 'Brazil', 'France', 'Germany', 'Canada', 'Korea', 'China', 'Taiwan',
    'Spain', 'Italy', 'Russia', 'Asia', 'Mexico', 'Sweden', 'Denmark', 'Finland',
    'Netherlands', 'Portugal', 'United Kingdom', 'Belgium', 'Hong Kong', 'Poland',
    'Norway', 'Israel', 'India', 'Greece', 'Argentina', 'Austria', 'Switzerland',
    'South America', 'New Zealand', 'Latin America', 'Turkey', 'Scandinavia', 'Chile',
    'Ireland', 'UAE', 'Indonesia', 'South Africa', 'Oceania')})

# Compatibility names for installations using the original platform IDs.
PLATFORMS = {
    'arcade': ('arcade', 'MAME'),
    'atari.2600': ('atari-2600', 'Atari_-_2600'),
    'atari.5200': ('atari-5200', 'Atari_-_5200'),
    'atari.7800': ('atari-7800', 'Atari_-_7800'),
    'atari.8.bit.computers': ('atari-800', 'Atari_-_8-bit_Family'),
    'atari.jaguar': ('atari-jaguar', 'Atari_-_Jaguar'),
    'atari.lynx': ('atari-lynx', 'Atari_-_Lynx'),
    'atari.st': ('atari-st', 'Atari_-_ST'),
    'nintendo.3ds': ('nintendo-3ds', 'Nintendo_-_Nintendo_3DS'),
    'nintendo.ds': ('nintendo-ds', 'Nintendo_-_Nintendo_DS'),
    'nintendo.game.boy': ('nintendo-game-boy', 'Nintendo_-_Game_Boy'),
    'nintendo.game.boy.advance': ('nintendo-game-boy-advance', 'Nintendo_-_Game_Boy_Advance'),
    'nintendo.game.boy.color': ('nintendo-game-boy-color', 'Nintendo_-_Game_Boy_Color'),
    'nintendo.gamecube': ('nintendo-gamecube', 'Nintendo_-_GameCube'),
    'nintendo.n64': ('nintendo-64', 'Nintendo_-_Nintendo_64'),
    'nintendo.nes': ('nintendo-entertainment-system', 'Nintendo_-_Nintendo_Entertainment_System'),
    'nintendo.snes': ('super-nintendo-entertainment-system', 'Nintendo_-_Super_Nintendo_Entertainment_System'),
    'nintendo.wii': ('nintendo-wii', 'Nintendo_-_Wii'),
    'nintendo.wii.u': ('nintendo-wii-u', 'Nintendo_-_Wii_U'),
    'sega.dreamcast': ('sega-dreamcast', 'Sega_-_Dreamcast'),
    'sega.game.gear': ('sega-game-gear', 'Sega_-_Game_Gear'),
    'sega.genesis': ('sega-genesis', 'Sega_-_Mega_Drive_-_Genesis'),
    'sega.master.system': ('sega-master-system', 'Sega_-_Master_System_-_Mark_III'),
    'sega.saturn': ('sega-saturn', 'Sega_-_Saturn'),
    'sega.sc3000': ('sega-sc-3000', ''),
    'sega.sg1000': ('sega-sg-1000', 'Sega_-_SG-1000'),
}


@lru_cache(maxsize=1)
def system_sources():
    """Share platform IDs with the full game directory even before its first sync.

    Derive provider folders only from the shipped lists. Never create a request
    path from a ROM, a user-entered name or an unknown system.
    """
    from services.game_catalog.platforms import DISCOVERY_ONLY, PLATFORMS as SYSTEM_NAMES, REPOSITORIES
    from services.game_catalog.thumbnail_pins import THUMBNAILS

    scans, thumbnails = {}, {}
    for label, platform in SYSTEM_NAMES.items():
        # The manifest uses lowercase platform names with punctuation folded.
        slug = re.sub(r'[\W_]+', '-', label.casefold()).strip('-')
        scans.setdefault(platform, set()).add(slug)
    for label, (repository, *_) in THUMBNAILS.items():
        if platform := REPOSITORIES.get(label):
            thumbnails.setdefault(platform, set()).add(repository)

    def only(names):
        return next(iter(names)) if names and len(names) == 1 else ''

    sources = {p: (only(scans.get(p)), only(thumbnails.get(p)))
               for p in (scans.keys() | thumbnails.keys()) - DISCOVERY_ONLY}
    for key, (slug, repo) in PLATFORMS.items():
        system = 'platform.' + key
        current = sources.get(system, ('', ''))
        sources[system] = (slug or current[0], repo or current[1])
    return sources


def region_of(stem):
    for tag in re.findall(r'\(([^()]+)\)', stem):
        tokens = [v.strip().casefold() for v in tag.split(',')]
        if all(v in REGIONS for v in tokens):
            return REGIONS[tokens[0]]
    return ''


def release_title(stem):
    variant = VariantClassifier.classify(stem + '.rom')
    if not ('[' in stem or ']' in stem) and variant.category.value in ('standard', 'region', 'revision'):
        return VariantClassifier.canonical_title(stem)
    return stem


def _art_stem(stem):
    # A GoodTools [!] describes the dump, not a different box printing.
    # Keep every unfamiliar qualifier and all hack/translation flags.
    return re.sub(r'\s*\[!\]$', '', stem).strip()


def title_key(title):
    """Use the published collection format. Avoid partial non-Latin matches."""
    title = unicodedata.normalize('NFKD', title.casefold().replace('&', 'and'))
    title = ''.join(c for c in title if not unicodedata.combining(c))
    title = title.translate(str.maketrans({'ø': 'o', 'æ': 'ae', 'œ': 'oe', 'ł': 'l'}))
    if any(c.isalnum() and not c.isascii() for c in title):
        return ''
    title = re.sub(r'^the\s+|,\s*the\b', '', title)
    return re.sub('[^a-z0-9]', '', title)


def bucket(key):
    return ('0' if key[:1].isdigit() else key[:1])


@dataclass(frozen=True)
class Target:
    key: str
    platform: str
    name: str
    stem: str
    title: str
    region: str
    personal: tuple
    displayed: str = ''
    rom: str = ''
    related_art: bool = False
    pinned: bool = False

    @classmethod
    def from_game(cls, game):
        from services.library.import_files import arcade_release
        from services.library.media_sets import media_for

        rom = str(getattr(game, 'rom', '') or '')
        media = media_for(game)
        # The scanned disc title excludes the physical disc/side number.
        # Retain edition, region and subtitle qualifiers when checking the box.
        stem = _art_stem(media.title if media else Path(rom).stem)
        title = release_title(stem)
        name = str(game.name)
        if getattr(game, 'rvdb_game_id', ''):
            title = release_title(_art_stem(name))
        region = region_of(stem)
        member = getattr(game, 'artwork_member', '')
        if member and not media:
            from services.game_catalog.platforms import alternate_edition, extra_media, match_name, release_name
            # The container name alone is not a match for an imported mod,
            # or for a different game inside it. The catalog checks both
            # names. Without a catalog the two full titles must agree.
            inner = _art_stem(Path(member).stem)
            market = region_of(inner)
            if (any(alternate_edition(t) or extra_media(t) for t in (stem, inner))
                    or region and market and region != market
                    or match_name(release_name(stem)) not in
                    (match_name(release_name(title)), match_name(release_name(inner)))):
                stem = title = ''
            else:
                stem = inner
                region = market or region
        arcade = arcade_release(game)
        if arcade:
            # "mslug.zip" is a set code, not a second, conflicting title.
            # Blocked editions have no remote lookup key. Local art still wins.
            stem = title = arcade.box_title
        local = tuple(i for i in getattr(game, 'artwork_items', ()) if i.source in LOCAL)
        # A hidden copy may have a chosen image. That can prevent a transfer
        # for the same game, never supply the image for a different edition.
        other = any(isinstance(row, dict) and row.get('rom') and str(row['rom']) != rom
                    and (row.get('artwork') or row.get('artwork_choice') or row.get('artwork_items')
                         or row.get('artwork_explicit')) for row in getattr(game, 'variants', ()) or ())
        # A selected photo on an unplugged drive is still a selection.
        pinned = bool(getattr(game, 'artwork_explicit', '') or getattr(game, 'artwork_choice', ''))
        return cls(key_for(game), getattr(game, 'rvdb_platform_id', ''), name,
                   stem, title, region, local, str(getattr(game, 'artwork', '') or ''),
                   rom, other, pinned)

    @property
    def system(self):
        return system_sources().get(self.platform, PLATFORMS.get(self.platform, ('', '')))


@dataclass(frozen=True)
class Asset:
    role: str
    source: str
    region: str
    url: str
    blob: str = ''
    size: int = 0

    @property
    def reference(self):
        return sha256((self.url + '\0' + self.blob).encode()).hexdigest()

    def verify(self, data):
        if self.blob:
            if ((self.size and len(data) != self.size) or
                    sha1(b'blob %d\0' % len(data) + data, usedforsecurity=False).hexdigest() != self.blob):
                raise CoverMismatch('The picture did not match the provider index. Try a refresh later.')

    def image_bytes(self, data):
        """Verify the complete download before decoding a legacy Libretro PNG."""
        self.verify(data)
        if not self.blob or self.source != LIBRETRO:
            return data
        return published_png(data)


def published_png(data):
    """After provider verification, admit only two legacy PNG padding conventions."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n') or data.endswith(b'IEND\xaeB\x60\x82'):
        return data
    pos = 8
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], 'big')
        end = pos + 8 + size
        if (end + 4 > len(data) or
                crc32(data[pos + 4:end]) != int.from_bytes(data[end:end + 4], 'big')):
            break
        if data[pos + 4:pos + 8] == b'IEND':
            # Some scans have a literal "1", others pad to an 8-byte boundary
            # with zeroes and the original remainder as the last byte.
            length = end + 4
            padding = b'\0' * (7 - length % 8) + bytes([length % 8])
            if size == 0 and data[length:] in (b'1', padding):
                return data[:length]
            break
        pos = end + 4
    raise InvalidImage('The published PNG has an invalid image boundary.')


class CatalogError(ValueError):
    pass


class MissingMedia(ValueError):
    """A single provider item was removed (HTTP 404 or 410)."""


class CoverMismatch(ValueError):
    """The exact requested cover could not be verified."""


class Stopped(Exception):
    pass


def document(raw):
    try:
        data = json.loads(raw.decode('utf-8'))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError) as exc:
        raise CatalogError('The provider sent an unreadable index.') from exc


class Index:
    """A disposable metadata cache. A missing or busy cache never prevents a lookup."""

    def __init__(self, fetch, fresh=False):
        self.fetch, self.fresh = fetch, fresh
        self.path = cache_home() / 'retrovault' / 'artwork-index'

    def rejected(self, reference, now, *, remember=False):
        """Cache only refusals, never a file, title, or permission to change covers."""
        name = sha256(reference.encode()).hexdigest()
        try:
            with file_guard.directory(self.path / 'rejected', create=remember) as folder:
                info = folder.info(name)
                if remember:
                    folder.write(name, str(now).encode(), expected=info)
                elif info:
                    when = int(folder.read(name, limit=16, expected=info))
                    return 0 <= now - when < 86400
        except (OSError, ValueError):
            pass  # An unavailable cache cannot weaken the image checks.
        return False

    def get(self, url, version=''):
        name = sha256((url + '\0' + version).encode()).hexdigest() + '.json'
        entry = None
        try:
            with file_guard.directory(self.path) as folder:
                entry = folder.info(name)
                if entry and (version or (not self.fresh and 0 <= time() - entry.st_mtime <= 86400)):
                    return document(folder.read(name, limit=MAX_INDEX, expected=entry))
        except (OSError, ValueError):
            pass
        raw, _ = self.fetch(url, MAX_INDEX, '')
        data = document(raw)
        try:
            with file_guard.directory(self.path, create=True) as folder:
                folder.write(name, raw, expected=entry)
        except (OSError, ValueError):
            pass
        return data


def _priority(region, desired):
    order = (desired, 'World', '', 'North America', 'Europe', 'Japan')
    return order.index(region) if region in order else len(order)


def scans(rows, target, role, all_regions):
    if not isinstance(rows, list) or len(rows) > 100:
        raise CatalogError('Invalid scan list.')
    seen = set()
    result = []
    for row in rows:
        if (not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str)
                or len(row[0]) > 64 or (row[0] and not row[0].isprintable())
                or not isinstance(row[1], str) or not GUID.fullmatch(row[1])):
            raise CatalogError('Invalid scan identity.')
        region, filename = row
        if filename not in seen:
            result.append(Asset(role, BOXES, region, SCANS + filename))
            seen.add(filename)
    result.sort(key=lambda i: _priority(i.region, target.region))
    return result if all_regions else result[:1]


def tree(data, expected=None):
    if (not isinstance(data.get('tree'), list) or data.get('truncated') is not False
            or (expected and data.get('sha') != expected)):
        raise CatalogError('The picture list is incomplete.')
    return data['tree']


def png_index(rows, limit):
    """Ignore every path other than a single regular PNG leaf in the selected tree."""
    result = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        path, sha, size = item.get('path'), item.get('sha'), item.get('size')
        if (item.get('mode') != '100644' or item.get('type') != 'blob'
                or not isinstance(path, str) or not path.endswith('.png')
                or not path.isprintable() or not 4 < len(path) <= 256
                or '/' in path or '\\' in path or not isinstance(sha, str)
                or not OBJECT.fullmatch(sha) or type(size) is not int or not 32 <= size <= limit):
            continue
        result.setdefault(path[:-4].casefold(), []).append((path, sha, size))
    return result


def find_png(index, target, role, source, root, all_regions=False, *, exact=False):
    """Exact filename first. Never fuzzy-match sequels, revisions or modified titles."""
    names = [target.stem, target.title]
    if target.region:
        names.insert(1, target.title + ' (' + {'North America': 'USA'}.get(target.region, target.region) + ')')
    names.extend(f'{target.title} ({region})' for region in ('World', 'USA', 'Europe', 'Japan'))
    matches = []
    for name in dict.fromkeys(v.casefold() for v in names if v):
        found = index.get(name, ())
        if len(found) > 1:
            return []
        if found:
            path, sha, size = found[0]
            if exact:
                from services.game_catalog.platforms import cover_variant
                if cover_variant(path[:-4]):
                    continue
            matches.append(Asset(role, source, region_of(path), root + quote(path, safe=''), sha, size))
            if not all_regions:
                break
    return matches


class Catalog:
    def __init__(self, index):
        self.index = index
        # Keep the caches attached to the job, never to the global function.
        self._manifest = lru_cache(1)(self._manifest)
        self._section = lru_cache(4)(self._section)
        self._directories = lru_cache(1)(self._directories)
        self._pngs = lru_cache(4)(self._pngs)

    def clear(self):
        for cache in (self._manifest, self._section, self._directories, self._pngs):
            cache.cache_clear()

    def _manifest(self):
        data = self.index.get(CATALOG + 'manifest.json')
        version = data.get('version')
        if (type(data.get('format')) is not int or data.get('format') != 1
                or data.get('images') != SCANS or not isinstance(data.get('platforms'), dict)
                or not isinstance(version, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d', version)):
            raise CatalogError('Unrecognized cover index.')
        return version, data['platforms']

    def _section(self, kind, slug, group):
        version, platforms = self._manifest()
        rows = [row for row in platforms.values() if isinstance(row, dict) and row.get('dir') == slug]
        field = 'buckets' if kind == 'covers' else 'faces'
        if len(rows) != 1 or not isinstance(rows[0].get(field, []), list) or group not in rows[0].get(field, []):
            return {}
        return self.index.get(CATALOG + f'{kind}/{quote(slug, safe="")}/{group}.json', version)

    def _scans(self, target, role, all_regions, exact=False, expected_scan=None):
        slug = target.system[0]
        key = title_key(target.title)
        if not key or not slug:
            return []
        group = bucket(key)
        matching = self._section('covers', slug, group).get(key)
        if not isinstance(matching, list) or len(matching) != 1:
            return []
        row = matching[0]
        if not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int or row[0] <= 0:
            raise CatalogError('Unrecognized cover entry.')
        if expected_scan is not None and row[0] != expected_scan:
            return []
        if exact:
            from services.game_catalog.platforms import match_name, cover_variant
            if (not isinstance(row[1], str) or cover_variant(row[1])
                    or match_name(target.title) != match_name(row[1])):
                return []
        if role == 'front':
            pictures = row[2]
        else:
            faces = self._section('faces', slug, group).get(str(row[0]), {})
            if not isinstance(faces, dict):
                raise CatalogError('Unrecognized alternate artwork entry.')
            pictures = faces.get(role, [])
        choices = scans(pictures, target, role, all_regions or exact)
        if exact and choices:
            # A tie is not proof that the first listing is the original box.
            if (len(choices) > 1 and _priority(choices[0].region, target.region)
                    == _priority(choices[1].region, target.region)):
                return []
            return choices[:1]
        return choices

    def _directories(self, repo):
        rows = tree(self.index.get(API + repo + '/git/trees/master'))
        return {i.get('path'): i.get('sha') for i in rows if isinstance(i, dict)
                and i.get('type') == 'tree' and i.get('mode') == '040000'
                and i.get('path') in FOLDERS.values()}

    def _pngs(self, repo, folder):
        sha = self._directories(repo).get(folder)
        if not sha:
            return {}
        if not isinstance(sha, str) or not OBJECT.fullmatch(sha):
            raise CatalogError('Unrecognized picture list identity.')
        return png_index(tree(self.index.get(API + repo + '/git/trees/' + sha, sha), sha), MAX_BYTES)

    def lookup(self, target, role, source, all_regions=False, *, exact=False, expected_scan=None):
        if source == BOXES:
            return self._scans(target, role, all_regions, exact, expected_scan)
        if source != LIBRETRO or not target.system[1] or role not in FOLDERS:
            return []
        repo = 'libretro-thumbnails/' + target.system[1]
        folder = FOLDERS[role]
        return find_png(self._pngs(repo, folder), target, role, LIBRETRO,
                        RAW + repo + '/master/' + folder + '/', all_regions, exact=exact)
