"""Paged read models. The catalog has no dependency on the launch controller."""
from dataclasses import dataclass
from itertools import chain, islice
from pathlib import Path

from services.artwork.catalog import Stopped, region_of
from services.artwork.collection import MAX_BYTES
from services.artwork.download import free_space, RUN_LIMIT
from .library import compatible_market, connections, SavedCovers, attach_cover, cover_id, cover_scope, identity
from .media import ImageCache
from .platforms import cover_family, extra_media
from .store import open_catalog, snapshot, PAGE_SIZE

# A starting shelf for a cold catalog. These are names only. Each has to resolve
# to one directory entry on its own system before it can appear in the shelf.
_FEATURED = {
    'nintendo.nes': ('Mega Man', 'Metroid', 'Castlevania', 'Super Mario Bros. 3', 'The Legend of Zelda',
                     'Kirby’s Adventure', 'Contra', 'DuckTales', 'Double Dragon', 'Excitebike', 'Gradius', 'Tetris'),
    'nintendo.snes': ('Super Mario Kart', 'Super Metroid', 'EarthBound', 'Super Mario World', 'F-Zero',
                      'Donkey Kong Country', 'Chrono Trigger', 'Star Fox'),
    'sega.genesis': ('Sonic the Hedgehog', 'Golden Axe', 'Streets of Rage', 'Ecco the Dolphin',
                     'Ms. Pac-Man', 'Gunstar Heroes', 'Altered Beast'),
    'sega.master.system': ('Golden Axe Warrior', 'Road Rash', 'Alex Kidd in Miracle World', 'Phantasy Star'),
    'nintendo.game.boy': ('Tetris', 'Super Mario Land', 'Kirby’s Dream Land'),
    'atari.2600': ('Pitfall!', 'River Raid', 'Adventure'),
    'sony.playstation': ('Crash Bandicoot', 'Final Fantasy VII', 'Tekken 3'),
    'nintendo.n64': ('Super Mario 64', 'Star Fox 64', 'Wave Race 64'),
}


@dataclass(frozen=True)
class Card:
    item: object
    owners: tuple
    path: str
    status: str

    @property
    def downloadable(self):
        return self.status == 'Cover available' and not self.path and self.item.primary_allowed


@dataclass
class Page:
    note: bytes
    summary: dict
    systems: list
    count: int
    cards: tuple
    linked: dict
    offset: int
    saved_ids: tuple | None = None
    private: dict | None = None
    reserved: frozenset = frozenset()


def _card(directory, item, owners, cache, saved, *, verify=True, reserved=()):
    active = tuple(game for game in owners if game.present())
    if len(active) != len(owners):
        return Card(item, (), '', 'Game file changed · Refresh Games')
    for game in active:
        if game.artwork and Path(game.artwork).is_file():
            return Card(item, active, game.artwork, 'Your artwork')
    if item.ident < 0:
        return Card(item, active, '', 'Local game · No confirmed match')
    if len(active) > 1:
        return Card(item, active, '', 'Choose an edition in Games')
    market = ''
    if active:
        owner, = active
        try:
            before = cache.album.read(owner.key)
        except (ValueError, OSError):
            return Card(item, active, '', 'Check artwork in Games')
        if before.choice or before.pictures or owner.artwork or owner.pinned:
            return Card(item, active, '', 'Review artwork in Games')
        market = region_of(owner.stem)
    if remembered := saved.selected(item):
        if not compatible_market(market, remembered.region):
            return Card(item, active, '', 'No cover for this edition')
        if verify:
            try:
                cache._verified(Path(remembered.path).name)
            except (ValueError, OSError):
                return Card(item, active, '', 'Check the saved cover')
        return Card(item, active, remembered.path, 'Saved artwork')
    if saved.damaged or identity(item) in saved.keys:
        return Card(item, active, '', 'Check saved artwork in Games')
    if item.picture and not compatible_market(market, item.picture.region):
        return Card(item, active, '', 'No cover for this edition')
    try:
        pinned = cache.for_title(identity(item), scope=cover_scope(item), verify=verify, picture=item.picture)
        if not pinned and item.picture and (cached := cache.find(item.picture, verify=verify)):
            return Card(item, active, cached, 'Saved cover')
    except (OSError, ValueError, RecursionError):
        return Card(item, active, '', 'Check the saved cover')
    if pinned:
        if not verify and (Path(pinned[1]).is_symlink() or not Path(pinned[1]).is_file()):
            return Card(item, active, '', 'Check the saved cover')
        if active and (not item.picture or pinned[0] != item.picture.key):
            return Card(item, active, '', 'Check artwork in Games')
        return Card(item, active, pinned[1], 'Saved cover')
    if extra_media(item.title):
        return Card(item, active, '', 'Supplementary material · skipped')
    if not item.picture:
        return Card(item, active, '', directory.no_cover_reason(item.ident))
    if not item.primary_allowed:
        return Card(item, active, '', 'No original game cover · skipped')
    if not directory.single_fronts:
        return Card(item, active, '', 'Update the list to check this cover')
    if any(owner.related_art for owner in active):
        return Card(item, active, '', 'Another copy already has artwork')
    if (item.system, cover_family(item.title)) in reserved:
        return Card(item, active, '', 'Check the similar game in your Library')
    if saved.another_spelling(directory, item, cache=cache):
        return Card(item, active, '', 'Similar title already has artwork')
    return Card(item, active, '', 'Cover available')


def _featured(directory):
    rows = list(_FEATURED.items())
    for i in range(max(len(names) for _, names in rows)):
        for key, names in rows:
            if i < len(names):
                ident = directory.identify('platform.' + key, names[i])
                if ident:
                    yield directory.listing(ident)


def _highlights(directory, linked, private):
    """Start with real Library games. Fill the rest with one entry per system/title."""
    own = sorted(linked, key=lambda key: (not any(owner.artwork for owner in linked[key]), key))
    seen = set()
    games = (private[k] if k < 0 else directory.listing(k) for k in islice(own, 12))
    for item in chain(games, _featured(directory)):
        if item and item.ident not in seen:
            seen.add(item.ident)
            yield item
        if len(seen) >= PAGE_SIZE:
            return


def _on_disk(directory, linked, cache, saved, check):
    """Do this optional scan once on the reader thread. No image downloads or decodes."""
    found = {gid for gid, games in linked.items()
             if any(g.artwork and g.present() and Path(g.artwork).is_file() for g in games)}
    wanted = set(saved.keys)
    library_scopes = set()
    wanted.update(cache.stored_titles(check, library_scopes=library_scopes))
    if wanted or library_scopes:
        from .library import primary_scope
        rows = directory.db.execute('SELECT system,title,source,id,has_cover FROM games')
        for n, row in enumerate(rows):
            if n % 2048 == 0:
                check()
            key = cover_id(*row[:4])
            if key not in wanted and not (library_scopes and row['has_cover']
                    and primary_scope(row['system'], row['title']) in library_scopes):
                continue
            gid = row['id']
            # Use the same edition and artwork priority rules for a saved
            # cover as the main catalog. Decode only the resulting page.
            if gid not in found and _card(directory, directory.listing(gid), linked.get(gid, ()),
                                           cache, saved, verify=False).path:
                found.add(gid)
            wanted.discard(key)
            if not wanted and not library_scopes:
                break
    return tuple(sorted(found))


def page(artwork, local_games, search='', system='', view='all', offset=0, *,
         folder=None, check=lambda: None, previous=None):
    cache, saved = ImageCache(artwork), SavedCovers(artwork)
    with open_catalog(folder) as directory:
        check()
        if previous is not None and previous.note != directory.note:
            raise Stopped('The catalog changed. Refresh the game list.')
        if previous is not None:
            linked, systems, summary = previous.linked, previous.systems, previous.summary
            private, reserved = previous.private, previous.reserved
        else:
            systems, summary = directory.systems(), directory.summary()
            linked, private, reserved = connections(directory, local_games, systems, check)
        check()
        saved_ids = previous.saved_ids if previous else None
        if view == 'highlights' and not search and not system:
            items = tuple(_highlights(directory, linked, private))
            count = len(items)
        elif view == 'saved':
            if saved_ids is None:
                saved_ids = _on_disk(directory, linked, cache, saved, check)
            count, items = directory.browse(search, system, 'linked', saved_ids, offset, private=private)
        else:
            count, items = directory.browse(search, system, 'all' if view == 'highlights' else view,
                                            linked, offset, private=private)
        cards = []
        for item in items:
            check()
            card = _card(directory, item, linked.get(item.ident, ()), cache, saved, reserved=reserved)
            if view == 'saved' and not card.path:
                card = Card(item, card.owners, '', 'Check the saved cover')
            cards.append(card)
        if view == 'highlights' and not search and not system:
            cards.sort(key=lambda card: (not card.path, not card.owners))
            cards = cards[offset:offset+PAGE_SIZE]
        return Page(directory.note, summary, systems, count, tuple(cards), linked, offset,
                    saved_ids, private, reserved)


def acquire(artwork, note, cards, fetch, *, folder=None, local_games=None, check=lambda: None,
            progress=lambda *_: None, updated=lambda *_: None):
    """User-selected rows only. Check the frozen cover again just before requesting it."""
    if not 1 <= len(cards) <= PAGE_SIZE:
        raise ValueError('Choose a cover on this page.')
    cache, saved = ImageCache(artwork), SavedCovers(artwork)
    acquired = skipped = errors = received = 0
    seen = set()

    def still_current():
        check()
        if snapshot(folder) != note:
            raise Stopped('The catalog changed. Refresh this page.')

    def transfer(url, limit, etag):
        nonlocal received
        still_current()
        saved.require_current()
        if before is not None and (not card.owners[0].present() or cache.album.read(before.key) != before):
            raise Stopped('A game or its artwork changed before download.')
        if received + MAX_BYTES > RUN_LIMIT:
            raise Stopped('Transfer limit reached. Finished covers are safe.')
        free_space(cache.album.index)
        raw, tag = fetch(url, limit, etag)
        still_current()
        received += len(raw)
        return raw, tag

    with open_catalog(folder) as directory:
        if directory.note != note:
            raise ValueError('Catalog changed. Reopen the page.')
        # A card may predate a new import or an edition change. Rebuild the
        # vetoes from the current Library once per batch, off the UI thread.
        linked, reserved = None, ()
        if local_games is not None:
            linked, _, reserved = connections(directory, local_games, directory.systems(), check)
        for pos, card in enumerate(cards):
            still_current()
            item = card.item
            if not card.downloadable or item.ident in seen:
                skipped += 1
                continue
            seen.add(item.ident)
            fresh = directory.listing(item.ident)
            if fresh != item:
                raise ValueError('The requested game or image changed.')
            if any(not owner.signature or directory.identify(owner.platform, owner.title, owner.stem) != item.ident
                   for owner in card.owners):
                raise ValueError('A local game no longer matches this catalog title.')
            owners = card.owners if linked is None else linked.get(item.ident, ())
            current = _card(directory, fresh, owners, cache, saved, reserved=reserved)
            if current.owners != card.owners:
                raise Stopped('A local game changed. Refresh the Library.')
            if not current.downloadable:
                skipped += 1
                continue
            progress(item.title, pos, len(cards))
            before = cache.album.read(card.owners[0].key) if card.owners else None
            if (before and (before.choice or before.pictures)) or identity(item) in saved.keys:
                skipped += 1
                continue
            try:
                path = cache.one_cover(identity(item), item.picture, transfer, scope=cover_scope(item))
            except (ValueError, OSError):
                errors += 1
                if errors == 3:
                    raise Stopped('Three cover checks failed. Finished pictures are safe.')
                continue
            still_current()
            if before is not None:
                owner, = card.owners
                if not owner.present():
                    raise Stopped('Game no longer present. Kept the cover in the catalog.')
                record = attach_cover(cache, item, owner.key, before, path)
                updated(owner.key, cache.album.available(record), record.choice)
            acquired += 1
    return f'{acquired:,} saved  ·  {skipped:,} skipped  ·  {errors:,} unavailable'
