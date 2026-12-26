"""Explicit Media Studio requests for one picture per chosen type and game.

The normal Library cover job keeps its front-only rules. No folder on a provider
is ever derived from a user's search text, game file path or account.
"""
from dataclasses import dataclass
import shutil
from time import time
from zlib import crc32

from config.paths import cache_home
from services import file_guard
from services.game_catalog import readers
from services.game_catalog.platforms import (
    PLATFORMS, clean_text, cover_variant, match_name,
)
from services.game_catalog.thumbnail_pins import THUMBNAILS

from .catalog import (API, FOLDERS, GUID, OBJECT, RAW, SCANS, Asset, Catalog, CatalogError,
                      CoverMismatch, Stopped, find_png, tree)
from .collection import BOXES, LIBRETRO

# Published labels, never guessed filenames. Reconstructed and fan-made box
# variants are deliberately absent.
SCANS_BY_TYPE = {
    'Box - Front': 'front', 'Box - Back': 'back', 'Box - Spine': 'spine',
    'Box - 3D': 'render', 'Cart - Front': 'cart', 'Cart - Back': 'cart_back',
    'Cart - 3D': 'cart_3d', 'Disc': 'disc', 'Clear Logo': 'logo',
    'Screenshot - Game Title': 'title', 'Screenshot - Gameplay': 'play',
    'Banner': 'banner', 'Fanart - Background': 'background',
    'Poster': 'poster', 'Advertisement Flyer - Front': 'flyer', 'Icon': 'icon',
    'Arcade - Marquee': 'marquee', 'Arcade - Cabinet': 'cabinet',
    'Arcade - Control Panel': 'panel', 'Arcade - Circuit Board': 'pcb',
    'Arcade - Controls Information': 'controls',
}
REVISIONS = {row[0]: row[1] for row in THUMBNAILS.values()}


@dataclass(frozen=True)
class Scan(Asset):
    checksum: int = 0

    def verify(self, data):
        if crc32(data) != self.checksum:
            raise CoverMismatch('The image differs from the LaunchBox record.')


def _directory(wanted, check, report, charge):
    """Only on Download. Cache the public XML archive, never credentials or a game list."""
    from services.game_catalog import sync

    path = cache_home() / 'retrovault' / 'media-directory'
    name = 'launchbox.zip'
    maximum = readers.MAX_ARCHIVE
    with file_guard.directory(path, create=True) as folder:
        old = folder.info(name)
        if old and 0 <= time() - old.st_mtime < 7 * 86400:
            raw = folder.read(name, limit=maximum, expected=old)
            try:
                return scans(raw, wanted, check, report)
            except ValueError:
                # Replace a corrupt cache only after verifying the fresh directory.
                del raw
                check()
        if shutil.disk_usage(path).free < (512 << 20) + maximum:
            raise Stopped('Free more space before downloading the LaunchBox directory.')
        report('Getting the LaunchBox picture list…')
        check()
        raw = sync._metadata(sync.METADATA, maximum, check)
        charge(len(raw))
        check()
        result = scans(raw, wanted, check, report)
        folder.write(name, raw, expected=old)
        return result


def _number(value, limit):
    if value and len(value) <= 10 and value.isascii() and value.isdecimal() and int(value) < limit:
        return int(value)
    return None


def scans(raw, wanted, check, report):
    """Resolve only selected title/system pairs. Reject aliases, duplicate IDs and ties."""
    from services.artwork.catalog import REGIONS

    names, ids, images, files = {}, {}, {}, {}
    with readers.archive_bytes(raw) as z, z.open('Metadata.xml') as xml:
        for n, (kind, row) in enumerate(readers.entries(xml)):
            if not n % 4096:
                check()
                if not n % 65536:
                    report(f'Checking the LaunchBox list · {n:,} entries')
            if kind not in ('Game', 'GameImage'):
                continue
            gid = _number(row.get('DatabaseID'), 100_000_000)
            if not gid:
                continue
            if kind == 'Game':
                if gid in ids:
                    raise CatalogError('Duplicate LaunchBox game number.')
                system = PLATFORMS.get(clean_text(row.get('Platform'), 160))
                ids[gid] = None
                if system not in wanted:
                    continue
                title = clean_text(row.get('Name'), 512)
                key = system, match_name(title)
                if key[1] not in wanted[system]:
                    continue
                if (not key[1] or cover_variant(title)
                        or row.get('ReleaseType') in ('DLC', 'ROM Hack', 'Unreleased')):
                    continue
                names[key] = gid if key not in names else None
                ids[gid] = key
            elif ids.get(gid):
                system, title = ids[gid]
                role = SCANS_BY_TYPE.get(row.get('Type'))
                if role not in wanted[system][title]:
                    continue
                filename = row.get('FileName', '')
                crc = _number(row.get('CRC32'), 2**32)
                region = clean_text(row.get('Region'), 64)
                if crc is None or not GUID.fullmatch(filename) or (row.get('Region') and not region):
                    continue
                region = REGIONS.get(region.lower(), region)
                key = gid, role, region
                item = Scan(role, BOXES, region, SCANS + filename, checksum=crc)
                owner = files.setdefault(filename.lower(), key)
                if owner != key:
                    images[owner] = images[key] = None
                    continue
                # Multiple versions without a unique winner are never a queue.
                images[key] = item if images.get(key, item) == item else None
    check()
    return names, images


class ProviderIndex(Catalog):
    """One batch, one provider. Cache immutable Libretro directories by commit."""

    def __init__(self, index, targets, roles, check, report, charge):
        super().__init__(index)
        self.check, self.report, self.charge = check, report, charge
        self.wanted = {}
        for target in targets:
            key = match_name(target.title)
            if key:
                self.wanted.setdefault(target.platform, {})[key] = roles[target.platform]
        self.scans = None

    def _directories(self, repo):
        revision = REVISIONS[repo.split('/')[-1]]
        rows = tree(self.index.get(API + repo + '/git/trees/' + revision, revision))
        folders = {}
        for row in rows:
            if (not isinstance(row, dict) or row.get('type') != 'tree'
                    or row.get('mode') != '040000' or row.get('path') not in FOLDERS.values()):
                continue
            if row['path'] in folders or not OBJECT.fullmatch(str(row.get('sha'))):
                raise CatalogError('Ambiguous Libretro folder.')
            folders[row['path']] = row['sha']
        return folders

    def lookup(self, target, role, source, all_regions=False, *, exact=False, expected_scan=None):
        if all_regions or not exact:
            raise ValueError('Choose one matching picture per type.')
        if source == LIBRETRO and role in FOLDERS:
            slug = target.system[1]
            if slug not in REVISIONS:
                return []
            repo = 'libretro-thumbnails/' + slug
            folder = FOLDERS[role]
            root = RAW + repo + '/' + REVISIONS[slug] + '/' + folder + '/'
            return find_png(self._pngs(repo, folder), target, role, source, root, exact=True)
        if source != BOXES or role not in SCANS_BY_TYPE.values() or expected_scan == -1:
            return []
        if self.scans is None:
            try:
                self.scans = _directory(self.wanted, self.check, self.report, self.charge)
            except (OSError, ValueError) as exc:
                # This is one shared directory. Never retrieve it again per failed game.
                raise Stopped(f'The LaunchBox list could not be verified. {exc}') from exc
        names, images = self.scans
        gid = names.get((target.platform, match_name(target.title)))
        if not gid or (expected_scan is not None and gid != expected_scan):
            return []
        markets = (target.region, 'World', '') if target.region else ('', 'World', 'North America')
        for region in dict.fromkeys(markets):
            key = gid, role, region
            if key in images:
                return [images[key]] if images[key] else []
        return []
