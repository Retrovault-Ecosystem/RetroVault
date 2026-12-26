"""User-selected media for multiple systems. No automatic discovery or refresh policy."""
from services import file_guard
from services.game_catalog.library import LocalGame, compatible_market
from services.game_catalog.platforms import alternate_edition, extra_media, match_name, release_name
from services.game_catalog.store import snapshot
from .catalog import Stopped
from .collection import BOXES, LIBRETRO, MAX_BYTES, Options
from .download import ArtworkPass, RUN_LIMIT
from .provider_index import ProviderIndex
from .provider_types import SCAN_TYPES, THUMBNAIL_TYPES


class SourcePictures(ArtworkPass):
    """The selection is explicit and temporary. Keep the automatic front job unchanged."""

    def __init__(self, directory, source, roles, fetch, *, report, **callbacks):
        allowed = {LIBRETRO: THUMBNAIL_TYPES, BOXES: SCAN_TYPES}.get(source)
        if not allowed or not roles or any(
                not kinds or not set(kinds) <= set(allowed.get(system, '').split())
                for system, kinds in roles.items()):
            raise ValueError('Choose picture types offered for the selected systems.')
        options = Options(missing=True, scans=source == BOXES, thumbnails=source == LIBRETRO)
        super().__init__(directory, options, 'missing', fetch, primary=True, omitted=self._omitted, **callbacks)
        self.source, self.roles, self.report = source, roles, report

    def _omitted(self, target, reason):
        # A conflicting game never entered _one. A failed request can have
        # earlier successful downloads. Do not count those a second time.
        remaining = self.roles[target.platform] if reason == 'skipped' else self._remaining
        for index, role in enumerate(remaining):
            self.report(target.platform, role, reason if not index else 'skipped')

    def _charge(self, size):
        self.count.received += size
        if self.count.received > RUN_LIMIT:
            raise Stopped('1 GB download limit reached. Finished pictures are safe.')

    def run(self, targets, **kwargs):
        targets = tuple(targets)
        if not targets or any(t.platform not in self.roles for t in targets):
            raise ValueError('Choose current Library games in the selected systems.')
        self.catalog = ProviderIndex(self.catalog.index, targets, self.roles, self.guard,
                                     lambda title: self.progress(title, self.count), self._charge)
        return super().run(targets, **kwargs)

    def _eligible(self, target):
        if (not target.key or not target.stem or target.related_art
                or any(alternate_edition(t) or extra_media(t) for t in (target.title, target.stem))):
            return False
        if not self.index:
            return (not self.known.keys and not self.known.damaged
                    and match_name(release_name(target.stem))
                    and match_name(release_name(target.stem)) == match_name(release_name(target.title)))
        ident = self.index.identify(target.platform, target.title, target.stem)
        listing = self.index.listing(ident) if ident else None
        if (not self.index.single_fronts or not listing or listing.system != target.platform
                or listing.edition in ('DLC', 'ROM Hack', 'Unreleased')
                or (listing.picture and not listing.primary_allowed)
                or (self.source == BOXES and listing.source != 'LaunchBox')):
            return False
        return listing

    def _one(self, target):
        system = target.platform
        kinds = self.roles[system]
        extras = tuple(role for role in kinds if role != 'front')
        self._remaining = (('front',) if 'front' in kinds else ()) + extras
        self._game = None
        if 'front' in kinds:
            # Use the same immutable per-title front claim as Library import.
            saved, missing = self.count.saved, self.count.unavailable
            available = self.album.available(self.album.read(target.key)) if target.key else ()
            if any(p.role == 'front' for p in (*target.personal, *available)):
                self.report(system, 'front', 'existing')
            elif target.pinned or target.displayed:
                # A chosen screenshot protects the card, but is not a front cover.
                self.report(system, 'front', 'skipped')
            else:
                super()._one(target)
                self.report(system, 'front', 'added' if self.count.saved > saved else
                            'unmatched' if self.count.unavailable > missing else 'skipped')
            self._remaining = extras
        if not extras:
            return
        listing = self._eligible(target)
        signature = LocalGame.signature_for(target.rom)
        self._game = (target.rom, signature) if signature else None
        for index, role in enumerate(extras):
            self._remaining = extras[index:]
            self.guard()
            if not listing or not signature:
                self.count.skipped += 1
                self.report(system, role, 'skipped')
                continue
            self._check_game()
            record = self.album.read(target.key)
            if any(i.role == role for i in (*target.personal, *record.pictures)):
                self.count.unchanged += 1
                self.report(system, role, 'existing')
                continue
            assets = self.catalog.lookup(target, role, self.source, exact=True,
                                         expected_scan=listing.ident if self.index else None)
            if (len(assets) != 1 or assets[0].role != role or assets[0].source != self.source
                    or not compatible_market(target.region, assets[0].region)
                    or (self.index and listing.picture and listing.picture.region and assets[0].region
                        and not compatible_market(listing.picture.region, assets[0].region))):
                self.count.unavailable += 1
                self.report(system, role, 'unmatched')
                continue

            def unchanged():
                self.guard()
                self._check_game()
                if snapshot() != (self.index.note if self.index else None):
                    raise Stopped('The game directory changed. Refresh the Library.')
                self.known.require_current()
                if self.album.read(target.key) != record:
                    raise file_guard.Changed('The game artwork changed during download.')

            asset, = assets
            unchanged()
            raw, tag = self._get(asset.url, asset.size or MAX_BYTES, '')
            unchanged()
            image = self.album.download(asset, asset.image_bytes(raw), tag)
            unchanged()
            updated = self.album.update(target.key, expected=record, pictures=(image,))
            self.count.saved += 1
            self.report(system, role, 'added')
            self.saved(target.key, self.album.available(updated), updated.choice)
