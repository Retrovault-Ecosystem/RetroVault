"""Detached, cancellable Library preparation. Publication belongs to LibraryService."""
from copy import deepcopy
from dataclasses import dataclass
import os
from pathlib import Path
from threading import Event
from time import monotonic


class DiscoveryCancelled(Exception):
    """Cancellation before the publication boundary; nothing was committed."""


@dataclass(frozen=True)
class DiscoveryProgress:
    phase: str
    count: int


class DiscoveryControl:
    def __init__(self, progress=None, *, choose_import=None):
        self._cancelled = Event()
        self.progress = progress or (lambda event: None)
        self.choose_import = choose_import
        self._seen_phases = set()
        self._last_report = 0.0
        self.counts = {}

    def cancel(self):
        self._cancelled.set()

    def check(self):
        if self._cancelled.is_set():
            raise DiscoveryCancelled()

    def report(self, phase, count=None):
        self.check()
        count = self.counts.get(phase, 0) + 1 if count is None else count
        self.counts[phase] = count
        now = monotonic()
        # Bound queued UI events instead of emitting one event per file.
        if phase not in self._seen_phases or now - self._last_report >= .1:
            self.progress(DiscoveryProgress(phase, count))
            self._seen_phases.add(phase)
            self._last_report = now
        self.check()


def relevant_config(config):
    return deepcopy((config.get('library', {}).get('sources', []),
                     config.get('paths', {}).get('artwork', {}).get('directory', '')))


@dataclass(frozen=True)
class DiscoveryRequest:
    kind: str
    directory: str | None
    config: dict
    registry_data: dict
    physical: tuple
    resolver: object
    registry: object


@dataclass(frozen=True)
class PreparedLibrary:
    request: DiscoveryRequest
    physical: tuple
    visible: tuple
    registry_data: dict
    archive_cache: object
    discovered: object = None
    added_count: int = 0
    skipped_count: int = 0
    unavailable: tuple = ()
    import_decision: object = None


def _reachable(sources, physical, control):
    """Keep a missing optional root from hiding games in available folders.

    A refresh must never discard an existing live row on the strength of a
    missing directory. Only tolerate ENOENT when no row depends on that root.
    Permission, traversal and other scan errors still abort publication.
    """
    available, missing = [], []
    for source in sources:
        control.check()
        if not source.enabled:
            continue
        root = Path(os.path.abspath(os.path.expanduser(source.path)))
        if source.type == 'local':
            try:
                root.stat()
            except FileNotFoundError:
                if any(Path(os.path.abspath(game.rom)).is_relative_to(root)
                       for game in physical if getattr(game, 'rom', None)):
                    raise ValueError(f'Cannot scan {source.name}. The game folder is missing.')
                missing.append(source.name)
                continue
        available.append(source)
    if missing and not available:
        raise ValueError('No game folders available. Check the folders in Settings.')
    return available, tuple(missing)


def prepare_library(request, control):
    from services.library.source_manager import SourceManager, rom_choices
    from services.library.library_builder import LibraryBuilder
    from services.library.bulk_import import BulkImporter
    from services.artwork.service import ArtworkService
    from services.artwork.collection import card_styles
    from services.library.canonicalization import LibraryCanonicalizer
    from services.library.identity import game_identity, location_key

    control.report('Scanning', 0)
    builder = LibraryBuilder(rvdb_resolver=request.resolver)
    discovered = None
    decision = None
    unavailable = ()
    if request.kind == 'import':
        choices = rom_choices(request.config)
        inventory = {} if control.choose_import is not None else None
        discovered = BulkImporter(scanner=builder.scanner).import_directory(
            request.directory, control=control, inventory=inventory,
            rom_choices=choices if inventory is None else None)
        if inventory is not None:
            from .import_review import review_import
            discovered, decision = review_import(discovered, inventory, request.physical,
                                                 choices, builder.scanner, control, request.config)
        incoming = list(discovered.games)
    else:
        sources, unavailable = _reachable(SourceManager(config=request.config).sources(),
                                          request.physical, control)
        incoming = builder.build(sources, control=control)
    control.report('Preparing identities', 0)
    incoming, staged = request.registry.stage(
        incoming, control=control, original=request.registry_data)
    added, skipped = len(incoming), 0
    if request.kind == 'import':
        physical = list(request.physical)
        known = {game_identity(game) for game in physical}
        added = sum(game_identity(game) not in known for game in incoming)
        skipped = len(discovered.games) - added
        incoming_ids = {game_identity(game) for game in incoming}
        incoming_paths = {location_key(game.rom) for game in incoming}
        physical = [game for game in physical if game_identity(game) not in incoming_ids
                    and location_key(game.rom) not in incoming_paths] + incoming
    else:
        physical = incoming
    artwork = ArtworkService(directory=request.config.get('paths', {}).get('artwork', {}).get('directory', ''),
                             rvdb_resolver=request.resolver, control=control,
                             card=card_styles(request.config))
    control.report('Artwork', 0)
    for index, game in enumerate(physical):
        control.report('Artwork', index)
        game.artwork = artwork.get_artwork(game) or ''
    if any(not game.artwork for game in physical):
        from services.game_catalog.library import fill_local_covers
        fill_local_covers(physical, artwork.directory, artwork.card, control.check)
    control.report('Preparing families', 0)
    visible = LibraryCanonicalizer().canonicalize(physical)
    if decision:
        if (len(incoming) != len(discovered.games)
                or location_key(request.directory) != discovered.source.path):
            raise ValueError('The selected game files changed. Add the folder again.')
        for game in incoming:
            control.check()
            item = inventory[game.rom]
            item.check(game.rom)
            record = staged['files'][game.local_file_id]
            if tuple(record['signature']) != item.stamp or record['path'] != location_key(game.rom):
                raise ValueError('A selected game changed during import. Add the folder again.')
    control.check()
    return PreparedLibrary(request, tuple(physical), tuple(visible), staged,
                           builder.scanner.archive_scan_cache, discovered, added, skipped, unavailable,
                           decision)
