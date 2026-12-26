"""Local artwork only. Pictures are separate from ROMs, saves and presentation files."""
from dataclasses import dataclass, field, replace
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from config.paths import data_home
from services import file_guard


# A flat picture of a 3D box and the interactive model are different views.
ROLES = {
    'front': 'Front cover', 'back': 'Back cover', 'spine': 'Spine',
    'wrap': 'Full box scan', 'render': '3D box image', 'cart': 'Cartridge',
    'cart_back': 'Cartridge back', 'disc': 'Disc', 'logo': 'Clear logo',
    'title': 'Title screen', 'play': 'Gameplay', 'banner': 'Banner',
    'background': 'Background', 'fanart': 'Fan art', 'poster': 'Poster',
    'marquee': 'Marquee', 'flyer': 'Flyer', 'manual': 'Manual page',
    'map': 'Map', 'controls': 'Controls', 'advert': 'Advertisement',
    'label': 'Label', 'wheel': 'Wheel', 'icon': 'Icon', 'mix': 'Composite',
    'cabinet': 'Arcade cabinet', 'panel': 'Control panel', 'pcb': 'Circuit board',
    'instruction': 'Instruction card', 'cart_3d': '3D cartridge image',
    'other': 'Other artwork',
}
CARDS = {'front': 'Standard cover', '3d': '3D box', **{k: v for k, v in ROLES.items() if k != 'front'}}
DOWNLOADS = ('front', 'back', 'spine', 'cart', 'cart_back', 'disc', 'logo', 'title', 'play')
CHECKS = frozenset(DOWNLOADS) | {k + '@all' for k in DOWNLOADS}
FORMATS = {'.png', '.jpg', '.jpeg', '.webp'}
MANAGED = '.retrovault'
MAX_BYTES = 16 * 1024 * 1024
MAX_RECORD = 256 * 1024
MAX_IMAGES = 300
LOCAL = ('Folder', 'Selected', 'My artwork')
BOXES = 'Community scans'
LIBRETRO = 'Libretro'
_HEX = re.compile('[0-9a-f]{64}')
_IMAGE = re.compile(r'[0-9a-f]{64}\.(?:png|jpg|webp)')


def artwork_root(directory=''):
    return (Path(directory).expanduser().absolute() if directory else
            data_home() / 'retrovault' / 'artwork')


@dataclass(frozen=True)
class Options:
    missing: bool = False
    days: int = 0
    roles: tuple = ('front',)
    card: str = 'front'
    regions: bool = False
    scans: bool = True
    thumbnails: bool = True

    @classmethod
    def read(cls, config):
        value = config.get('library_artwork')
        if not isinstance(value, dict):
            return cls()
        roles = value.get('roles')
        allowed = tuple(k for k in DOWNLOADS if k in roles) if isinstance(roles, list) else ('front',)
        days, card = value.get('days'), value.get('card')
        return cls(value.get('missing') is True, days if type(days) is int and days in (7, 30, 90) else 0,
                   allowed, card if isinstance(card, str) and card in CARDS else 'front',
                   value.get('regions') is True, value.get('scans', True) is True,
                   value.get('thumbnails', True) is True)

    def save(self, settings):
        current = settings.config_loader.load()
        if not isinstance(current.get('library_artwork', {}), dict):
            raise ValueError('Artwork settings need repair. Nothing was changed.')
        document = dict(vars(self), roles=list(self.roles))
        if self != Options.read({'library_artwork': document}):
            raise ValueError('Choose a supported artwork setting.')
        if self.missing or self.days:
            self.check()
        settings.config_writer.update({'library_artwork': document})

    def check(self):
        if not any(self.sources(role) for role in self.roles):
            raise ValueError('Choose a picture type and a source that offers it.')

    def sources(self, role):
        found = []
        if self.scans and role in ('front', 'back', 'spine', 'cart', 'cart_back', 'disc'):
            found.append(BOXES)
        if self.thumbnails and role in ('front', 'logo', 'title', 'play'):
            found.append(LIBRETRO)
        return tuple(found)


@dataclass(frozen=True)
class Image:
    role: str
    path: str
    source: str = 'Folder'
    region: str = ''
    # Only an opaque SHA-256 of the remote reference and an optional server validator.
    reference: str = ''
    etag: str = ''

    @property
    def choice(self):
        return sha256((self.role + '\0' + self.path).encode('utf-8', 'surrogatepass')).hexdigest()


def key_for(game):
    from services.library.identity import game_identity
    platform = getattr(game, 'rvdb_platform_id', '') or getattr(game, 'platform', '')
    try:
        identity = game_identity(game)
    except (ValueError, OSError):
        return ''
    return sha256((str(platform) + '\0' + identity).encode('utf-8', 'surrogatepass')).hexdigest()


def valid_dimensions(width, height):
    return (0 < width <= 8192 and 0 < height <= 8192 and width * height <= 24_000_000)


class InvalidImage(ValueError):
    """The picture itself cannot be displayed. Storage errors remain separate."""


def image_type(data):
    """Limit the decoder to three still formats. No SVG, plugins from paths or animations."""
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QImageReader
    if not 32 <= len(data) <= MAX_BYTES:
        raise InvalidImage('Choose a still picture up to 16 MB.')
    if data.startswith(b'\x89PNG\r\n\x1a\n') and data.endswith(b'IEND\xaeB\x60\x82'):
        fmt = 'png'
        if b'acTL' in data[:data.find(b'IDAT')]:
            raise InvalidImage('Choose a still picture.')
    elif data.startswith(b'\xff\xd8\xff') and data.endswith(b'\xff\xd9'):
        fmt = 'jpg'
    elif (data.startswith(b'RIFF') and data[8:12] == b'WEBP'
          and int.from_bytes(data[4:8], 'little') + 8 == len(data)):
        fmt = 'webp'
    else:
        raise InvalidImage('Choose a complete PNG, JPEG or WebP picture.')
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, fmt.encode('ascii'))
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if (not valid_dimensions(size.width(), size.height()) or reader.imageCount() != 1
            or reader.read().isNull()):
        raise InvalidImage('This picture is unreadable, animated or over 24 megapixels.')
    return fmt


def _safe_text(value, size):
    return isinstance(value, str) and len(value) <= size and (not value or value.isprintable())


def _parse(raw, key, base):
    if raw is None:
        return Record(key)
    try:
        doc = json.loads(raw.decode('utf-8'))
        if (not isinstance(doc, dict) or set(doc) != {'version', 'game', 'pictures', 'choice', 'checked'}
                or type(doc['version']) is not int or doc['version'] != 1 or doc['game'] != key
                or not isinstance(doc['pictures'], list) or len(doc['pictures']) > MAX_IMAGES
                or not isinstance(doc['checked'], dict)
                or not all(k in CHECKS and type(v) is int and 0 <= v < 10**11
                           for k, v in doc['checked'].items())
                or not isinstance(doc['choice'], str)
                or (doc['choice'] not in ('', '3d') and
                    not _HEX.fullmatch(doc['choice'].removeprefix('3d:')))):
            raise ValueError
        pictures = []
        for item in doc['pictures']:
            if not isinstance(item, dict):
                raise ValueError
            image = Image(**item)
            if (image.role not in ROLES or not _IMAGE.fullmatch(image.path)
                    or image.source not in ('My artwork', BOXES, LIBRETRO)
                    or not _safe_text(image.region, 64) or not _safe_text(image.etag, 160)
                    or not image.etag.isascii()
                    or not (image.reference == '' or _HEX.fullmatch(image.reference))):
                raise ValueError
            pictures.append(replace(image, path=str(base / image.path)))
        return Record(key, tuple(pictures), doc['choice'], doc['checked'])
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError('The artwork index needs repair. Existing files were left in place.') from exc


@dataclass(frozen=True)
class Record:
    key: str
    pictures: tuple = ()
    choice: str = ''
    checked: dict = field(default_factory=dict)


class Album:
    """Per-file records and immutable shared images. Never modify a user's source image."""

    def __init__(self, directory):
        root = artwork_root(directory) / MANAGED
        self.index, self.images = root / 'albums', root / 'pictures'

    @staticmethod
    def _name(key):
        if not _HEX.fullmatch(key):
            raise ValueError('Select a game in the Library first.')
        return key + '.json'

    def read(self, key):
        name = self._name(key)
        try:
            raw = file_guard.read(self.index / name, limit=MAX_RECORD)
        except FileNotFoundError:
            return Record(key)
        return _parse(raw, key, self.images)

    @staticmethod
    def _available(image):
        try:
            info = os.lstat(image.path)
            return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_BYTES
        except OSError:
            return False

    def available(self, record):
        if record.pictures and (self.images.is_symlink() or self.images.parent.is_symlink()):
            raise ValueError('Choose a local artwork folder without redirected storage.')
        return tuple(p for p in record.pictures if self._available(p))

    def _store(self, data):
        name = sha256(data).hexdigest() + '.' + image_type(data)
        with file_guard.directory(self.images, create=True, lock=fcntl.LOCK_EX) as folder:
            info = folder.info(name)
            if info is None:
                folder.write(name, data, expected=None)
            if folder.read(name, limit=MAX_BYTES) != data:
                raise ValueError('The local picture failed verification. No artwork was replaced.')
        return str(self.images / name)

    def update(self, key, *, pictures=(), choice=None, checked=None, expected=None):
        """Merge independent edits and retain the last good picture on any failure."""
        name = self._name(key)
        with file_guard.directory(self.index, create=True, lock=fcntl.LOCK_EX) as folder:
            info = folder.info(name)
            before = _parse(folder.read(name, limit=MAX_RECORD, expected=info)
                            if info is not None else None, key, self.images)
            if expected is not None and before != expected:
                raise file_guard.Changed('This artwork changed. Refresh it to see the current version.')
            selected = before.choice if choice is None else choice
            rows = list(before.pictures)
            replaced = set()
            for image in pictures:
                if Path(image.path).parent != self.images:
                    raise ValueError('Unverified picture location.')
                edition = image.source, image.role, image.region
                if image.source != 'My artwork' and edition not in replaced:
                    # Replace an edition once per batch. A provider may return several
                    # scans from that edition. Keep a user's explicit pin as well.
                    rows = [old for old in rows
                            if (old.source, old.role, old.region) != edition
                            or (old.choice == selected.removeprefix('3d:') and old.path != image.path
                                and self._available(old))]
                    replaced.add(edition)
                rows = [old for old in rows if old.choice != image.choice or
                        (old.source == 'My artwork' and image.source != 'My artwork')]
                if not any(p.choice == image.choice for p in rows):
                    rows.insert(0, image)
            if len(rows) > MAX_IMAGES:
                raise ValueError('This game has reached 300 saved pictures.')
            doc = dict(version=1, game=key, choice=selected, checked={**before.checked, **(checked or {})},
                       pictures=[dict(vars(pic), path=Path(pic.path).name) for pic in rows])
            encoded = (json.dumps(doc, separators=(',', ':'), ensure_ascii=False) + '\n').encode()
            candidate = _parse(encoded, key, self.images)
            if len(encoded) > MAX_RECORD:
                raise ValueError('This artwork index is too large.')
            if before != candidate:
                folder.write(name, encoded, expected=info)
            return candidate

    def add(self, key, role, data):
        self._name(key)
        if role not in ROLES:
            raise ValueError('Choose an artwork category.')
        image = Image(role, self._store(data), 'My artwork')
        self.update(key, pictures=(image,))
        return image

    def download(self, asset, data, etag):
        return Image(asset.role, self._store(data), asset.source, asset.region, asset.reference, etag)


def face_set(pictures, selected=None):
    """Never synthesize a missing scan or pair opposite sides from different regions."""
    ordered = list(pictures)
    if selected is not None and selected.role in ('front', 'back', 'spine'):
        ordered.insert(0, selected)
    region = selected.region if selected and selected.role in ('front', 'back', 'spine') else ''
    if not region:
        region = next((p.region for role in ('front', 'back', 'spine') for p in ordered
                       if p.role == role and p.region), '')
    return {role: next((p for p in ordered if p.role == role
                        and (not region or not p.region or p.region == region)), None)
            for role in ('front', 'back', 'spine')}


def card_styles(config):
    """Resolve Library-wide and system styles once per scan. A game's own pin wins."""
    data = config.get('library_artwork')
    selections = data.get('system_cards') if isinstance(data, dict) else None
    styles = {'': Options.read(config).card}
    if isinstance(selections, dict):
        from services.game_catalog.platforms import SYSTEMS
        styles.update({k: v for k, v in selections.items()
                       if isinstance(k, str) and (k in SYSTEMS or k.startswith('platform.')) and
                       isinstance(v, str) and v in CARDS})
    return styles


def paint_choice(game, available, choice, card):
    """Select a card without changing the user's explicit file assignment."""
    if isinstance(card, dict):
        card = card.get(getattr(game, 'rvdb_platform_id', ''), card[''])
    pin = choice.removeprefix('3d:')
    chosen = next((image for image in available if image.choice == pin), None)
    style = '3d' if choice == '3d' or (choice.startswith('3d:') and chosen) else card if not chosen else chosen.role
    if not chosen:
        for role in (style, 'front', 'render', 'play', 'title', 'logo', 'cart', 'disc'):
            chosen = next((pic for pic in available if pic.role == role), None)
            if chosen:
                break
    game.artwork_items = tuple(available)
    game.artwork_choice = choice
    # A preferred pre-rendered box still takes precedence. When only the
    # original front is available, use that same scan on a local 3D box.
    # A pinned flat cover, or a real render, must never be projected twice.
    make_box = style == '3d' or (style == 'render' and chosen and chosen.source in (BOXES, LIBRETRO))
    game.artwork_style = '3d' if make_box and chosen and chosen.role == 'front' else ''
    game.artwork_origin = ('explicit' if chosen and chosen.source == 'Selected'
                           else 'discovered' if chosen else '')
    return chosen.path if chosen else ''
