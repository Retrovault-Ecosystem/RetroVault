"""Detached import decisions, before identity, artwork or folder publication."""
from dataclasses import dataclass, replace
from pathlib import Path

from .canonicalization import title_key
from .discovery import DiscoveryCancelled
from .identity import location_key, _signature
from .rom_tags import RomTags, describe_rom
from .import_files import ImportFileChecks, NeededFile, arcade_release


@dataclass(frozen=True, slots=True)
class ScannedFile:
    stamp: tuple[int, ...]
    members: tuple[str, ...]
    preferred: str | None
    has_disc: bool

    @staticmethod
    def signature(path):
        return tuple(_signature(Path(path)))

    def check(self, path):
        if self.signature(path) != self.stamp:
            raise ValueError(f'{Path(path).name} changed during selection. Add the folder again.')


@dataclass(frozen=True, slots=True)
class ImportRow:
    relative: str
    member: str
    platform: str
    tags: RomTags
    checked: bool
    files: tuple[NeededFile, ...] = ()

    @property
    def filename(self):
        return f'{self.relative}  ›  {self.member}' if self.member else self.relative


@dataclass(frozen=True)
class ImportReview:
    directory: str
    rows: tuple[ImportRow, ...]
    existing: int


@dataclass(frozen=True)
class ImportDecision:
    offered: int
    selected: int
    existing: int
    # Absolute path -> () skip file, (members...) restrict archive, None clear rule.
    changes: tuple


def _family(platform, tags):
    return platform.casefold(), title_key(tags.title)


def review_import(discovered, inventory, physical, choices, scanner, control, config):
    """Offer new releases, including previously skipped ones. Keep existing games.

    Use only ordinals into this scan as the answer. Paths and member names always
    come from discovery, never editable labels or a filtered/sorted view index.
    """
    known, families = set(), set()
    for game in physical:
        control.check()
        known.add(location_key(game.rom))
        families.add(_family(game.platform, describe_rom(game.rom)))

    checks = ImportFileChecks(config, scanner.archive_runtime, control)
    rows, regions, groups = [], set(), []
    existing = 0
    prompt = False
    for game in discovered.games:
        control.report('Reading versions')
        path = location_key(game.rom)
        relative = str(Path(game.rom).relative_to(discovered.source.path))
        file = inventory[game.rom]
        members = file.members
        previous = choices.get(path)
        if previous and not members:
            raise ValueError(f'Unable to verify the imported versions inside {relative}.')
        if len(members) > 1 or previous is not None:
            prompt = True
        indices, kept = [], []
        previous_set = set(previous) if previous is not None else None
        for member in members or ('',):
            control.check()
            media = getattr(game, 'media_set', None)
            if getattr(game, 'media_choices', ()):
                media = next(m for m in game.media_choices if m.member == member)
            tags = describe_rom(media.title + '.cue' if media else member or game.rom)
            release = arcade_release(game) if not member else None
            if release:
                tags = replace(tags, title=release.name)
                if release.kind:
                    category = {'bootleg': 'Unofficial', 'hack': 'Fan mods',
                                'prototype': 'Pre-releases', 'location test': 'Pre-releases'}
                    tags = replace(tags, kinds=(category.get(release.kind, 'Alternates'),),
                                   details=(release.kind.capitalize(),))
            if media and media.multiple:
                tags = replace(tags, details=(*tags.details, media.label))
            platform, platform_id = scanner.member_system(game, member, file.preferred)
            family = _family(platform, tags)
            included = previous_set is None or member in previous_set
            if path in known and included:
                existing += 1
                kept.append(member)
            else:
                core = (game.core if platform == game.platform and platform_id == game.rvdb_platform_id
                        else scanner.core_mapper.get_core(platform_id or platform))
                edition = replace(game, media_set=media) if media and member else game
                files = checks.for_game(edition, member, members, platform, platform_id,
                                        media.core if media else core, tags)
                prompt |= tags.needs_review or family in families or bool(files)
                regions.update(tags.regions)
                indices.append(len(rows))
                rows.append(ImportRow(relative, member, platform, tags, included, files))
            families.add(family)
        groups.append((game, path, kept, indices))

    if not rows or not (prompt or len(regions) > 1):
        return discovered, None

    # A new support file is already used by its owner. Show it as a separate
    # title only if explicitly checked. Never remove an existing Library entry.
    if checks.companions:
        for i, row in enumerate(rows):
            source = Path(discovered.source.path) / row.relative
            owner = checks.companions.get((source, row.member))
            if owner and not row.files:
                note = NeededFile(owner, 'Used by this game', 'Included', '',
                                  'Check this row only to add the support file as a separate game.')
                tags = replace(row.tags, kinds=('Support files',), details=('Support file',))
                rows[i] = replace(row, checked=False, tags=tags, files=(note,))

    control.check()
    answer = control.choose_import(ImportReview(discovered.source.path, tuple(rows), existing))
    control.check()
    if answer is None:
        raise DiscoveryCancelled()
    if (not isinstance(answer, frozenset)
            or any(type(i) is not int or i < 0 or i >= len(rows) for i in answer)):
        raise ValueError('Invalid game version selection. Add the folder again.')
    if not answer:
        raise DiscoveryCancelled()

    games, changes = [], []
    for game, path, kept, indices in groups:
        control.check()
        file = inventory[game.rom]
        file.check(game.rom)
        if getattr(game, 'media_set', None):
            game.media_set.verify()
        if path != location_key(game.rom):
            raise ValueError(f'{Path(game.rom).name} changed during selection. Add the folder again.')
        selected = kept + [rows[i].member for i in indices if i in answer]
        allowed = None
        if not selected:
            allowed = ()
        else:
            if file.members:
                if len(selected) < len(file.members):
                    allowed = tuple(sorted(selected))
                member = file.preferred
                if getattr(game, 'media_choices', ()):
                    editions = tuple(m for m in game.media_choices if m.member in selected)
                    game = scanner.bundled_game(discovered.source, game.rom, editions)
                    member = game.media_set.member
                elif member not in selected:
                    member = scanner.archive_runtime.preferred_from_members(game.rom, selected)
                    game = scanner.game_for_file(discovered.source, game.rom, member, file.has_disc)
                    if game is None:
                        raise ValueError('The selected version does not match a supported cartridge.')
                if allowed and not getattr(game, 'media_choices', ()):
                    scanner.archive_scan_cache.remember_choice(game.rom, allowed, member)
            games.append(game)
        # A newly added nested folder needs its own copy of an existing
        # restriction, even when the parent already has the same choice.
        if allowed is not None or path in choices:
            changes.append((path, allowed))
        media = getattr(game, 'media_set', None)
        if media and media.multiple:
            for part in ([p for p, _ in media.stamps] if media.packed else media.paths):
                if part != media.anchor and part.is_relative_to(discovered.source.path):
                    item = str(part)
                    if allowed == () or item in choices:
                        changes.append((item, allowed))
    decision = ImportDecision(len(rows), len(answer), existing, tuple(changes))
    return replace(discovered, games=tuple(games)), decision
