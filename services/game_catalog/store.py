"""A versioned, immutable game catalog. A browser row is never a launch request."""
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from itertools import zip_longest
import fcntl
import json
from pathlib import Path
import re
import sqlite3

from config.paths import data_home
from services import file_guard
from .build import APP_ID, FORMAT
from .media import Picture
from .platforms import DISCOVERY_ONLY, alternate_edition, cover_variant, match_name, release_name, search_name

POINTER = 'current.json'
MAX_DATABASE = 4 << 30
PAGE_SIZE = 48


def home():
    return data_home() / 'retrovault' / 'game-catalog'


def snapshot(folder=None):
    try:
        return file_guard.read((folder or home()) / POINTER, limit=1024)
    except FileNotFoundError:
        return None


def _unpack(note):
    try:
        data = json.loads(note)
        digest, size = data['sha256'], data['size']
        if (data['format'] != FORMAT or not re.fullmatch('[0-9a-f]{64}', digest)
                or type(size) is not int or not 0 < size <= MAX_DATABASE):
            raise ValueError
        return digest, size
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError('The saved game directory needs to be refreshed.') from exc


def _open(path):
    db = sqlite3.connect(path.absolute().as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0.3)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA cache_size=-16384')
        if (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID
                or db.execute('PRAGMA user_version').fetchone()[0] != FORMAT):
            raise ValueError('Please update the game catalog.')
        db.row_factory = sqlite3.Row
        return db
    except BaseException:
        db.close()
        raise


@lru_cache(maxsize=4)
def _verified(path, identity, digest, size):
    with file_guard.directory(path.parent) as root:
        before = root.info(path.name)
        if identity != file_guard.identity(before) or before.st_size != size:
            raise ValueError('The game directory changed.')
        with file_guard.regular(root.fd, path.name, expected=before) as (stream, _):
            if file_guard.fingerprint(stream.fileno(), size).hex() != digest:
                raise ValueError('The local game catalog did not pass its integrity check.')
    return True


@contextmanager
def open_catalog(folder=None, *, note=None):
    folder = folder or home()
    note = snapshot(folder) if note is None else note
    if not note:
        raise FileNotFoundError('Set up the game catalog to begin.')
    digest, size = _unpack(note)
    path = folder / (digest + '.sqlite')
    with file_guard.directory(folder) as store:
        before = store.info(path.name)
        if before is None:
            raise ValueError('The directory file is missing. Refresh the catalog.')
        _verified(path, file_guard.identity(before), digest, size)
        db = _open(path)
        try:
            store.verify(path.name, before)
            yield Catalog(db, note)
            store.verify(path.name, before)
        finally:
            db.close()


def _only_stricter_fronts(prior, current, check):
    """One-way change of matching rules, never permission to drop or replace source data."""
    if prior.single_fronts or not current.single_fronts:
        return False
    before, after = prior.summary(), current.summary()
    # The condensed image list now includes veto flags. All the underlying
    # system lists and the original provider metadata have to match.
    def sources(data):
        return {k: v for k, v in data['sources'].items() if k != 'Libretro covers'}
    if (not sources(before).get('LaunchBox') or sources(before) != sources(after)
            or before['stats']['systems'] != after['stats']['systems']):
        return False
    query = """SELECT g.id,g.system,g.title,g.year,g.studio,g.edition,g.source,g.sort,
                      g.has_cover,c.game,c.kind,c.region,c.name,c.folder,c.collection,c.blob,c.size,c.crc,c.rank
               FROM games g LEFT JOIN covers c ON c.game=g.id ORDER BY g.id"""
    blocked = {r[0] for r in current.db.execute('SELECT game FROM withheld')}
    rows = zip_longest(prior.db.execute(query), current.db.execute(query))
    total = original = kept = 0
    for old, new in rows:
        if total % 4096 == 0:
            check()
        if old is None or new is None or old[:8] != new[:8]:
            return False
        total += 1
        original += old[8]
        kept += new[8]
        if old[8:] != new[8:] and not (old[8] == 1 and new[8] == 0 and new[9] is None and new[0] in blocked):
            return False
    return (total == before['stats']['listings'] == after['stats']['listings']
            and original == before['stats']['covers'] and kept == after['stats']['covers'])


def publish(compiled, expected, *, folder=None, check=lambda: None):
    """Verify and publish bytes before moving the pointer. Keep the last usable snapshot."""
    folder = folder or home()
    with file_guard.directory(folder, create=True, lock=fcntl.LOCK_EX) as store:
        previous = store.info(POINTER)
        if snapshot(folder) != expected:
            raise file_guard.Changed('Another catalog update finished first.')
        with file_guard.directory(compiled.parent) as src:
            with file_guard.regular(src.fd, compiled.name) as (stream, info):
                if not 0 < info.st_size <= MAX_DATABASE:
                    raise ValueError('Unexpected game catalog size.')
                digest = file_guard.fingerprint(stream.fileno(), info.st_size)
                name = digest.hex() + '.sqlite'
                check()
                if store.info(name) is None:
                    with store.writer(name, expected=None, digest=digest, check=check) as writer:
                        while part := stream.read(1024*1024):
                            check()
                            writer.stream.write(part)
        note = json.dumps(dict(format=FORMAT, sha256=digest.hex(), size=info.st_size),
                          separators=(',', ':')).encode()
        with open_catalog(folder, note=note) as catalog:
            stats = catalog.summary()['stats']
            if not stats['listings'] or not stats['systems']:
                raise ValueError('Empty catalog. The last good one is still available.')
            if expected:
                with open_catalog(folder, note=expected) as prior:
                    old = prior.summary()['stats']
                    if (stats['listings'] < old['listings'] * .95
                            or (stats['covers'] < old['covers'] * .95
                                and not _only_stricter_fronts(prior, catalog, check))
                            or any(stats.get(k, 0) < old.get(k, 0)
                                   for k in ('software lists', 'artwork collections'))):
                        raise ValueError('Incomplete update. Kept the previous game directory.')
        check()
        if expected != note:
            store.write(POINTER, note, expected=previous, check=check)
        if snapshot(folder) != note:
            raise file_guard.Changed('Could not verify the published game directory.')
        return note


@dataclass(frozen=True)
class Listing:
    ident: int
    system: str
    system_name: str
    title: str
    year: int | None
    studio: str
    source: str
    edition: str
    picture: Picture | None

    @property
    def primary_allowed(self):
        """Apply today's exclusions to existing catalogs without touching saved art."""
        if (self.ident <= 0 or not self.picture or self.system in DISCOVERY_ONLY
                or self.edition in ('DLC', 'ROM Hack', 'Unreleased') or cover_variant(self.title)):
            return False
        return not self.picture.collection or not cover_variant(self.picture.name.rsplit('.', 1)[0])


def _listing(row):
    pic = None
    if row['kind']:
        pic = Picture(*(row[k] for k in ('kind', 'region', 'name', 'folder', 'collection', 'blob', 'size', 'crc')))
        pic.asset()  # Validate before a request can be offered.
    return Listing(*(row[k] for k in ('id', 'system', 'label', 'title', 'year', 'studio', 'source', 'edition')), pic)


_SELECT = """SELECT g.id,g.system,s.name AS label,g.title,g.year,g.studio,g.source,g.edition,
              c.kind,c.region,c.name,c.folder,c.collection,c.blob,c.size,c.crc
              FROM games g JOIN systems s ON s.key=g.system LEFT JOIN covers c ON c.game=g.id"""


class Catalog:
    def __init__(self, db, note=None):
        self.db, self.note = db, note
        self.single_fronts = bool(db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='withheld'").fetchone())

    def no_cover_reason(self, ident):
        if self.single_fronts:
            row = self.db.execute('SELECT reason FROM withheld WHERE game=?', (ident,)).fetchone()
            if row:
                if row[0] in ('alternate', 'edition'):
                    return 'Alternate edition · skipped'
                if row[0] == 'shared':
                    return 'Picture shared by several games · skipped'
                return 'More than one possible match · skipped'
        return 'No verified cover'

    def summary(self):
        return {k: json.loads(v) for k, v in self.db.execute('SELECT key,value FROM info')}

    def systems(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM systems ORDER BY name COLLATE NOCASE')]

    def listing(self, ident):
        found = self.db.execute(_SELECT + ' WHERE g.id=?', (ident,)).fetchone()
        return _listing(found) if found else None

    def identify(self, system, title, stem=''):
        """Exact same-system names only. Don't select a conflicting alias or a modified game."""
        if (not system or system in DISCOVERY_ONLY or not title
                or any(alternate_edition(t) for t in (title, stem) if t)):
            return None
        names = {match_name(release_name(t)) for t in (title, stem) if t}
        if not names or '' in names:
            return None
        marks = ','.join('?' for _ in names)
        rows = self.db.execute('SELECT DISTINCT game FROM names WHERE system=? AND match IN (' +
                               marks + ') LIMIT 2', (system, *sorted(names))).fetchall()
        if len(rows) != 1:
            return None
        # A known display title is insufficient when a second, unrecognized
        # cartridge name is present. Both must resolve to this same listing.
        if len(names) > 1:
            count, = self.db.execute('SELECT count(*) FROM names WHERE system=? AND game=? AND match IN ('
                                     + marks + ')', (system, rows[0][0], *sorted(names))).fetchone()
            if count != len(names):
                return None
        return rows[0][0]

    def browse(self, search='', system='', view='all', linked=(), offset=0, limit=PAGE_SIZE, *,
               private=None):
        if (not 1 <= limit <= 120 or not 0 <= offset <= 10_000_000 or
                view not in ('all', 'linked', 'unowned', 'covered', 'missing')):
            raise ValueError('Invalid catalog view.')
        conditions, args = [], []
        if system:
            if self.db.execute('SELECT 1 FROM sections WHERE system=? LIMIT 1', (system,)).fetchone():
                conditions.append('(g.system=? OR g.id IN (SELECT game FROM sections WHERE system=?))')
                args.append(system)
            else:
                conditions.append('g.system=?')
            args.append(system)
        if view in ('covered', 'missing'):
            conditions.append('g.has_cover=?')
            args.append(int(view == 'covered'))
        if view in ('linked', 'unowned') and (linked or view == 'linked'):
            if not linked:
                return 0, ()
            op = 'IN' if view == 'linked' else 'NOT IN'
            conditions.append(f'g.id {op} (SELECT value FROM json_each(?))')
            args.append(json.dumps(list(linked)))
        text = search_name(search[:128])
        short_matches = None
        if len(text) >= 3:
            conditions.append('g.id IN (SELECT rowid FROM lookup WHERE lookup MATCH ?)')
            args.append('"' + text + '"')
        elif text:
            # The trigram index cannot search one- or two-character aliases.
            # Use the (system, match, game) key for each system, including
            # shared boards. This only ranks results; identify stays strict.
            exact = self.db.execute(
                'SELECT n.game FROM systems s CROSS JOIN names n '
                'WHERE n.system=s.key AND n.match=?', (match_name(search[:128]),)).fetchall()
            clause = '(g.sort>=? AND g.sort<?)'
            args.extend((text, text + '\U0010ffff'))
            if exact:
                short_matches = json.dumps([row[0] for row in exact])
                clause = '(' + clause + ' OR g.id IN (SELECT value FROM json_each(?)))'
                args.append(short_matches)
            conditions.append(clause)
        elif search.strip():
            conditions.append('instr(g.title,?)>0')
            args.append(search.strip()[:128])
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        count, = self.db.execute('SELECT count(*) FROM games g' + where, args).fetchone()
        local = {}
        if private and view in ('all', 'linked', 'missing'):
            member_ids = set(linked) if view == 'linked' else None
            for gid, item in private.items():
                if ((system and item.system != system) or (member_ids is not None and gid not in member_ids)):
                    continue
                title = search_name(item.title)
                if text:
                    if not (text in title if len(text) >= 3 else title.startswith(text)):
                        continue
                elif search.strip() and search.strip()[:128] not in item.title:
                    continue
                local[gid] = title
        order = 'g.sort, g.id'
        ordering = []
        if text:
            # A match on an alias must not outrank the game the user spelled out.
            order = '(substr(g.sort,1,?)=?) DESC,g.has_cover DESC,' + order
            ordering = [len(text), text]
            if short_matches:
                order = '(g.id IN (SELECT value FROM json_each(?))) DESC,' + order
                ordering.insert(0, short_matches)
            order = '(g.sort=?) DESC,' + order
            ordering.insert(0, text)
        if local:
            # Merge before pagination. Only sort keys and negative IDs enter
            # the read-only query. No filenames, file paths or ownership flags
            # are persisted in the downloaded catalog.
            keys = ('SELECT g.id FROM (SELECT g.id,g.sort,g.has_cover FROM games g' + where +
                    ' UNION ALL SELECT CAST(key AS INTEGER),value,0 FROM json_each(?)) g'
                    ' ORDER BY ' + order + ' LIMIT ? OFFSET ?')
            page = [r[0] for r in self.db.execute(keys, (*args, json.dumps(local), *ordering, limit, offset))]
            return count + len(local), tuple(private[k] if k < 0 else self.listing(k) for k in page)
        query = _SELECT + where + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?'
        return count, tuple(_listing(row) for row in self.db.execute(query, (*args, *ordering, limit, offset)))
