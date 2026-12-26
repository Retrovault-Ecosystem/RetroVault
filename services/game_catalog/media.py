"""Resolve a catalog image through a fixed provider. No game files or web pages."""
from dataclasses import dataclass
import fcntl
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote
from zlib import crc32
import json
import os
import re

from services import file_guard
from services.artwork.catalog import Asset, CoverMismatch, SCANS, RAW, GUID, OBJECT, published_png
from services.artwork.collection import BOXES, LIBRETRO, MAX_BYTES, Album, Image, image_type

from .thumbnail_pins import THUMBNAILS

# One genuine cover only. Other image types and regional alternatives remain
# metadata, never download candidates.
FRONT = 'Box - Front'
FOLDERS = ('Named_Boxarts', 'Named_Boxarts_1024')


def read_record(raw):
    """Treat an ambiguous local reference as damaged, never as a cache miss."""
    def object_from(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError('Repeated key in a local artwork record.')
        return data
    try:
        data = json.loads(raw, object_pairs_hook=object_from)
    except RecursionError as exc:
        raise ValueError('Invalid local artwork record.') from exc
    if type(data) is not dict:
        raise ValueError('Invalid local artwork record.')
    return data


def valid_filename(name):
    return (4 < len(name) <= 512 and name.lower().endswith(('.png', '.jpg', '.jpeg'))
            and name.replace('\xa0', ' ').isprintable() and not name.startswith('._')
            and '/' not in name and '\\' not in name)


@dataclass(frozen=True)
class Picture:
    """Remote data contains a filename, never a URL, command or destination."""
    kind: str
    region: str
    name: str
    folder: str = ''
    collection: str = ''
    blob: str = ''
    size: int = 0
    crc: int | None = None

    @property
    def role(self):
        return 'front'

    @property
    def provider(self):
        return 'Libretro' if self.collection else 'LaunchBox Games Database'

    @property
    def label(self):
        return ' · '.join(filter(None, (self.kind, self.region, self.provider)))

    def asset(self):
        if self.kind != FRONT:
            raise ValueError('Only the primary cover can be downloaded.')
        if self.collection:
            if (self.collection not in THUMBNAILS or not OBJECT.fullmatch(self.blob)
                    or not valid_filename(self.name) or self.folder not in FOLDERS
                    or self.crc is not None
                    or type(self.size) is not int or not 0 <= self.size <= MAX_BYTES):
                raise ValueError('Unrecognized Libretro image reference.')
            repo, rev, *_ = THUMBNAILS[self.collection]
            url = f'{RAW}libretro-thumbnails/{repo}/{rev}/{self.folder}/' + quote(self.name, safe='')
            return Asset(self.role, LIBRETRO, self.region, url, self.blob, self.size)
        if (self.folder or self.blob or self.size or not GUID.fullmatch(self.name) or
                type(self.crc) is not int or not 0 <= self.crc < 2**32):
            raise ValueError('Unrecognized scan reference.')
        return Asset(self.role, BOXES, self.region, SCANS + self.name)

    @property
    def key(self):
        # Do not fetch the same Libretro blob again when only the branch or
        # commit changes. Scans can change content at the same address.
        if self.collection:
            return 'lib-' + self.asset().blob
        return 'scan-' + sha256(f'{self.asset().url}:{self.crc}'.encode()).hexdigest()

    def check(self, raw):
        if not raw or len(raw) > MAX_BYTES:
            raise ValueError('Empty or oversized image.')
        if self.crc is not None and crc32(raw) != self.crc:
            raise CoverMismatch('The scan differs from the published image record.')
        data = self.asset().image_bytes(raw)
        if self.crc is not None:
            data = published_png(data)
        image_type(data)
        return data

    def matches_stored(self, data):
        """Reconfirm the source binding, including the two normalized PNG endings."""
        asset = self.asset()

        def matches(raw):
            if self.crc is not None:
                return crc32(raw) == self.crc
            try:
                asset.verify(raw)
            except ValueError:
                return False
            return True

        if matches(data):
            return True
        if data.startswith(b'\x89PNG\r\n\x1a\n') and data.endswith(b'IEND\xaeB\x60\x82'):
            for suffix in (b'1', b'\0' * (7 - len(data) % 8) + bytes([len(data) % 8])):
                if len(data) + len(suffix) <= MAX_BYTES and matches(data + suffix):
                    return True
        return False


class ImageCache:
    """Immutable image bytes shared with Library albums. Cache links grant no ownership."""
    def __init__(self, artwork=''):
        self.album = Album(artwork)
        self.directory = self.album.images.parent / 'catalog'

    def _verified(self, name, picture=None):
        if not isinstance(name, str) or not re.fullmatch(r'[a-f0-9]{64}\.(?:png|webp|jpg)', name):
            raise ValueError('Unexpected local cover name.')
        p = self.album.images / name
        data = file_guard.read(p, limit=MAX_BYTES)
        if sha256(data).hexdigest() != p.stem or image_type(data) != p.suffix[1:]:
            raise ValueError('The stored game cover has changed.')
        if picture and not picture.matches_stored(data):
            raise ValueError('The stored picture belongs to a different cover.')
        return str(p)

    def _lookup(self, key):
        path = self.directory / key[:8] / (key + '.json')
        try:
            note = read_record(file_guard.read(path, limit=512))
        except FileNotFoundError:
            return ''
        name = note.get('file')
        if (note.get('key') != key or not isinstance(name, str)
                or not re.fullmatch(r'[a-f0-9]{64}\.(?:png|webp|jpg)', name)):
            raise ValueError('Invalid saved picture reference.')
        return name

    def find(self, picture, *, verify=False):
        name = self._lookup(picture.key)
        if not name:
            return ''
        if verify:
            return self._verified(name, picture)
        p = self.album.images / name
        return str(p) if not p.is_symlink() and p.is_file() else ''

    def remember(self, picture, data):
        """Called only with verified bytes or an existing reverified local copy."""
        key = picture.key
        if not picture.matches_stored(data):
            raise ValueError('The picture differs from the requested cover.')
        path = self.album._store(data)
        note = json.dumps(dict(key=key, file=Path(path).name), separators=(',', ':')).encode()
        name = key + '.json'
        with file_guard.directory(self.directory / key[:8], create=True) as folder:
            info = folder.info(name)
            if info is not None:
                old = folder.read(name, limit=512, expected=info)
                if old == note:
                    return path
                raise ValueError('A different picture already uses this reference.')
            folder.write(name, note, expected=info)
        return path

    def get(self, picture, fetch):
        # Two windows can ask for the same cover. A competing transfer must
        # observe the completed cache entry or stop before another request.
        with file_guard.directory(self.directory / picture.key[:8], create=True, lock=fcntl.LOCK_EX):
            if path := self.find(picture, verify=True):
                return path
            asset = picture.asset()
            raw, _ = fetch(asset.url, asset.size or MAX_BYTES, '')
            return self.remember(picture, picture.check(raw))

    def _title_file(self, key):
        if not re.fullmatch('[0-9a-f]{64}', key):
            raise ValueError('Invalid cover identity.')
        return self.directory / 'titles' / key[:2] / (key + '.json')

    def claimed(self, scope):
        """An earlier request under a known alias may only veto a new one."""
        note = self._title_file(scope)
        try:
            with file_guard.directory(note.parent) as parent:
                return parent.info(note.name) is not None
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            return True

    def stored_titles(self, check, *, library_scopes=None):
        """Only title references committed after a validated cover was saved."""
        try:
            with file_guard.directory(self.directory / 'titles') as parent:
                for prefix in os.listdir(parent.fd):
                    if not re.fullmatch('[0-9a-f]{2}', prefix):
                        continue
                    check()
                    with parent.child(prefix) as group, os.scandir(group.fd) as files:
                        for ref in files:
                            if (ref.name.startswith(prefix) and ref.is_file(follow_symlinks=False)
                                    and re.fullmatch(r'[0-9a-f]{64}\.json', ref.name)):
                                try:
                                    note = read_record(group.read(ref.name, limit=512))
                                except (OSError, ValueError):
                                    continue
                                key = note.get('title')
                                if ('file' in note and isinstance(key, str)
                                        and re.fullmatch('[0-9a-f]{64}', key)):
                                    yield key
                                elif library_scopes is not None and set(note) == {'reference', 'file'}:
                                    # Library covers saved before catalog setup have
                                    # no catalog ID. Only for_title may verify one.
                                    library_scopes.add(ref.name[:-5])
        except FileNotFoundError:
            return

    def for_title(self, key, *, scope=None, verify=False, picture=None):
        """Keep the first verified cover even if an update offers another picture."""
        try:
            note = read_record(file_guard.read(self._title_file(scope or key), limit=512))
        except FileNotFoundError:
            if scope and scope != key:
                # Previously saved exact-title records remain readable in place.
                return self.for_title(key, verify=verify, picture=picture)
            return None
        if 'reference' in note:
            # A title scope alone never associates a picture. The provider
            # object and the bytes on disk must both match the current front.
            if (not scope or not picture or set(note) != {'reference', 'file'}
                    or note['reference'] != picture.asset().reference):
                raise ValueError('A Library cover was already requested for this game.')
            return picture.key, self._verified(note['file'], picture)
        if not (note.get('title') == key and isinstance(note.get('cover'), str) and
                re.fullmatch('lib-[a-f0-9]{40}|scan-[a-f0-9]{64}', note['cover'])):
            raise ValueError('Invalid local cover record. No artwork was replaced.')
        if set(note) == {'title', 'cover', 'pending'} and note['pending'] is True:
            # Reopening the app, a failed validation or a new metadata
            # snapshot never permits a switch to an alternate image.
            if picture and picture.key != note['cover']:
                raise ValueError('Another cover was previously requested for this game.')
            return None
        if (set(note) != {'title', 'cover', 'file'} or not isinstance(note.get('file'), str)
                or not re.fullmatch(r'[a-f0-9]{64}\.(?:png|webp|jpg)', note['file'])):
            raise ValueError('Invalid local cover record. No artwork was replaced.')
        name = note['file']
        if self._lookup(note['cover']) != name:
            raise ValueError('The saved cover references disagree.')
        same = picture if picture and picture.key == note['cover'] else None
        return note['cover'], self._verified(name, same) if verify else str(self.album.images / name)

    def one_cover(self, key, picture, fetch, *, scope):
        """The title binding survives an update, a restart and a change of source."""
        path = self._title_file(scope)
        with file_guard.directory(path.parent, create=True, lock=fcntl.LOCK_EX) as parent:
            initial = parent.info(path.name)
            saved = self.for_title(key, scope=scope, verify=True, picture=picture)
            parent.verify(path.name, initial)
            if saved:
                if saved[0] != picture.key:
                    raise ValueError('A cover is already stored for this game.')
                if not self._lookup(picture.key):
                    # Reuse a pre-catalog Library file without downloading it.
                    # Only write a link during an explicit save, never on browse.
                    data = file_guard.read(Path(saved[1]), limit=MAX_BYTES)
                    if self.remember(picture, data) != saved[1]:
                        raise ValueError('The local cover changed while it was being saved.')
                return saved[1]
            # Bind the first request *before* any provider sees it. A crash
            # between the transfer and publication leaves a resumable record
            # for these exact bytes, never a completed card or open choice.
            if initial is None:
                choice = json.dumps(dict(title=key, cover=picture.key, pending=True)).encode()
                initial = parent.write(path.name, choice, expected=None)
            parent.verify(path.name, initial)
            image = self.get(picture, fetch)
            data = json.dumps(dict(title=key, cover=picture.key, file=Path(image).name)).encode()
            parent.write(path.name, data, expected=initial)
            return image

    def library_front(self, scope, asset, fetch):
        """For installations without the optional index, claim the same one-cover slot."""
        path = self._title_file(scope)
        claim = dict(reference=asset.reference)
        with file_guard.directory(path.parent, create=True, lock=fcntl.LOCK_EX) as parent:
            initial = parent.info(path.name)
            if initial is None:
                initial = parent.write(path.name, json.dumps(claim).encode(), expected=None)
            else:
                note = read_record(parent.read(path.name, limit=512, expected=initial))
                if 'file' in note and note == dict(claim, file=note['file']):
                    try:
                        local = self._verified(note['file'])
                    except FileNotFoundError:
                        pass  # Only the exact original reference may reinstall a lost file.
                    else:
                        return Image('front', local, asset.source, asset.region, asset.reference)
                elif note != claim:
                    raise ValueError('This game already has a different cover selection.')
            parent.verify(path.name, initial)
            raw, tag = fetch(asset.url, asset.size or MAX_BYTES, '')
            image = self.album.download(asset, asset.image_bytes(raw), tag)
            data = json.dumps(dict(claim, file=Path(image.path).name)).encode()
            parent.write(path.name, data, expected=initial)
            return image
