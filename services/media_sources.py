"""User-initiated Media Studio selections. Viewing the catalog never opens a connection."""
from collections import Counter
from dataclasses import dataclass

from services import emumovies, media_catalog as extras, media_paks as paks
from services.media_borders import BORDER_LABELS, Borders
from services.artwork.catalog import Stopped, Target
from services.artwork.collection import BOXES, LIBRETRO, ROLES
from services.artwork.download import RUN_LIMIT, free_space
from services.artwork.provider_types import SCAN_TYPES, THUMBNAIL_TYPES
from services.artwork.source_pass import SourcePictures
from services.game_catalog.library import LocalGame
from services.game_catalog.platforms import SYSTEMS, cover_variant

PUBLIC = {'libretro': LIBRETRO, 'launchbox': BOXES}
SOURCES = {'libretro': 'Libretro', 'launchbox': 'LaunchBox',
           'github': 'GitHub', 'emumovies': 'EmuMovies'}
APP = 'app'
MENUS = {'palettes': (extras.THEME,), 'effects': tuple(extras.CUES.values())}
SYSTEM_BORDERS = ('console', 'overlay')
GAME_BORDERS = ('game', 'game_overlay')
OVERLAYS = ('overlay', 'game_overlay')
MEDIA = {
    'console': 'System bezel', 'game': 'Game bezels',
    'overlay': 'System overlay', 'game_overlay': 'Game overlays',
    'palettes': 'Menu themes',
    'effects': 'Menu sounds', 'video': 'Gameplay videos',
    **ROLES, 'play': 'Gameplay screenshots', 'title': 'Title screens', 'render': '3D box art',
}
HELP = {
    'console': 'Duimon · One border for the whole system in Managed Libretro.',
    'game': 'The Bezel Project · A custom Managed Libretro border for each matching game.',
    'overlay': 'Duimon · One RetroArch overlay for the whole system.',
    'game_overlay': 'The Bezel Project · A RetroArch overlay for each matching game.',
    'palettes': 'Catppuccin · Three extra color schemes. Choose one in Media → Themes.',
    'effects': 'Virix · Four short menu sounds. Turn them on in Media → Sounds.',
    'video': 'Short MP4 previews to watch in your Library. Existing video links stay in place.',
    'render': 'A picture of the game box at an angle. Find it in Media Studio → Artwork.',
    'front': 'The original flat front cover. Existing covers and your chosen picture stay in place.',
    'play': 'Still images showing the game in action.',
    'logo': 'The game name as a graphic, usually with a transparent background.',
    'title': 'The opening screen with the game title.',
    'cart': 'A picture of the game cartridge.',
    'disc': 'A picture of the label on the disc.',
}
LABELS = {**{k: v[0] for k, v in SYSTEMS.items()}, **paks.MOVIE_SYSTEMS, **BORDER_LABELS, APP: 'RetroVault menus'}


def offers(provider, *, overlays=False):
    if provider in PUBLIC:
        index = THUMBNAIL_TYPES if provider == 'libretro' else SCAN_TYPES
        return {system: tuple(types.split()) for system, types in index.items()}
    if provider == 'emumovies':
        return {system: tuple(items) for system, items in emumovies.MEMBER_PACKS.items()}
    if provider == 'github':
        sources = [('console', paks.PICTURES), ('game', extras.FRAMES)]
        if overlays:
            sources.extend((('overlay', paks.PICTURES), ('game_overlay', extras.FRAMES)))
        return {APP: tuple(MENUS), **{
            system: tuple(kind for kind, available in sources if system in available)
            for system in sorted(paks.PICTURES.keys() | extras.FRAMES.keys())}}
    raise ValueError('Choose a media source.')


def available(provider, counts, *, overlays=False):
    """System frames do not require ROMs. Other game media needs Library targets."""
    result = {}
    for system, kinds in offers(provider, overlays=overlays).items():
        allowed = tuple(k for k in kinds if system == APP or k in SYSTEM_BORDERS or counts[system])
        if allowed:
            result[system] = allowed
    return result


@dataclass(frozen=True)
class Selection:
    provider: str
    pairs: tuple

    @classmethod
    def choose(cls, provider, systems, kinds, counts, *, overlays=False):
        inventory = available(provider, counts, overlays=overlays)
        systems, kinds = set(systems), set(kinds)
        pairs = tuple((s, k) for s, types in inventory.items() if s in systems for k in types if k in kinds)
        if (not pairs or systems - inventory.keys() or kinds != {k for _, k in pairs}):
            raise ValueError('Choose one or more available systems and media types.')
        return cls(provider, pairs)

    def check(self, counts, *, overlays=False):
        systems, kinds = zip(*self.pairs) if self.pairs else ((), ())
        if self != self.choose(self.provider, systems, kinds, counts, overlays=overlays):
            raise ValueError('The selection has changed. Check your systems and media types.')

    def selected(self):
        result = {}
        for system, kind in self.pairs:
            result.setdefault(system, []).append(kind)
        return result


@dataclass(frozen=True)
class Game:
    target: Target
    edition: str = ''
    local_file_id: str = ''

    @property
    def name(self):
        return self.target.name

    @property
    def rom(self):
        return self.target.rom

    @property
    def rvdb_platform_id(self):
        return self.target.platform

    @classmethod
    def snapshot(cls, game):
        target = Target.from_game(game)
        ids = [k for k, rom in paks.display_editions(game).items() if rom == target.rom]
        return cls(target, ids[0] if len(ids) == 1 else '', getattr(game, 'local_file_id', '') or '')


class Receipt:
    """Bounded counts only. Never store a member URL, credentials or ROM name in a report."""

    def __init__(self):
        self.rows = {}
        self.counts = Counter()
        self.warnings = []

    def add(self, system, kind, outcome, count=1):
        self.rows.setdefault((system, kind), Counter())[outcome] += count
        self.counts[outcome] += count

    def warning(self, message):
        if len(self.warnings) < 5 and message not in self.warnings:
            self.warnings.append(message)

    def summary(self):
        c = self.counts
        return (f'{c["added"]:,} added   ·   {c["existing"]:,} already here   ·   '
                f'{c["unmatched"]:,} no match   ·   {c["skipped"]:,} skipped   ·   {c["errors"]:,} errors')

    def details(self):
        lines = []
        for (system, kind), counts in self.rows.items():
            parts = [f'{n:,} {label}' for key, label in (
                ('added', 'added'), ('existing', 'already here'), ('unmatched', 'unmatched'),
                ('skipped', 'skipped'), ('errors', 'errors')) if (n := counts[key])]
            lines.append(f'{LABELS[system]} · {MEDIA[kind]}    ' + '   /   '.join(parts))
        return '\n'.join(lines + self.warnings)


def download(selection, games, directory, fetch, worker, receipt, validate_frame, *, overlay_config=None):
    """Single background job for a checked public selection. No fallbacks to other providers."""
    targets = tuple(row.target for row in games)
    counts = Counter(t.platform for t in targets)
    selection.check(counts, overlays=overlay_config is not None)
    if selection.provider == 'github':
        return _collections(selection, games, fetch, worker, receipt, validate_frame, overlay_config)
    if selection.provider not in PUBLIC:
        raise ValueError('Sign in on EmuMovies to get member collections.')
    roles = selection.selected()
    selected = tuple(t for t in targets if t.platform in roles)
    total = len(selected)

    def report(name, stats):
        worker.progress.emit(name, stats.examined, total)

    work = SourcePictures(directory, PUBLIC[selection.provider], roles, fetch, report=receipt.add,
                          saved=worker.saved.emit, progress=report, cancelled=worker.isInterruptionRequested)
    try:
        work.run(selected)
    finally:
        for problem in work.failures:
            receipt.warning(problem)
        for note in work.notes.values():
            receipt.warning(note)
    return receipt.summary()


def _collections(selection, games, fetch, worker, receipt, validate, overlay_config):
    counts = Counter(row.target.platform for row in games)
    groups = selection.selected()
    total = sum(1 for s, k in selection.pairs if k in MENUS)
    total += sum(int(bool(set(kinds).intersection(SYSTEM_BORDERS))) +
                 (counts[s] if set(kinds).intersection(GAME_BORDERS) else 0)
                 for s, kinds in groups.items())
    done = received = 0

    def guard():
        if worker.isInterruptionRequested():
            raise Stopped('Download stopped. Finished items are safe.')

    def get(url, limit, tag):
        nonlocal received
        guard()
        if received + limit > RUN_LIMIT:
            raise Stopped('1 GB download limit reached. Finished items are safe.')
        free_space(extras._directory())
        data, etag = fetch(url, limit, tag)
        guard()
        if not data or len(data) > limit:
            raise ValueError('Unexpected media size.')
        received += len(data)
        return data, etag

    def next_item(message):
        nonlocal done
        guard()
        done += 1
        worker.progress.emit(message, done, total)

    borders = None
    if any(s != APP for s in groups):
        borders = Borders(overlay_config, any(k in OVERLAYS for _, k in selection.pairs),
                          get, validate, guard)

    for system, kinds in groups.items():
        guard()
        if system == APP:
            for kind in kinds:
                next_item(MEDIA[kind])
                added = extras.obtain(MENUS[kind], get, worker.isInterruptionRequested)
                receipt.add(system, kind, 'added' if added else 'existing')
            continue
        system_kinds = tuple(k for k in kinds if k in SYSTEM_BORDERS)
        if system_kinds:
            next_item(LABELS[system])
            borders.save(system, system_kinds, receipt.add)
        game_kinds = tuple(k for k in kinds if k in GAME_BORDERS)
        if game_kinds:
            rows = [row for row in games if row.target.platform == system]
            _game_borders(borders, system, game_kinds, rows, next_item, receipt)
    return receipt.summary()


def _game_borders(borders, system, kinds, rows, next_item, receipt):
    duplicates = Counter(row.edition for row in rows)
    catalog = None
    used = set()

    def resolve():
        nonlocal catalog
        if catalog is None:
            catalog = extras.frame_index(system, borders.fetch)
        asset = extras.game_border_asset(target, *catalog)
        if not asset or asset.blob in used:
            return None
        used.add(asset.blob)
        return asset

    def recheck():
        if LocalGame.signature_for(target.rom) != signature:
            raise Stopped('A game changed during download. Refresh the Library.')

    for row in rows:
        target = row.target
        next_item(target.name)
        if (not target.key or not target.stem or not row.edition or duplicates[row.edition] != 1
                or cover_variant(target.stem) or cover_variant(target.title)
                or not (signature := LocalGame.signature_for(target.rom))):
            for kind in kinds:
                receipt.add(system, kind, 'skipped')
            continue
        borders.save(system, kinds, receipt.add, game=row, resolve=resolve, recheck=recheck)
