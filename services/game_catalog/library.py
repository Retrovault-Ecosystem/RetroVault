"""The bridge from public game names to local artwork. Never a launch route."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import stat

from services import file_guard
from services.artwork.catalog import Target, REGIONS
from services.artwork.collection import Album, Image

from .media import ImageCache, read_record
from .platforms import clean_text, cover_family, release_name
from .store import Listing, open_catalog

_LINKS = 'catalog-covers.json'


@dataclass(frozen=True)
class LocalGame:
    key: str
    platform: str
    title: str
    stem: str
    rom: str
    artwork: str
    signature: tuple = ()
    display: str = ''
    system_name: str = ''
    related_art: bool = False
    pinned: bool = False

    @staticmethod
    def signature_for(path):
        try:
            info = Path(path).stat()
            if path and stat.S_ISREG(info.st_mode):
                return file_guard.identity(info)
        except (OSError, ValueError):
            pass
        return ()

    @classmethod
    def from_game(cls, game):
        target = Target.from_game(game)
        return cls(target.key, target.platform, target.title, target.stem, target.rom, target.displayed,
                   display=clean_text(target.name, 512), system_name=clean_text(getattr(game, 'platform', '')),
                   related_art=target.related_art, pinned=target.pinned)

    def observed(self):
        from dataclasses import replace
        return self if self.signature else replace(self, signature=self.signature_for(self.rom))

    def present(self):
        current = self.signature_for(self.rom)
        return bool(self.key and current and (not self.signature or self.signature == current))


def _claims(system, *labels):
    """Only a veto. Approximate spellings never provide positive ownership."""
    return {(system, name) for label in labels if label and (name := cover_family(release_name(label)))}


def conflicting_targets(catalog, targets, other_games, album, check):
    """A bulk job and a one-game request both respect other local copies."""
    def families(target):
        labels = _claims(target.platform, target.title, target.name, target.stem)
        if catalog:
            gid = catalog.identify(target.platform, target.title, target.stem)
            if gid:
                labels.update(_claims(target.platform, catalog.listing(gid).title))
        return labels

    seen, denied = {}, set()
    for n, target in enumerate(targets):
        if n % 128 == 0:
            check()
        for label in families(target):
            prior = seen.setdefault(label, target)
            if prior != target:
                denied.update((prior.key, target.key))
    for n, other in enumerate(other_games):
        if n % 128 == 0:
            check()
        matches = {seen[label].key for label in families(other) if label in seen}
        if not matches:
            continue
        # The user chose one copy. An unselected copy with no picture
        # must not prevent that choice. Never load it into the work queue.
        if not (other.personal or other.displayed or other.related_art or other.pinned):
            try:
                saved = album.read(other.key)
            except (ValueError, OSError):
                pass  # An unreadable album is not an empty album.
            else:
                if not saved.choice and not saved.pictures:
                    continue
        denied.update(matches)
    return denied


def connections(catalog, games, systems, check):
    """Keep real, unlisted Library games visible without assigning a public identity.

    Positive IDs belong to the immutable directory. Negative IDs exist only
    in this browser snapshot, and can never identify an artwork source.
    """
    linked = {}
    private, groups, reserved, claims = {}, {}, set(), {}
    platforms = {row['key']: row for row in systems}
    for number, local in enumerate(games):
        if not number % 128:
            check()
        local = local.observed()
        if not local.key or not local.signature or not local.present():
            continue
        ident = catalog.identify(local.platform, local.title, local.stem)
        if not ident:
            title = local.display or clean_text(local.title, 512) or clean_text(local.stem, 512) or 'Untitled game'
            label = local.system_name or 'Other games'
            system = local.platform or 'local.' + sha256(label.encode()).hexdigest()
            if system not in platforms:
                row = dict(key=system, name=label, family='My Library', kind='local', games=0, covers=0)
                platforms[system] = row
                systems.append(row)
            ident = groups.setdefault((system, local.key), -1-len(groups))
            if ident not in private:
                platforms[system]['games'] += 1
                private[ident] = Listing(ident, system, platforms[system]['name'], title, None, '',
                                         'My Library', '', None)
            reserved.update(_claims(system, local.title, local.stem, title))
        else:
            official = catalog.listing(ident).title
            main = (local.platform, cover_family(official))
            for label in _claims(local.platform, local.title, local.stem, local.display, official):
                prior, other = claims.setdefault(label, (main, ident))
                if other != ident or local.artwork or local.related_art or local.pinned:
                    reserved.update((label, main, prior))
        linked.setdefault(ident, []).append(local)
    # An unresolved Japanese alias, for example, must also veto a second
    # cover under the public title, regardless of scan order.
    reserved.update({main for label, (main, _) in claims.items() if label in reserved})
    if private:
        systems.sort(key=lambda row: row['name'].casefold())
    return linked, private, frozenset(reserved)


def cover_id(system, title, source, ident):
    # IDs for names added to the index may move on a rebuild. Bind saved
    # covers by the full system/title pair and stable source identity.
    fields = (system, title, source, str(ident) if source == 'LaunchBox' else '')
    return sha256('\0'.join(fields).encode('utf-8')).hexdigest()


def identity(item):
    return cover_id(item.system, item.title, item.source, item.ident)


def primary_scope(system, title):
    """Serialize requests across spellings and metadata changes, never assign artwork by similarity."""
    return sha256(('primary\0' + system + '\0' + cover_family(title)).encode()).hexdigest()


def cover_scope(item):
    return primary_scope(item.system, item.title)


class SavedCovers:
    """Reuse an approved local album in the catalog without declaring a game installed."""
    def __init__(self, artwork):
        self.album = Album(artwork)
        self.root = self.album.images.parent
        self.keys = {}
        self.entry = None
        self.damaged = False
        try:
            with file_guard.directory(self.root) as folder:
                self.entry = folder.info(_LINKS)
                if self.entry is None:
                    return
                raw = folder.read(_LINKS, limit=24 << 20, expected=self.entry)
            known = read_record(raw)
            if not self._valid(known):
                raise ValueError('Invalid saved cover list.')
            self.keys = known
        except FileNotFoundError:
            self.damaged = self.entry is not None
        except (OSError, ValueError, TypeError):
            self.damaged = True

    @staticmethod
    def _valid(records):
        return (len(records) <= 100000 and
                all(isinstance(v, list) and len(v) == 2 and
                    all(isinstance(h, str) and re.fullmatch('[a-f0-9]{64}', h) for h in (k, *v))
                    for k, v in records.items()))

    def require_current(self):
        """A missing, damaged or newly published approval cannot enable a second transfer."""
        if self.damaged:
            raise ValueError('Check the saved cover list before downloading.')
        try:
            with file_guard.directory(self.root) as folder:
                folder.verify(_LINKS, self.entry)
        except FileNotFoundError:
            if self.entry is not None:
                raise file_guard.Changed('The saved cover list disappeared.')

    def another_spelling(self, directory, item, *, cache=None):
        """An older approved album can veto a transfer, never identify a different game."""
        if cache:
            scope = cover_scope(item)
            for alias, in directory.db.execute('SELECT alias FROM aliases WHERE game=?', (item.ident,)):
                other = primary_scope(item.system, release_name(alias))
                if other != scope and cache.claimed(other):
                    return True
        if not self.keys:
            return False
        base = cover_family(item.title)
        if not base:
            return True
        # Match only a small range in the existing (system, sort, id) index.
        # A sequel sharing a prefix is not an alternate cover of the original.
        rows = directory.db.execute(
            'SELECT system,title,source,id FROM games WHERE system=? AND sort>=? AND sort<? AND id<>?',
            (item.system, base, base + '\U0010ffff', item.ident))
        return any(cover_family(row['title']) == base and cover_id(*row) in self.keys for row in rows)

    def selected(self, item):
        record = self.keys.get(identity(item))
        if record:
            key, choice = record
            try:
                current = self.album.read(key)
                pin = current.choice.removeprefix('3d:')
                # Never substitute another image if an explicit selection disappears.
                wanted = pin if pin and pin != '3d' else choice
                for im in self.album.available(current):
                    if im.choice == wanted:
                        return im
            except (OSError, ValueError):
                pass
        return None

    def path(self, item):
        picture = self.selected(item)
        return picture.path if picture else ''

    def publish(self, links):
        """Only locally confirmed album references. No paths, settings or ownership flags."""
        if not links:
            return
        self.require_current()
        with file_guard.directory(self.root, create=True) as directory:
            before = directory.info(_LINKS)
            file_guard.require(_LINKS, self.entry, before)
            if before:
                current = read_record(directory.read(_LINKS, limit=24 << 20, expected=before))
                if current != self.keys:
                    raise file_guard.Changed('The stored cover list changed.')
            # An old approval is immutable. The user can still change their
            # selection in the original album at any time.
            updated = {**links, **self.keys}
            if updated == self.keys:
                return
            if not self._valid(updated):
                raise ValueError('Invalid saved cover links.')
            data = json.dumps(updated, separators=(',', ':')).encode()
            if len(data) > 24 << 20:
                raise ValueError('Too many saved cover links.')
            self.entry = directory.write(_LINKS, data, expected=before)
            self.keys = updated


def compatible_market(wanted, actual):
    if not wanted:
        return True
    if not actual:
        return False
    actual = REGIONS.get(actual.lower(), actual)
    return actual in (REGIONS.get(wanted.lower(), wanted), 'World')


def primary_for(catalog, target, sources):
    """A miss or an ambiguous name is final. Never fall through to a regional variant."""
    if not catalog.single_fronts:
        return None
    ident = catalog.identify(target.platform, target.title, target.stem)
    if not ident:
        return None
    row = catalog.listing(ident)
    if not row or not row.primary_allowed:
        return None
    asset = row.picture.asset()
    if asset.source not in sources:
        return None
    if not compatible_market(target.region, asset.region):
        return None
    return row


def _local_image(cache, saved, item, region):
    existing = saved.selected(item)
    if existing:
        if (existing.role in ('front', 'render') and compatible_market(region, existing.region)
                and cache._verified(Path(existing.path).name) == existing.path):
            return existing
        return None
    if (saved.damaged or identity(item) in saved.keys or not item.picture
            or not compatible_market(region, item.picture.region)):
        return None
    current = cache.for_title(identity(item), scope=cover_scope(item), verify=True, picture=item.picture)
    if current:
        if current[0] != item.picture.key:
            return None
        path = current[1]
    else:
        path = cache.find(item.picture, verify=True)
    if path:
        asset = item.picture.asset()
        return Image('front', path, asset.source, asset.region, asset.reference)
    return None


def fill_local_covers(games, directory, styles, check):
    """Single offline pass on the scan worker, even with automatic retrieval off."""
    from services.artwork.collection import paint_choice

    missing = (g for g in games if not (g.artwork or getattr(g, 'artwork_items', ())
                                        or getattr(g, 'artwork_choice', '')
                                        or getattr(g, 'artwork_explicit', '')))
    try:
        with open_catalog() as catalog:
            cache, saved = ImageCache(directory), SavedCovers(directory)
            for game in missing:
                check()
                target = Target.from_game(game)
                if not (target.key and target.stem):
                    if target.key and not target.stem:
                        game.artwork_note = 'This edition has no verified cover of its own.'
                    continue
                ident = catalog.identify(target.platform, target.title, target.stem)
                if not ident:
                    game.artwork_note = 'No exact game and system match in the catalog.'
                    continue
                try:
                    if cache.album.read(target.key).pictures:
                        continue
                    item = catalog.listing(ident)
                    image = _local_image(cache, saved, item, target.region)
                    if image:
                        game.artwork = paint_choice(game, (image,), '', styles)
                    elif not item.picture:
                        game.artwork_note = catalog.no_cover_reason(ident)
                    elif not item.primary_allowed:
                        game.artwork_note = 'This edition has no verified cover of its own.'
                    elif not compatible_market(target.region, item.picture.region):
                        game.artwork_note = 'No verified cover for this region.'
                except (OSError, ValueError, RecursionError):
                    continue  # An unreadable image cannot block importing games.
    except (OSError, ValueError, sqlite3.Error):
        # The optional catalog may not be installed, or it may need repair.
        return


def attach_cover(cache, item, key, before, path):
    """Publish a cover only for a still-empty, unchanged album."""
    record = cache.album.read(key)
    if record != before:
        raise file_guard.Changed('The game artwork changed. No picture was replaced.')
    if record.choice or cache.album.available(record):
        return record
    if path != cache.find(item.picture, verify=True):
        raise ValueError('The saved cover changed before it could be attached.')
    asset = item.picture.asset()
    image = Image('front', path, asset.source, asset.region, asset.reference)
    return cache.album.update(key, pictures=(image,), expected=before)
