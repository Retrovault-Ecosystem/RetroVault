"""Cancellable missing-only and refresh passes over detached Library identities."""
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
import shutil
from time import time

from services import file_guard
from .catalog import Catalog, CoverMismatch, Index, MissingMedia, Stopped, bucket, title_key
from .collection import DOWNLOADS, MAX_BYTES, LOCAL, Album, InvalidImage, artwork_root

RUN_LIMIT = 1024 ** 3
FREE_RESERVE = 512 * 1024 ** 2


class _DeferredCover(Exception):
    """Already rejected this exact remote object. Local lookups still run."""


@dataclass
class Totals:
    examined: int = 0
    saved: int = 0
    unchanged: int = 0
    unavailable: int = 0
    skipped: int = 0
    errors: int = 0
    received: int = 0

    def text(self):
        return (f'{self.examined} games checked   ·   {self.saved} pictures saved   ·   '
                f'{self.unchanged} up to date   ·   {self.unavailable} unmatched   ·   {self.errors} errors')


def _verify_local(item):
    # A conditional response is sufficient only if the approved bytes still exist.
    try:
        data = file_guard.read(item.path, limit=MAX_BYTES)
    except (OSError, ValueError):
        return False
    return sha256(data).hexdigest() == Path(item.path).stem


def free_space(directory):
    root = artwork_root(directory)
    while not root.exists() and root.parent != root:
        root = root.parent
    if shutil.disk_usage(root).free < FREE_RESERVE + MAX_BYTES:
        raise Stopped('Low storage. RetroVault keeps at least 512 MB free.')


class ArtworkPass:
    """Work on sealed inputs. A change is visible only after its verified album write."""

    def __init__(self, directory, options, mode, fetch, *, cancelled=lambda: False,
                 saved=lambda *_: None, progress=lambda *_: None, now=None, primary=False,
                 individual=False, omitted=lambda *_: None):
        if mode not in ('auto', 'missing', 'refresh'):
            raise ValueError('Choose a supported refresh action.')
        self.album = Album(directory)
        self.individual = individual and mode != 'auto'
        self.primary = primary or self.individual or mode == 'auto'
        self.index = None
        self.options = options
        if self.primary:
            roles = tuple(r for r in DOWNLOADS if r in options.roles) if self.individual else ('front',)
            self.options = replace(options, roles=roles, regions=False)
        self.mode = mode
        self.fetch = fetch
        self.catalog = Catalog(Index(self._get, fresh=mode == 'refresh' or (mode == 'auto' and bool(options.days))))
        self.cancelled, self.saved, self.progress = cancelled, saved, progress
        self.omitted = omitted
        self.now = int(time() if now is None else now)
        self.count = Totals()
        self.failures = []
        self.notes = {}
        self._game = None

    def guard(self):
        if self.cancelled():
            raise Stopped('Cancelled. Finished pictures are safe.')

    def _get(self, url, limit, etag):
        self.guard()
        self._check_game()
        if self.count.received + limit > RUN_LIMIT:
            raise Stopped('1 GB transfer limit reached. Choose Find missing again to continue.')
        free_space(self.album.index)
        free_space(self.catalog.index.path)
        raw, validator = self.fetch(url, limit, etag)
        self.guard()
        self._check_game()
        if raw is not None:
            if not 0 < len(raw) <= limit:
                raise ValueError('The response size did not match the request.')
            self.count.received += len(raw)
        return raw, validator

    def _check_game(self):
        if self._game:
            from services.game_catalog.library import LocalGame
            path, signature = self._game
            if LocalGame.signature_for(path) != signature:
                raise file_guard.Changed('Game file changed. Refresh the Library.')

    def _front(self, reference, fetch, acquire):
        # Only gate an actual network request. A repaired local image must
        # appear immediately, even when a previous transfer was rejected.
        requested = False

        def guarded_fetch(url, limit, tag):
            nonlocal requested
            if self.mode == 'auto' and self.catalog.index.rejected(reference, self.now):
                raise _DeferredCover
            requested = True
            return fetch(url, limit, tag)

        try:
            return acquire(guarded_fetch)
        except (CoverMismatch, MissingMedia, InvalidImage) as exc:
            if not requested:
                raise  # A local read failure says nothing about the provider.
            self.catalog.index.rejected(reference, self.now, remember=True)
            if isinstance(exc, CoverMismatch):
                raise
            raise CoverMismatch(str(exc)) from exc

    def _requested(self, target, record, available, *, keep_front=False):
        for role in self.options.roles:
            if not self.options.sources(role):
                continue
            if self.individual and role != 'front':
                # A deliberate request for a different face, such as the
                # back, may fill an empty slot. Never refresh it into a variant.
                if not any(p.role == role for p in (*record.pictures, *target.personal)):
                    yield role, False
                continue
            if keep_front and role == 'front':
                continue
            local = any(p.role == role and Path(p.path).is_file() for p in target.personal)
            local |= any(p.role == role and p.source in LOCAL for p in available)
            if self.mode == 'refresh':
                yield role, True
            elif not local:
                check = role + '@all' if self.options.regions else role
                age = self.now - record.checked.get(check, 0)
                cached = [p for p in available if p.role == role and p.source not in LOCAL]
                expected = [p for p in record.pictures if p.role == role and p.source not in LOCAL]
                periodic = self.primary and self.mode == 'auto' and self.options.days
                missing = self.mode == 'missing' or self.options.missing or periodic
                delay = (self.options.days if periodic else 1) * 86400
                if cached:
                    if (self.mode == 'auto' and self.options.days
                            and (age < 0 or age >= self.options.days * 86400)):
                        yield role, True
                    elif (missing and self.options.regions
                          and (check not in record.checked or len(cached) != len(expected))):
                        yield role, False
                elif missing and (self.mode == 'missing' or age < 0 or age >= delay
                                  or check not in record.checked or expected):
                    yield role, False

    def _role(self, target, role, available, refresh, prior=(), *, listing=None):
        expected_scan = None
        if listing:
            # The box faces must belong to the very same published game.
            expected_scan = listing.ident if listing.source == 'LaunchBox' else -1
        for source in self.options.sources(role):
            assets = self.catalog.lookup(target, role, source, self.options.regions,
                                         exact=self.primary, expected_scan=expected_scan)
            if assets:
                break
        if not assets:
            self.count.unavailable += 1
            return []
        pictures = []
        if self.primary:
            from services.game_catalog.library import compatible_market, primary_scope
            from services.game_catalog.media import ImageCache
            from services.game_catalog.store import snapshot
            if (len(assets) != 1 or assets[0].role != role
                    or not compatible_market(target.region, assets[0].region)):
                self.count.unavailable += 1
                return pictures
            if role != 'front':
                if not self.individual or any(p.role == role for p in prior):
                    return pictures
                if listing and not compatible_market(listing.picture.region, assets[0].region):
                    self.count.unavailable += 1
                    return pictures
                if snapshot() != (self.index.note if self.index else None):
                    raise Stopped('The game catalog changed. Refresh the Library.')
                self.known.require_current()
                if self.album.read(target.key).pictures != prior:
                    raise file_guard.Changed('The game artwork changed before download.')
                asset, = assets
                raw, tag = self._get(asset.url, asset.size or MAX_BYTES, '')
                return [self.album.download(asset, asset.image_bytes(raw), tag)]
            if prior and prior[0].reference != assets[0].reference:
                self.count.unavailable += 1
                return pictures

            def fetch_front(url, limit, etag):
                if snapshot() is not None:
                    raise Stopped('The game catalog changed. Refresh the Library.')
                self.known.require_current()
                current = self.album.read(target.key)
                if current.choice or current.pictures != prior:
                    raise file_guard.Changed('The game artwork changed before download.')
                return self._get(url, limit, etag)

            cache = ImageCache(self.album.images.parent.parent)
            scope = primary_scope(target.platform, target.title)
            return [self._front(assets[0].reference, fetch_front,
                                lambda get: cache.library_front(scope, assets[0], get))]
        for asset in assets:
            old = next((p for p in available if p.reference == asset.reference
                        and p.role == role and p.source == asset.source), None)
            intact = old and _verify_local(old)
            # Keep provider order even if only one of several alternatives is missing.
            if intact and (asset.blob or not refresh):
                self.count.unchanged += 1
                pictures.append(old)
                continue
            validator = old.etag if intact else ''
            data, tag = self._get(asset.url, asset.size or MAX_BYTES, validator)
            if data is None:
                if not validator or not _verify_local(old):
                    raise ValueError('The local copy changed during refresh.')
                self.count.unchanged += 1
                pictures.append(old)
                continue
            new = self.album.download(asset, asset.image_bytes(data), tag)
            if intact and old.path == new.path:
                self.count.unchanged += 1
            pictures.append(new)
        return pictures

    def _indexed(self, target, record):
        from services.game_catalog.library import attach_cover, cover_scope, identity, primary_for
        from services.game_catalog.media import ImageCache
        from services.game_catalog.store import snapshot

        item = primary_for(self.index, target, self.options.sources('front'))
        if not item:
            self.count.unavailable += 1
            return
        cache = ImageCache(self.album.images.parent.parent)
        if record.pictures and record.pictures[0].reference != item.picture.asset().reference:
            self.count.skipped += 1
            return
        # A differently named local file may already have this game's cover.
        # Do not replace it or request an alternative for the same title.
        if identity(item) in self.known.keys or self.known.another_spelling(self.index, item, cache=cache):
            self.count.skipped += 1
            return

        def unchanged():
            if snapshot() != self.index.note:
                raise Stopped('The game catalog changed. Refresh the Library.')
            self.known.require_current()
            if self.album.read(target.key) != record:
                raise file_guard.Changed('The game artwork changed during download.')

        def fetch(url, limit, etag):
            unchanged()
            return self._get(url, limit, etag)

        path = self._front(item.picture.key, fetch,
                           lambda get: cache.one_cover(identity(item), item.picture, get, scope=cover_scope(item)))
        self.guard()
        self._check_game()
        unchanged()
        after = attach_cover(cache, item, target.key, record, path)
        pictures = self.album.available(after)
        if pictures:
            self.count.saved += 1
            self.saved(target.key, pictures, after.choice)

    def _one(self, target):
        self._game = None
        if not target.key or not target.stem or not (self.index or any(target.system)):
            self.count.skipped += 1
            return
        record = self.album.read(target.key)
        available = self.album.available(record)
        keep_front = False
        listing = None
        if self.primary:
            from services.game_catalog.platforms import alternate_edition, extra_media, match_name, release_name
            if not self.index and (self.known.keys or self.known.damaged):
                raise ValueError('Review the saved game catalog before downloading artwork.')
            keep_front = bool(record.choice or target.pinned or target.personal or target.displayed or available
                              or (record.pictures and (len(record.pictures) != 1
                                  or record.pictures[0].role != 'front' or not record.pictures[0].reference)))
            if target.related_art or (keep_front and not self.individual):
                self.count.skipped += 1
                return
            if any(alternate_edition(t) or extra_media(t) for t in (target.title, target.stem)):
                self.count.unavailable += 1
                return
            if self.individual and self.index:
                from services.game_catalog.library import compatible_market
                ident = self.index.identify(target.platform, target.title, target.stem)
                listing = self.index.listing(ident) if ident else None
                if (not self.index.single_fronts or not listing or not listing.primary_allowed
                        or not compatible_market(target.region, listing.picture.region)):
                    self.count.unavailable += 1
                    return
            if not self.index and (not match_name(release_name(target.stem)) or
                    match_name(release_name(target.stem)) != match_name(release_name(target.title))):
                self.count.unavailable += 1
                return
        requested = list(self._requested(target, record, available, keep_front=keep_front))
        if not requested:
            self.count.skipped += 1
            return
        if self.primary:
            # Check only candidates for a transfer, on the worker thread. A
            # stale Library card cannot authorize a request after a move.
            from services.game_catalog.library import LocalGame
            signature = LocalGame.signature_for(target.rom)
            if not signature:
                self.count.skipped += 1
                return
            self._game = target.rom, signature
        for role, refresh in requested:
            self.guard()
            if self.index and role == 'front':
                self._indexed(target, record)
                if len(requested) == 1:
                    return
                record = self.album.read(target.key)
                available = self.album.available(record)
                continue
            pictures = self._role(target, role, available, refresh, record.pictures, listing=listing)
            self.guard()
            self._check_game()
            checked = {role: self.now}
            if self.options.regions:
                checked[role + '@all'] = self.now
            record = self.album.update(target.key, expected=record, pictures=reversed(pictures),
                                       checked=checked)
            self.count.saved += len({p.path for p in pictures} - {v.path for v in available})
            prior, available = available, self.album.available(record)
            if prior != available:
                self.saved(target.key, available, record.choice)

    def run(self, targets, *, other_games=(), first=()):
        if self.mode == 'auto' and not (self.options.missing or self.options.days):
            return self.count
        self.options.check()
        try:
            if self.primary:
                from services.game_catalog.library import SavedCovers
                from services.game_catalog.store import open_catalog, snapshot

                self.known = SavedCovers(self.album.images.parent.parent)
                note = snapshot()
                if note is not None:
                    with open_catalog(note=note) as directory:
                        self.index = directory
                        return self._run(targets, other_games, first)
            return self._run(targets, other_games, first)
        finally:
            self.index = None
            self.known = None
            self._game = None
            self.catalog.clear()

    def _run(self, targets, other_games, first):
        seen = set()
        # Prefer this import within the transfer budget, but still compare
        # the entire Library for duplicates before the first request.
        ordered = sorted(targets, key=lambda t: (t.rom not in first, t.platform, bucket(title_key(t.title))))
        if self.individual and len(ordered) != 1:
            raise ValueError('Choose one game to request other picture types.')
        uncertain = set()
        if self.primary:
            from services.game_catalog.library import conflicting_targets
            uncertain = conflicting_targets(self.index, ordered, other_games, self.album, self.guard)
        consecutive = 0
        for target in ordered:
            self.guard()
            if target.key in seen:
                continue
            seen.add(target.key)
            self.count.examined += 1
            self.progress(target.name, self.count)
            if target.key in uncertain:
                self.count.skipped += 1
                self.omitted(target, 'skipped')
                self.notes[target.key] = 'More than one game could use this picture. No cover was changed.'
                continue
            try:
                self._one(target)
                consecutive = 0
            except _DeferredCover:
                self.count.unavailable += 1
                self.omitted(target, 'unmatched')
                self.notes[target.key] = 'The cover was missing or failed verification. RetroVault will check again later.'
            except (OSError, ValueError) as exc:
                self.count.errors += 1
                self.omitted(target, 'errors')
                if len(self.failures) < 8:
                    self.failures.append(f'{target.name} — {exc}')
                # A missing or unusable front is specific to this picture. Never try a
                # variant, and never let it block the next game or system.
                if isinstance(exc, CoverMismatch):
                    self.notes[target.key] = 'The provider’s cover was missing or failed verification. It was skipped.'
                    consecutive = 0
                    continue
                consecutive += 1
                if consecutive == 3:
                    raise Stopped('Three consecutive artwork errors. Check the source and folder.') from exc
        return self.count
