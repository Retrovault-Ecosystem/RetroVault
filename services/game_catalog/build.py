"""Offline build of the local game directory. The input is public metadata only.

Unlike a Library scan, this never registers a file, adds a game to a playlist,
changes a setting or contacts a media server. Preserve one front per title.
"""
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from services.artwork.catalog import GUID, region_of
from .media import FRONT, FOLDERS, Picture, valid_filename
from .pins import DATABASES
from .platforms import (SYSTEMS, REPOSITORIES, RVVM, alternate_edition, clean_text, cover_family,
                         cover_variant, external_key, match_name, primary_label, release_name,
                         search_name, title_family)
from .readers import archive, entries, records, verify_database
from .thumbnail_pins import THUMBNAILS
from .supplement import (MOBILE, PORTS, SOFTWARE, TITLE_LIST, mobile_names, platform_names,
                         software, software_names, tic_games)

FORMAT = 1
APP_ID = 0x52564341
GEN_ID = 100_000_000
SCHEMA = """
    CREATE TABLE systems (key TEXT PRIMARY KEY, name TEXT, family TEXT, kind TEXT,
        games INTEGER DEFAULT 0, covers INTEGER DEFAULT 0) WITHOUT ROWID;
    CREATE TABLE games (id INTEGER PRIMARY KEY, system TEXT NOT NULL REFERENCES systems(key),
        title TEXT NOT NULL, year INTEGER, studio TEXT, edition TEXT, source TEXT,
        sort TEXT, has_cover INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE names (system TEXT, match TEXT, game INTEGER REFERENCES games(id),
        PRIMARY KEY(system,match,game)) WITHOUT ROWID;
    CREATE TABLE aliases (game INTEGER REFERENCES games(id), alias TEXT,
        PRIMARY KEY(game,alias)) WITHOUT ROWID;
    CREATE TABLE sections (system TEXT REFERENCES systems(key), game INTEGER REFERENCES games(id),
        PRIMARY KEY(system,game)) WITHOUT ROWID;
    CREATE TABLE covers (game INTEGER PRIMARY KEY REFERENCES games(id),
        kind TEXT, region TEXT, name TEXT, folder TEXT, collection TEXT, blob TEXT,
        size INTEGER, crc INTEGER, rank INTEGER, contested INTEGER);
    CREATE TEMP TABLE front_claims (game INTEGER, rank INTEGER, blob TEXT, crc INTEGER);
    CREATE TABLE withheld (game INTEGER PRIMARY KEY REFERENCES games(id), reason TEXT NOT NULL);
    CREATE TABLE coverage (system TEXT, source TEXT, kind TEXT, amount INTEGER,
        PRIMARY KEY(system,source,kind)) WITHOUT ROWID;
    CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
INDEXES = """
    CREATE INDEX alphabet ON games(sort,id);
    CREATE INDEX collection_order ON games(system,sort,id);
    CREATE INDEX art_order ON games(has_cover,sort,id);
    CREATE INDEX system_art_order ON games(system,has_cover,sort,id);
"""


def _year(raw):
    text = str(raw or '')[:4]
    return int(text) if re.fullmatch('[12][0-9]{3}', text) else None


def _number(value, maximum):
    return int(value) if (value and len(value) <= 10 and value.isascii() and
                          value.isdecimal() and int(value) < maximum) else None


def _preference(region):
    order = ('North America', 'World', '', 'United States', 'USA', 'Europe', 'Japan')
    return order.index(region) if region in order else len(order)


def _title(name):
    if not isinstance(name, str) or '\ufffd' in name:
        return ''
    return clean_text(name, 512)


def _is_firmware(name):
    return name.upper().startswith(('[BIOS]', '[FIRMWARE]', '[DEVICE]'))


def _mark(slot, name, game):
    if not name:
        return
    if slot.setdefault(name, game) != game:
        slot[name] = 0   # ambiguity always survives a third observation


class Builder:
    """A single writer working only on a fresh, unpublished SQLite database."""
    def __init__(self, db, report):
        self.db = db
        self.report = report
        self.counts = defaultdict(Counter)
        self.stats = Counter()
        self.systems = set(SYSTEMS)
        self.counter = GEN_ID
        self.official = {}
        self.game_wave = {}
        self.sources = {}
        self.groups = {}
        self.arcade_sets = {}
        self.arcade_names = {}
        self.nonstandard = set()
        self.mappings = lru_cache(maxsize=2)(self._mapping)
        self.db.executescript(f"""
            PRAGMA page_size=8192;
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA foreign_keys=ON;
            PRAGMA cache_size=-98304;
            PRAGMA max_page_count=524288;
            PRAGMA application_id={APP_ID};
            PRAGMA user_version={FORMAT};
        """ + SCHEMA)
        self.db.executemany('INSERT INTO systems(key,name,family,kind) VALUES(?,?,?,?)',
                            ((k, *vals) for k, vals in SYSTEMS.items()))

    def _system(self, name):
        system = external_key(name)
        if system not in self.systems:
            self.db.execute("INSERT INTO systems(key,name,family,kind) VALUES(?,?,?,?)",
                            (system, name, 'More systems', 'catalog'))
            self.systems.add(system)
        return system

    def _mapping(self, system):
        values = {}
        for name, game in self.db.execute('SELECT match,game FROM names WHERE system=?', (system,)):
            _mark(values, name, game)
        return values

    def _title(self, system, title, source, year=None, studio='', edition='', game=None):
        if not game:
            self.counter += 1
            game = self.counter
        self.db.execute('''INSERT INTO games(id,system,title,year,studio,edition,source,sort)
                            VALUES(?,?,?,?,?,?,?,?)''',
                        (game, system, title, _year(year), clean_text(studio), clean_text(edition, 100),
                         source, search_name(title) or title.casefold()))
        self.alias(system, game, title, primary=True)
        if cover_variant(title):
            self.nonstandard.add(game)
        return game

    def alias(self, system, game, title, *, primary=False):
        key = match_name(title)
        if key:
            self.db.execute('INSERT OR IGNORE INTO names VALUES(?,?,?)', (system, key, game))
        if not primary:
            self.db.execute('INSERT OR IGNORE INTO aliases VALUES(?,?)', (game, title))

    def merge(self, system, title, source, year=None, studio='', edition=''):
        # Never carry artwork across systems or silently pick between homonyms.
        key = match_name(title)
        group = self.mappings(system)
        existing = group.get(key) if key else None
        if existing:
            return existing
        if existing == 0:
            self.stats['ambiguous listings'] += 1
            return None
        game = self._title(system, title, source, year, studio, edition)
        _mark(group, key, game)
        return game

    def _cover(self, game, pic, rank, *, contested=False):
        # Repeated identical rows add no authority. Two distinct images tied
        # for first are a veto, regardless of the order of the source records.
        # Only an unambiguous higher priority can resolve a lower-tier tie.
        self.db.execute('INSERT INTO front_claims VALUES(?,?,?,?)', (game, rank, pic.blob, pic.crc))
        self.db.execute("""INSERT INTO covers VALUES(?,?,?,?,?,?,?,?,?,?,?)
             ON CONFLICT(game) DO UPDATE SET kind=excluded.kind, region=excluded.region,
              name=excluded.name, folder=excluded.folder, collection=excluded.collection,
              blob=excluded.blob, size=excluded.size, crc=excluded.crc, rank=excluded.rank,
              contested=(excluded.contested OR excluded.rank=covers.rank)
              WHERE excluded.rank<covers.rank OR
                 (excluded.rank=covers.rank AND (excluded.contested OR
                      excluded.blob<>covers.blob OR excluded.crc IS NOT covers.crc OR
                      (excluded.blob='' AND excluded.name<>covers.name)))""",
                        (game, pic.kind, pic.region, pic.name, pic.folder, pic.collection,
                         pic.blob, pic.size, pic.crc, rank, contested))

    def metadata(self, path):
        """Authoritative DatabaseID links. Never associate scans by a text search."""
        self.report('Reading game titles')
        source = 'LaunchBox'
        with archive(path) as z:
            from hashlib import file_digest
            with Path(path).open('rb') as verified:
                self.sources[source] = file_digest(verified, 'sha256').hexdigest()
            with z.open('Metadata.xml') as stream:
                for number, (tag, row) in enumerate(entries(stream)):
                    if number % 20000 == 0:
                        self.report(f'Reading game directory · {number:,} records')
                    if tag == 'Platform':
                        if name := clean_text(row.get('Name'), 160):
                            self._system(name)
                        continue
                    gid = _number(row.get('DatabaseID'), GEN_ID)
                    if tag == 'Game':
                        self.stats['directory records'] += 1
                        title = _title(row.get('Name'))
                        platform = clean_text(row.get('Platform'), 160)
                        if not gid or not title or not platform:
                            self.stats['unusable directory records'] += 1
                            continue
                        system = self._system(platform)
                        # This console is published under two platform names.
                        # Only merge exact cross-list matches from the same
                        # studio. Ignore the duplicate's artwork entirely.
                        if platform in ('GameWave', 'Game Wave Family Entertainment System'):
                            pair = title, clean_text(row.get('Developer'))
                            if pair[1] and self.game_wave.setdefault(pair, platform) != platform:
                                self.stats['duplicate platform entries skipped'] += 1
                                continue
                        self._title(system, title, source, row.get('ReleaseYear') or row.get('ReleaseDate'),
                                    row.get('Developer'), row.get('ReleaseType'), gid)
                        self.official[gid] = system
                        if row.get('ReleaseType') in ('DLC', 'ROM Hack', 'Unreleased'):
                            self.nonstandard.add(gid)
                        self.counts[system, source]['titles'] += 1
                    elif tag == 'GameAlternateName':
                        self.stats['alternate names'] += 1
                        if gid in self.official and (title := _title(row.get('AlternateName'))):
                            self.alias(self.official[gid], gid, title)
                        else:
                            self.stats['unusable alternate names'] += 1
                    elif tag == 'GameImage':
                        self.stats['image references'] += 1
                        if row.get('Type') != FRONT:
                            self.stats['non-front images skipped'] += 1
                            continue
                        if gid in self.nonstandard:
                            self.stats['alternate release covers skipped'] += 1
                            # Still count its claim on a shared picture. Otherwise removing
                            # this edition could make someone else's cover look unique.
                        fn = row.get('FileName', '')
                        crc = _number(row.get('CRC32'), 2**32)
                        if gid not in self.official or not GUID.fullmatch(fn) or crc is None:
                            self.stats['unusable front references'] += 1
                            continue
                        region = clean_text(row.get('Region'), 64)
                        self._cover(gid, Picture(FRONT, region, fn, crc=crc), _preference(region))
                        self.counts[self.official[gid], source]['candidate fronts'] += 1
            if 'Mame.xml' in z.namelist():
                with z.open('Mame.xml') as stream:
                    self._arcade(stream)
        self.db.commit()

    def _arcade(self, stream):
        # Restrict subsets to MAME driver families. Never label arbitrary arcade
        # titles as belonging to a specific hardware board.
        boards = {'capcom/cps1.cpp': 'libretro.arcade.capcom.cps.1',
                  'capcom/cps2.cpp': 'libretro.arcade.capcom.cps.2',
                  'capcom/cps3.cpp': 'libretro.arcade.capcom.cps.3',
                  'sega/lindbergh.cpp': 'libretro.sega.lindbergh'}
        families = {'gaelco/': 'libretro.arcade.gaelco', 'cinematronics/dlair.cpp': 'libretro.arcade.laserdisc.arcade',
                    'sega/segald.cpp': 'libretro.arcade.laserdisc.arcade',
                    'dataeast/deco_ld.cpp': 'libretro.arcade.laserdisc.arcade'}
        for number, (tag, row) in enumerate(entries(stream)):
            if number % 10000 == 0:
                self.report(f'Reading arcade titles · {number:,}')
            if tag != 'MameFile' or row.get('IsNonArcade') == 'true':
                continue
            name = _title(row.get('Name'))
            if not name or _is_firmware(name):
                continue
            # MAME lists distinct sets per board revision. Only the published
            # game title is a catalog entry. A set ID by itself cannot authorize
            # an image request, including for a bootleg of another set.
            short = row.get('FileName', '')
            special = any(row.get(key) == 'true' for key in ('IsHack', 'IsPrototype', 'IsBootleg'))
            if not special and re.fullmatch('[0-9A-Za-z_-]{1,48}', short):
                _mark(self.arcade_sets, short, name)
            if not special:
                _mark(self.arcade_names, match_name(name), name)
            driver = row.get('Source', '')
            system = boards.get(driver) or next((v for k, v in families.items() if driver.startswith(k)), '')
            if not system:
                continue
            self.groups.setdefault(system, set()).add(name)

    def arcade_title(self, name, rom):
        """Only collapse a suffix when MAME independently identifies the base game."""
        short = rom.removesuffix('.zip') if isinstance(rom, str) else ''
        official = self.arcade_sets.get(short)
        # Later databases list an individual chip instead of the cabinet name.
        # Keep translated names and genuinely different titles separate.
        base = re.sub(r'(?:\s+\([^()]+\))+$', '', name)
        match = match_name(base)
        canonical = official or self.arcade_names.get(match)
        if canonical and match and match_name(canonical) == match:
            return canonical
        return name

    def section(self, system, game, provider):
        if game and self.db.execute('''INSERT OR IGNORE INTO sections
                SELECT ?,id FROM games WHERE id=? AND system!=?''', (system, game, system)).rowcount:
            self.counts[system, provider]['title links'] += 1

    def supplemental_titles(self, folder):
        """Board filters refer to Arcade rows, never to duplicate playable records."""
        for system, names in self.groups.items():
            for name in sorted(names):
                game = self.merge('platform.arcade', title_family(name, 'MAME'), 'MAME')
                self.section(system, game, 'MAME')
        for system, title in PORTS.items():
            self.merge(system, title, 'Libretro core info')
            self.counts[system, 'Libretro core info']['titles'] += 1
        for label, (system, *_) in SOFTWARE.items():
            file = folder / (label + '.xml')
            if not file.is_file():
                continue
            self.report('Reading software list · ' + label)
            for value, year, publisher, sgb in software(label, file):
                self.counts[system, 'MAME']['software records'] += 1
                name = _title(value)
                if name and not _is_firmware(name):
                    game = self.merge(system, title_family(name, label), 'MAME', year, publisher, 'Software list')
                    if sgb:
                        self.section('libretro.nintendo.super.game.boy', game, 'MAME')
            self.stats['software lists'] += 1
        for label, (system, *_) in MOBILE.items():
            for value in mobile_names(label, folder.parent / 'lists' / (label + '.dat')):
                if name := _title(value):
                    self.merge(system, title_family(name, label), 'Libretro')
                    self.counts[system, 'Libretro']['mobile records'] += 1
            self.stats['mobile lists'] += 1
        for system, source, titles in platform_names():
            if system not in SYSTEMS:
                raise ValueError('Unknown system in the additional game lists.')
            for title in titles:
                if not title or _title(title) != title or not match_name(title):
                    raise ValueError('Unexpected title in the additional game lists.')
                if system == RVVM:
                    # A Debian package is a Linux release. Offer a secondary
                    # filter, never infer a native port or matching VM file.
                    game = self.merge(self._system('Linux'), title, source)
                    self.section(system, game, source)
                else:
                    self.merge(system, title, source)
                self.counts[system, source]['listed names'] += 1
            self.stats['additional lists'] += 1
            self.stats['additional names'] += len(titles)
        # Computer software lists include applications, firmware, magazines
        # and revisions as well as games. Only use the reviewed title subset.
        for system, label, titles in software_names():
            # A fresh metadata release can remove a catalog-only platform.
            # Do not assign those names to another system by approximation.
            if system not in self.systems:
                self.stats['unavailable system lists'] += 1
                continue
            for title, year, publisher in titles:
                if (not match_name(title) or _title(title) != title or cover_variant(title)
                        or _is_firmware(title) or (year and not _year(year))
                        or clean_text(publisher, 100) != publisher):
                    raise ValueError('Unexpected game in an additional software list.')
                self.merge(system, title, 'MAME', year, publisher, 'Software list')
            self.counts[system, 'MAME']['selected games · ' + label] += len(titles)
            self.stats['additional software lists'] += 1
            self.stats['additional software names'] += len(titles)
        self.sources['Additional titles'] = TITLE_LIST

    def database(self, system_name, raw):
        verify_database(system_name, raw)
        system = REPOSITORIES[system_name]
        releases = tic_games() if system_name == 'TIC-80' else None
        seen = {}
        count = self.counts[system, 'Libretro']
        for i, row in enumerate(records(raw)):
            if i % 12500 == 0:
                self.report(f'Reading {system_name} · {i:,}')
            count['records'] += 1
            canonical = ''
            if releases is not None:
                # Use the publisher's title as a search alias only for an
                # independently listed game with a matching file identifier.
                code = row.get('md5')
                canonical = releases.get(code.hex(), '') if isinstance(code, bytes) else ''
                if not canonical:
                    count['outside published game list'] += 1
                    continue
                count['confirmed game releases'] += 1
            name = _title(row.get('name'))
            if not name or _is_firmware(name):
                count['non-title records'] += 1
                continue
            if (system_name in ('MAME', 'FBNeo - Arcade Games', 'HBMAME')
                    or system_name.startswith('MAME ')):
                official = self.arcade_title(name, row.get('rom_name'))
                if official != name:
                    count['known arcade editions'] += 1
                name = official
            title = title_family(name, system_name)
            if title in seen:
                count['other editions'] += 1
                game = seen[title]
            else:
                game = seen[title] = self.merge(system, title, 'Libretro', row.get('releaseyear'),
                                                row.get('developer'))
                count['title links' if game else 'ambiguous'] += 1
            if game and canonical and title != canonical:
                self.alias(system, game, canonical)
            # Bind exact publisher reissue labels as names only. Never infer a
            # match for an arbitrary bracketed suffix or a modified cartridge.
            if (game and system == 'platform.nintendo.nes' and name.endswith(' (Capcom Town)')
                    and not alternate_edition(name)):
                base = release_name(name.removesuffix(' (Capcom Town)'))
                if match_name(base) == match_name(title):
                    self.alias(system, game, name)
                    self.alias(system, game, base + ' (Capcom Town)')
        self.db.commit()

    def primary_fronts(self):
        """Pinned names and object IDs only, re-matched against the current catalog."""
        from .thumbnail_pins import FRONT_INDEX

        number, length, digest = FRONT_INDEX
        self.report('Checking primary cover references')
        with gzip.open(Path(__file__).with_name('fronts.json.gz'), 'rb') as stream:
            data = stream.read(length + 1)
        if len(data) != length or sha256(data).hexdigest() != digest or data.count(b'\n') != number:
            raise ValueError('The primary cover list changed.')
        self.sources['Libretro covers'] = digest
        collections = set()
        for raw in data.splitlines():
            collection, folder, name, blob, size, contested = json.loads(raw)
            system = REPOSITORIES[collection]
            count = self.counts[system, 'Libretro covers']
            if (collection not in THUMBNAILS or folder not in FOLDERS or not valid_filename(name)
                    or type(contested) is not bool):
                raise ValueError('Unexpected primary cover name.')
            collections.add(collection)
            label = _title(name.rsplit('.', 1)[0])
            title = primary_label(label, collection)
            game = self.mappings(system).get(match_name(title)) if title else None
            if not game or _is_firmware(title):
                count['unconfirmed fronts skipped'] += 1
                continue
            if cover_variant(label):
                # Retain the rejection even if the public name resolves to a
                # game with no edition in its title. No alternate fallback.
                count['edition images skipped'] += 1
                contested = True
            region = region_of(name)
            pic = Picture(FRONT, region, name, folder, collection, blob, size)
            pic.asset()
            self._cover(game, pic, 20 + _preference(region) * 2 + FOLDERS.index(folder), contested=contested)
            count['front links'] += 1
        self.stats['artwork collections'] = len(collections)

    def _exclude_uncertain(self):
        """Don't offer generic media, shared multi-game boxes or a second spelling."""
        # Contested titles remain in the spelling and edition comparisons. Removing
        # them early could promote an alternate spelling to the only candidate.
        # One reference attached to unrelated games on a system is frequently a
        # placeholder or a compilation cover. It can't identify a single title.
        # Decide all vetoes against the original candidate set. Filtering
        # in sequence can accidentally promote a second spelling or edition.
        self.stats['shared covers excluded'] = self.db.execute("""
            INSERT INTO withheld SELECT game,'shared' FROM covers WHERE game IN (
              SELECT game FROM (
                SELECT game, count(*) OVER (PARTITION BY system,blob,crc) AS copies
                FROM (
                  SELECT DISTINCT g.system,p.game,p.blob,p.crc
                  FROM front_claims p JOIN games g ON g.id=p.game
                  JOIN covers c ON c.game=p.game AND c.rank=p.rank
                )
              ) WHERE copies>1
            )""").rowcount
        self.db.execute('DROP TABLE front_claims')

        # A different publisher label or year in parentheses can represent
        # another release of the same game. If the name is shared, retain
        # only an unqualified title with its own independently linked image.
        # All titles remain searchable, including genuine homonyms.
        groups = defaultdict(list)
        for gid, system, title, key in self.db.execute(
                'SELECT g.id,g.system,g.title,g.sort FROM games g JOIN covers c ON c.game=g.id'):
            base = cover_family(title)
            groups[system, base].append((gid, key == base))
        suppress = [(game,) for (_, base), rows in groups.items() if len(rows) > 1 or not base
                    for game, plain in rows if not plain]
        self.stats['edition covers excluded'] = self.db.executemany(
            "INSERT OR IGNORE INTO withheld VALUES(?,'edition')", suppress).rowcount
        # Two indexes can spell the very same game's name differently. Do
        # not offer a second picture just because punctuation differs. Never
        # infer that same-named games on different systems are interchangeable.
        self.stats['ambiguous covers excluded'] = self.db.execute("""
            INSERT OR IGNORE INTO withheld SELECT game,'ambiguous' FROM covers WHERE game IN (
              SELECT id FROM (
                SELECT g.id, g.source, g.sort,
                  count(*) OVER (PARTITION BY g.system,g.sort) AS copies,
                  sum(g.source='LaunchBox') OVER (PARTITION BY g.system,g.sort) AS official
                FROM games g JOIN covers c ON c.game=g.id
              ) WHERE sort='' OR (copies>1 AND (source!='LaunchBox' OR official!=1))
            )""").rowcount
        self.stats['alternate front exclusions'] = self.db.executemany(
            "INSERT OR IGNORE INTO withheld SELECT game,'alternate' FROM covers WHERE game=?",
            ((game,) for game in sorted(self.nonstandard))).rowcount
        self.stats['competing fronts withheld'] = self.db.execute(
            "INSERT OR IGNORE INTO withheld SELECT game,'competing' FROM covers WHERE contested<>0").rowcount
        self.db.execute('DELETE FROM covers WHERE game IN (SELECT game FROM withheld)')

    def finish(self):
        self.mappings.cache_clear()
        self.report('Checking titles and covers')
        self._exclude_uncertain()
        self.db.execute('UPDATE games SET has_cover=1 WHERE id IN (SELECT game FROM covers)')
        self.db.executescript(INDEXES)
        self.db.execute('''UPDATE systems SET games=(SELECT COUNT(*) FROM games WHERE system=systems.key),
                          covers=(SELECT COUNT(*) FROM games WHERE system=systems.key AND has_cover=1)''')
        self.db.execute('''UPDATE systems SET games=games+(SELECT count(*) FROM sections WHERE system=systems.key),
                          covers=covers+(SELECT count(*) FROM sections JOIN covers USING(game)
                                           WHERE system=systems.key)''')
        self.db.executemany('INSERT INTO coverage VALUES (?,?,?,?)',
                           ((system, source, kind, n) for (system, source), c in self.counts.items()
                            for kind, n in c.items()))
        self.report('Indexing titles for offline search')
        # A contentless search index stores no duplicate artwork or game data.
        self.db.execute("CREATE VIRTUAL TABLE lookup USING fts5(text, content='', tokenize='trigram')")
        links = self.db.execute('''SELECT g.id, g.sort, group_concat(a.alias, char(31)) FROM games g
                                   LEFT JOIN aliases a ON a.game=g.id GROUP BY g.id''')
        for i, (game, base, other) in enumerate(links):
            if i % 25000 == 0:
                self.report(f'Indexing titles · {i:,}')
            text = base + (' ' + ' '.join(map(search_name, other.split(chr(31)))) if other else '')
            self.db.execute('INSERT INTO lookup(rowid,text) VALUES (?,?)', (game, text))
        self.db.execute("INSERT INTO lookup(lookup) VALUES('optimize')")
        self.stats['listings'] = self.db.execute('SELECT count(*) FROM games').fetchone()[0]
        self.stats['covers'] = self.db.execute('SELECT count(*) FROM covers').fetchone()[0]
        self.stats['systems'] = len(self.systems)
        details = dict(stats=dict(self.stats), sources=self.sources, built=date.today().isoformat())
        self.db.executemany('INSERT INTO info VALUES (?,?)', [(k, json.dumps(v)) for k, v in details.items()])
        self.db.commit()
        self.report('Verifying the game directory')
        if (self.db.execute('PRAGMA quick_check').fetchall() != [('ok',)]
                or self.db.execute('PRAGMA foreign_key_check').fetchone() is not None):
            raise ValueError('Could not verify the game directory.')
        return details


def compile_index(destination, sources, report=lambda _: None):
    """Build to an unused path. A failed operation has no effect on the active catalog."""
    target, folder = Path(destination), Path(sources)
    with target.open('xb'):
        pass
    db = sqlite3.connect(target)
    try:
        writer = Builder(db, report)
        writer.metadata(folder / 'Metadata.zip')
        for collection, (size, _) in DATABASES.items():
            path = folder / 'rdb' / (collection + '.rdb')
            if path.is_symlink() or path.stat().st_size != size:
                raise ValueError(f'Missing or changed {collection} input.')
            writer.database(collection, path.read_bytes())
        writer.sources['Libretro'] = len(DATABASES)
        writer.supplemental_titles(folder / 'mame')
        writer.primary_fronts()
        return writer.finish()
    finally:
        db.close()
