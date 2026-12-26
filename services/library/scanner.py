import os
from pathlib import Path

from services.file_guard import directory as open_directory, read, regular
from services.emulators.models import C64, CPC, PET, CBM510, CBM610, VIC20, PLUS4, ZX_SPECTRUM
from services.libretro_runtime.cartridge_formats import SMALL_FORMATS, check_cartridge, genesis_cartridge, mega_duck_cartridge
from services.libretro_runtime.models import Limits

from services.library.archive_scan_cache import ArchiveScanCache

from services.retroarch.archive_runtime import ArchiveRuntime

from services.library.core_mapper import CoreMapper, SUPPLEMENTAL_ROUTES
from services.library.models import Game
from services.library.import_review import ScannedFile
from services.library.media_formats import FORMATS, PLAYLISTS, SYSTEMS
from services.library.media_sets import collect_media
from services.library.rvdb_resolver import (
    RVDBLibraryResolver,
)


SUPPORTED_EXTENSIONS = {
    **{suffix: name for suffix, (name, _) in SUPPLEMENTAL_ROUTES.items()},

    ".gb": "Game Boy",
    ".gbc": "Game Boy Color",
    ".gba": "Game Boy Advance",
    ".a26": "Atari 2600",
    ".a52": "Atari 5200",
    ".a78": "Atari 7800",
    ".lnx": "Atari Lynx",

    ".sms": "Sega Master System",
    ".sg": "Unknown",

    ".gg": "Sega Game Gear",

    ".nes": "Nintendo Entertainment System",
    ".unf": "Nintendo Entertainment System",
    ".unif": "Nintendo Entertainment System",

    ".sfc": "Super Nintendo",

    ".smc": "Super Nintendo",

    ".bin": "Unknown",
    ".sna": "Unknown",
    ".prg": "Unknown",

    ".gen": "Sega Genesis",

    ".smd": "Sega Genesis",

    ".md": "Sega Genesis",

    ".chd": "Unknown",

    ".iso": "Unknown",

    ".cue": "Unknown",

    ".zip": "Arcade",

    ".7z": "Archive",

    ".z64": "Nintendo 64",

    ".n64": "Nintendo 64",

    ".v64": "Nintendo 64",

}

# A Library scan must retain cartridges that can be played by another
# backend, including DS and N64 games above the managed worker size limit.
# Only inspect extensions also common in non-game files or shared formats.
_IDENTIFY = {'.nx', '.lutro', '.vms', '.cas', '.com', '.st', '.adf', '.pz', '.pzp', '.uw8', '.exe', '.prg', '.p', '.crt', '.sc', '.wasm', '.hex', '.car', '.p8', '.min',
             '.sv', '.sna', '.ngc', '.vec'}
_PRG_NAMES = {
    CBM510: 'Commodore CBM-5x0',
    CBM610: 'Commodore CBM-II',
    PET: 'Commodore PET',
    C64: 'Commodore 64',
    VIC20: 'Commodore VIC-20',
    PLUS4: 'Commodore Plus/4',
}
_PRG_FOLDERS = {
    CBM510: ('cbm5x0', 'commodorecbm5x0', 'cbm510', 'commodore510', 'p500'),
    CBM610: ('cbmii', 'commodorecbmii', 'cbm610', 'commodore610', 'cbm2'),
    PET: ('pet', 'commodorepet'),
    VIC20: ('vic20', 'commodorevic20'),
    PLUS4: ('plus4', 'commodoreplus4'),
}
_PRG_BASES = {
    0x0003: CBM510,
    0x10003: CBM610,
    0x0401: PET,
    0x0801: C64,
    0x1201: VIC20,
    0x1001: PLUS4,
}
_SNAPSHOT_NAMES = {CPC: 'Amstrad CPC', ZX_SPECTRUM: 'ZX Spectrum'}


def _identify(extension, data):
    if extension == '.prg':
        from services.libretro_runtime.cartridge_formats import commodore_program
        return _PRG_BASES[commodore_program(data)]
    if extension == '.sna':
        if data[:8] == b'MV - SNA':
            from services.libretro_runtime.cartridge_formats import check_cpc_snapshot
            check_cpc_snapshot(data)
            return CPC
        check_cartridge(extension, data)
        return ZX_SPECTRUM
    check_cartridge(extension, data)
    return SUPPLEMENTAL_ROUTES[extension][1]


class RomScanner:

    def __init__(
        self,
        rvdb_resolver=None,
        archive_scan_cache=None,
    ):

        self.core_mapper = CoreMapper()

        self.rvdb_resolver = rvdb_resolver

        self.archive_runtime = ArchiveRuntime()
        self.archive_scan_cache = archive_scan_cache or ArchiveScanCache()

    def _identify_member(self, archive, member, extension):
        from services.emulators.managed_archive import scan_member

        platforms = (tuple(_PRG_NAMES) if extension == '.prg'
                     else tuple(_SNAPSHOT_NAMES) if extension == '.sna'
                     else (SUPPLEMENTAL_ROUTES[extension][1],))

        def identify(source, name):
            return _identify(extension, scan_member(source, name, platforms[0]))

        return self.archive_scan_cache.cartridge_hint(archive, member, identify, platforms)

    def _mega_duck_bin(self, directory, filename, member, has_disc):
        folder = ''.join(c for c in Path(directory).name.casefold() if c.isalnum())
        if folder not in ('megaduck', 'cougarboy') or has_disc:
            return False
        try:
            if member:
                return self.archive_scan_cache.mega_duck_bin(os.path.join(directory, filename), member)
            with open_directory(Path(directory).absolute()) as folder:
                with regular(folder.fd, filename, single=False) as (source, info):
                    return mega_duck_cartridge(source.read(512), info.st_size)
        except (OSError, ValueError, RuntimeError):
            return False

    def _genesis_bin(self, directory, filename, member, has_disc):
        try:
            if member:
                return self.archive_scan_cache.genesis_bin(os.path.join(directory, filename), member)
            if not has_disc:
                with open_directory(Path(directory).absolute()) as folder:
                    with regular(folder.fd, filename, single=False) as (source, info):
                        return (info.st_size <= Limits().rom_bytes
                                and genesis_cartridge(source.read(512), info.st_size))
        except (OSError, ValueError, RuntimeError):
            pass
        return False

    def _resolve_platform(
        self,
        extension,
        legacy_platform,
        directory="",
    ):

        supplemental = SUPPLEMENTAL_ROUTES.get(extension)
        if self.rvdb_resolver is None:
            if supplemental:
                return supplemental
            return (
                legacy_platform,
                "",
            )

        rvdb_platform = (
            self.rvdb_resolver
            .platform_for_extension(
                extension
            )
        )

        if rvdb_platform is None:
            if extension == '.sg':
                # SG-1000 and SC-3000 share this suffix. Only an explicit
                # console folder and matching RVDB ownership can narrow it.
                folder = ''.join(c for c in os.path.basename(os.path.normpath(directory)).casefold()
                                 if c.isalnum())
                if folder in {'sg1000', 'segasg1000'}:
                    owners = getattr(self.rvdb_resolver, 'platforms_for_extension', None)
                    if owners:
                        for owner in owners(extension):
                            if owner.id == 'platform.sega.sg1000':
                                return owner.name, owner.id
            if supplemental:
                owners = getattr(self.rvdb_resolver, 'platforms_for_extension', None)
                if owners is not None and not owners(extension):
                    return supplemental
            return (
                legacy_platform,
                "",
            )

        return (
            rvdb_platform.name,
            rvdb_platform.id,
        )

    def scan(self, source, *, control=None, inventory=None):

        games = []
        choices = getattr(source, 'rom_choices', {})
        media_files = {}
        bundles = {}

        root = os.path.expanduser(
            source.path
        )

        if control is not None:
            from services.library.source_validator import SourceValidator
            problems = SourceValidator().validate(source)
            if problems:
                raise ValueError(f'Cannot scan {source.name}: ' + '; '.join(problems))
            control.check()

        def walk_error(error):
            raise error

        walk = os.walk(root, onerror=walk_error) if control is not None else os.walk(root)
        for directory, folders, files in walk:
            has_disc = any(f.casefold().endswith(('.cue', '.gdi', '.ccd', '.mds')) for f in files)
            if control is not None:
                control.report("Directories")

            for filename in files:
                if control is not None:
                    control.report("Scanning")

                ext = os.path.splitext(filename)[1].lower()
                # Resolve discs, playlists and support tracks only after the
                # whole tree is known, regardless of directory listing order.
                if ext in FORMATS or ext in PLAYLISTS:
                    media_files[Path(directory, filename).absolute()] = has_disc
                    continue
                if ext not in SUPPORTED_EXTENSIONS:
                    continue

                path = os.path.join(directory, filename)
                allowed = choices.get(os.path.realpath(path)) if choices else None
                if allowed == () and ext not in ('.7z', '.zip'):
                    continue
                members, preferred = (), None
                if inventory is not None:
                    try:
                        before = ScannedFile.signature(path)
                    except FileNotFoundError:
                        continue
                if ext == '.7z':
                    if inventory is not None:
                        members, preferred = self.archive_scan_cache.inspect_members(
                            path, self.archive_runtime, control)
                    elif allowed:
                        preferred = self.archive_scan_cache.chosen_member(
                            path, self.archive_runtime, allowed, control)
                        if not preferred:
                            continue
                    else:
                        preferred = self.archive_scan_cache.preferred_member(
                            path, self.archive_runtime, **({'control': control} if control is not None else {}))
                if ext in ('.zip', '.7z'):
                    from .disk_archives import scan_archive
                    choices_in_file = scan_archive(Path(path).absolute(), preferred, control)
                    if choices_in_file:
                        bundles[Path(path).absolute()] = choices_in_file
                        continue
                    if allowed == () or (ext == '.zip' and allowed):
                        continue
                    if preferred and Path(preferred).suffix.lower() not in SUPPORTED_EXTENSIONS:
                        continue
                game = self.game_for_file(source, path, preferred, has_disc)
                if game is not None:
                    if inventory is not None:
                        inventory[path] = ScannedFile(before, members, preferred, has_disc)
                    games.append(game)

        from .disk_archives import bundle_groups
        for archive, editions in bundle_groups(bundles):
            if control is not None:
                control.check()
            allowed = choices.get(os.path.realpath(archive)) if choices else None
            if allowed is not None:
                editions = tuple(m for m in editions if m.member in allowed)
            if not editions:
                continue
            path = str(archive)
            game = self.bundled_game(source, path, editions)
            if inventory is not None:
                inventory[path] = ScannedFile(game.media_set.stamps[0][1],
                                              tuple(m.member for m in editions), game.media_set.member, True)
            games.append(game)

        sets, claimed = collect_media(media_files, control)
        for path, has_disc in media_files.items():
            if control is not None:
                control.check()
            if path in claimed or choices and choices.get(os.path.realpath(path)) == ():
                continue
            media = sets.get(path)
            if media is None and path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            if inventory is not None:
                try:
                    before = ScannedFile.signature(path)
                except FileNotFoundError:
                    continue
            game = self.game_for_file(source, str(path), None, has_disc, media=media)
            if game is not None:
                if inventory is not None:
                    inventory[str(path)] = ScannedFile(before, (), None, has_disc)
                games.append(game)

        if control is None:
            self.archive_scan_cache.flush()
        return games

    def member_system(self, game, member, preferred):
        """Display the member's own system without unpacking every alternative."""
        if getattr(game, 'media_choices', ()):
            media = next(m for m in game.media_choices if m.member == member)
            system = SYSTEMS.get(media.system)
            return (system.name, system.platform) if system else ('Unknown', '')
        if not member or member == preferred:
            return game.platform, game.rvdb_platform_id
        extension = Path(member).suffix.lower()
        if extension == Path(preferred).suffix.lower() and extension not in {'.bin', '.prg', '.sna'}:
            return game.platform, game.rvdb_platform_id
        extension = {'.smd': '.md', '.unf': '.nes', '.unif': '.nes'}.get(extension, extension)
        if extension in ('.bin', '.prg', '.sna'):
            return 'Unknown', ''
        return self._resolve_platform(extension, SUPPORTED_EXTENSIONS.get(extension, 'Unknown'),
                                      os.path.dirname(game.rom))

    def bundled_game(self, source, path, editions):
        media = min(editions, key=lambda m: (self.archive_runtime._member_rank(Path(path), m.member),
                                             m.member.casefold(), m.member))
        game = self.game_for_file(source, path, None, True, media=media)
        game.media_choices = editions
        return game

    def game_for_file(self, source, path, preferred_member, has_disc, *, media=None):
        """Resolve the exact edition, including a changed choice inside an archive."""
        if media is not None:
            system = SYSTEMS.get(media.system)
            return self._game(source, path, media.title, system.name if system else 'Unknown',
                              system.platform if system else '', media)
        directory, filename = os.path.split(path)
        game_name, extension = os.path.splitext(filename)
        platform_extension = extension.lower()
        identified = None
        if platform_extension in _IDENTIFY:
            try:
                data = read(path, SMALL_FORMATS[platform_extension], single=False)
                identified = _identify(platform_extension, data)
            except (OSError, ValueError):
                return None
        if preferred_member:
            member_extension = os.path.splitext(preferred_member)[1].lower()
            if member_extension in SUPPORTED_EXTENSIONS and member_extension != '.7z':
                platform_extension = member_extension
        legacy_platform = SUPPORTED_EXTENSIONS[platform_extension]
        if platform_extension == '.smd' or (
            platform_extension == '.bin' and self._genesis_bin(
                directory, filename, preferred_member, has_disc
            )
        ):
            platform_extension = '.md'
            legacy_platform = SUPPORTED_EXTENSIONS['.md']
        elif platform_extension in {'.unf', '.unif'}:
            platform_extension = '.nes'

        platform, rvdb_platform_id = self._resolve_platform(
            platform_extension, legacy_platform, directory)
        if platform_extension == '.zip' and not preferred_member:
            # RVDB deliberately has no blanket ZIP extension owner. An
            # unbound "Arcade" title cannot be pinned in Media Studio and
            # cannot authorize a recommended core download.
            if game_name.casefold() == 'neogeo':
                return None  # shared BIOS, never a separate game
            if rvdb_platform_id in ('', 'platform.arcade'):
                from .import_files import arcade_system
                arcade = arcade_system(Path(path))
                if arcade is not None:
                    platform, rvdb_platform_id = arcade
        if preferred_member and platform_extension in _IDENTIFY:
            try:
                identified = self._identify_member(path, preferred_member, platform_extension)
            except (OSError, ValueError, RuntimeError):
                return None
        if platform_extension == '.cas':
            # RVDB also lists Atari tapes. The positive header and
            # complete record chain must agree before overriding it.
            platform, rvdb_platform_id = SUPPLEMENTAL_ROUTES['.cas']
        if platform_extension == '.com':
            # A raw COM file has no signature. Require explicit console context.
            folder = ''.join(c for c in Path(directory).name.casefold() if c.isalnum())
            if folder not in ('dos', 'msdos'):
                return None
        if platform_extension == '.prg':
            # A BASIC address alone cannot distinguish every model.
            # Require matching folders for expansion configurations.
            folder = ''.join(c for c in Path(directory).name.casefold() if c.isalnum())
            if identified != C64 and folder not in _PRG_FOLDERS[identified]:
                return None
            if any(folder in labels and device != identified for device, labels in _PRG_FOLDERS.items()):
                return None
            platform, rvdb_platform_id = _PRG_NAMES[identified], identified
        if platform_extension == '.sna':
            platform, rvdb_platform_id = _SNAPSHOT_NAMES[identified], identified
        if platform_extension == '.bin' and self._mega_duck_bin(
            directory, filename, preferred_member, has_disc
        ):
            from services.emulators.models import MEGA_DUCK
            platform, rvdb_platform_id = 'Mega Duck', MEGA_DUCK

        game = self._game(source, path, game_name, platform, rvdb_platform_id)
        if preferred_member:
            game.artwork_member = Path(preferred_member).name
        if platform_extension == '.zip' and not preferred_member:
            from .import_files import arcade_core, arcade_release
            if rvdb_platform_id == 'platform.arcade':
                game.core = arcade_core(path, game.core)
            release = arcade_release(game)
            if release:
                game.name = release.name
        return game

    def _game(self, source, path, game_name, platform, rvdb_platform_id, media=None):
        rvdb_game_id = genre = developer = publisher = ''
        year = 0
        if (self.rvdb_resolver is not None and rvdb_platform_id
                and not rvdb_platform_id.startswith('libretro.')):
            lookup = getattr(self.rvdb_resolver, 'game_for_rom_name', self.rvdb_resolver.game_for_name)
            rvdb_game = lookup(game_name, rvdb_platform_id)
            if rvdb_game is not None:
                rvdb_game_id = rvdb_game.id
                if rvdb_game.release_year not in (None, ''):
                    year = rvdb_game.release_year
                genre = ', '.join(ref.name for ref in rvdb_game.genres)
                developer = ', '.join(ref.name for ref in rvdb_game.developers)
                publisher = ', '.join(ref.name for ref in rvdb_game.publishers)

        return Game(name=game_name, platform=platform, year=year, genre=genre,
                    core=media.core if media else self.core_mapper.get_core(rvdb_platform_id or platform),
                    rom=path, source=source.name, rvdb_platform_id=rvdb_platform_id,
                    rvdb_game_id=rvdb_game_id, developer=developer, publisher=publisher, media_set=media)
