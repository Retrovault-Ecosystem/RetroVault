"""Match a website-confirmed pack to one selected system and type, entirely offline."""
from collections import Counter, defaultdict
from pathlib import Path
import shutil

from services import emumovies as em, file_guard, media_archive
from services.artwork.catalog import Stopped, region_of
from services.artwork.collection import Album, Image, key_for
from services.artwork.download import FREE_RESERVE
from services.emulators.models import NEO_GEO
from services.game_catalog.library import LocalGame, compatible_market
from services.game_catalog.platforms import cover_variant, match_name, release_name
from services.library.import_files import arcade_release
from services.media_paks import find_movie, movie_override


def _key(name):
    if not name or cover_variant(name):
        return ''
    return match_name(release_name(name))


def _by_name(games, system):
    by_name = defaultdict(dict)
    for game in games:
        t = game.target
        if t.platform != system or not t.key or t.related_art or not _key(t.stem):
            continue
        key = _key(t.title)
        if not key or key != _key(t.stem):
            continue
        by_name[key][t.key] = game
    return by_name


def _set_codes(by_name, system):
    """An arcade pack may use the exact original ZIP code (mslug.png)."""
    codes = defaultdict(dict)
    if system in ('platform.arcade', NEO_GEO):
        for bucket in by_name.values():
            for key, game in bucket.items():
                release = arcade_release(game)
                if release and not release.kind and release.box_title == game.target.title:
                    codes[Path(game.rom).stem.casefold()][key] = game
    return codes


def exact_rows(members, games, system, kind):
    """Never match a file just because it is the only item in an archive."""
    by_name = _by_name(games, system)
    codes = _set_codes(by_name, system)
    candidates = {}
    for row in members:
        if not row.supports(kind):
            continue
        stem = Path(row.name).stem
        matches = by_name.get(_key(stem), {})
        # Never normalize a short code, borrow a parent, or let a code win
        # over a conflicting full game name. A tied pair is skipped below.
        code = codes.get(stem.casefold())
        if code:
            matches = {**matches, **code}
        if len(matches) != 1:
            continue
        game, = matches.values()
        t = game.target
        if code and len(by_name[_key(t.title)]) != 1:
            continue
        region = region_of(stem)
        if not compatible_market(t.region, region):
            continue
        rank = (0 if code or stem.casefold() == t.stem.casefold() else
                1 if region == t.region else 2 if region == 'World' else 3)
        old = candidates.get(t.key)
        if not old or rank < old[0]:
            candidates[t.key] = (rank, row, game)
        elif rank == old[0]:
            candidates[t.key] = (rank, None, None)
    return {row.index: game for _, row, game in candidates.values() if row is not None}


def _protected(game, role, config, record):
    if role == 'video':
        return 'existing' if movie_override(config, game) or find_movie(config, game) else None
    t = game.target
    if any(i.role == role for i in (*record.pictures, *t.personal)):
        return 'existing'
    if role == 'front' and (t.pinned or t.displayed or record.choice):
        return 'skipped'
    return None


def pending(selection, games, directory, preferences, worker, receipt):
    """Skip entire packs locally before opening a browser or consuming a site allowance."""
    if selection.provider != 'emumovies':
        raise ValueError('Choose an EmuMovies pack.')
    counts = Counter(g.target.platform for g in games)
    selection.check(counts)
    album, config = Album(directory), preferences.config()
    todo = []
    for system, roles in selection.selected().items():
        needed = set()
        existing = Counter()
        for bucket in _by_name(games, system).values():
            if worker.isInterruptionRequested():
                raise Stopped('Stopped before opening the collection.')
            if len(bucket) != 1:
                continue
            game, = bucket.values()
            t = game.target
            if key_for(game) != t.key or not LocalGame.signature_for(t.rom):
                continue
            record = album.read(t.key) if any(k != 'video' for k in roles) else None
            for role in roles:
                status = _protected(game, role, config, record)
                if not status:
                    needed.add(role)
                elif status == 'existing':
                    existing[role] += 1
        for role in roles:
            if role in needed:
                todo.append((system, role))
                continue  # install() checks again and reports all games for this pack.
            if existing[role]:
                receipt.add(system, role, 'existing', existing[role])
            if counts[system] > existing[role]:
                receipt.add(system, role, 'skipped', counts[system] - existing[role])
    return todo


def _parts(members):
    rows, size = [], 0
    for row in members:
        if rows and (len(rows) >= em.MAX_SELECTION or size + row.size > media_archive.MAX_BATCH):
            yield rows
            rows, size = [], 0
        rows.append(row)
        size += row.size
    if rows:
        yield rows


def install(folder, system, role, games, directory, preferences, worker, receipt):
    """Recheck Library identity and the destination before every individual publication."""
    if role not in em.MEMBER_PACKS.get(system, {}):
        raise ValueError('Choose a listed EmuMovies pack.')
    kind = 'video' if role == 'video' else 'art'
    cancelled = worker.isInterruptionRequested

    def guard():
        if cancelled():
            raise Stopped('Stopped. Completed media is safe.')

    guard()
    name = file_guard.read(folder / 'name', limit=255).decode('utf-8')
    pack = em.inspect_file(folder / 'media', name, cancelled)
    matches = exact_rows(pack.members, games, system, kind)
    album = Album(directory)
    config = preferences.config()
    selected, targets = [], {}
    for row in pack.members:
        game = matches.get(row.index)
        if game is None:
            continue
        guard()
        t = game.target
        record = album.read(t.key) if kind == 'art' else None
        signature = LocalGame.signature_for(t.rom)
        if not signature or key_for(game) != t.key:
            receipt.add(system, role, 'skipped')
        elif status := _protected(game, role, config, record):
            receipt.add(system, role, status)
        else:
            selected.append(row)
            targets[row.index] = (game, signature, record)
    missing = sum(g.target.platform == system for g in games) - len(matches)
    if missing:
        receipt.add(system, role, 'unmatched', missing)
    done = 0
    for batch in _parts(selected):
        guard()
        rows = em.selected_members(pack, [r.index for r in batch], kind)
        if shutil.disk_usage(folder).free < sum(r.size for r in rows) * 2 + FREE_RESERVE:
            raise Stopped('Not enough space to safely open the pack.')
        with em.prepare(pack, [r.index for r in rows], kind, cancelled) as stream:
            for row in rows:
                guard()
                data = stream.read(row.size)
                if len(data) != row.size:
                    raise ValueError('Incomplete member file.')
                em.validate(kind, data)
            stream.seek(0)
            for row in rows:
                guard()
                game, signature, record = targets[row.index]
                t = game.target
                if LocalGame.signature_for(t.rom) != signature:
                    raise Stopped('A game file changed. Refresh the Library.')
                data = stream.read(row.size)
                if len(data) != row.size:
                    raise ValueError('Incomplete member file.')
                if kind == 'video':
                    if not movie_override(preferences.config(), game):
                        path = em.keep_clip(data)
                        guard()
                        preferences.add_missing_movie(game, path)
                    else:
                        raise Stopped('The selected game already has a video. The link was preserved.')
                else:
                    image = Image(role, album._store(data), 'My artwork')
                    guard()
                    updated = album.update(t.key, pictures=(image,), expected=record)
                    worker.saved.emit(t.key, album.available(updated), updated.choice)
                done += 1
                receipt.add(system, role, 'added')
                worker.progress.emit(t.name, done, len(selected))
    return receipt.summary()
