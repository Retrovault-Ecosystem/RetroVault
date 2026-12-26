"""Library disc players. A file extension is *not* a cartridge launch permission.

Each entry admits a local list only on a core advertising both m3u and
the corresponding physical format. Keep Library IDs (metadata and saves)
separate from these more restrictive, content-specific player selections.
Source: libretro-super/dist/info at fc9eedf69c452adfe4a1fc64ae59e4020a136518.
"""
from dataclasses import dataclass
import re

from services.emulators import models
from services.file_guard import directory, regular


@dataclass(frozen=True, slots=True)
class System:
    name: str
    platform: str
    aliases: str
    players: tuple

    def eligible(self, extensions):
        return tuple(core for core, formats in self.players
                     if extensions and extensions.issubset(formats.split()))


_CBM = 'd64 d71 d80 d81 d82 g64 g41 x64 d6z d7z d8z g6z g4z x6z d2m d4m'
_PCE = 'cue ccd chd toc'
_GC = 'gcm iso wbfs ciso gcz rvz wia'
_AMIGA = 'adf adz dms fdi ipf'
_AMIGA_CD = 'cue ccd nrg mds iso chd'
_ATARI = 'st msa stx dim ipf'
_DRIVE = 'dsk'
_PC = 'iso chd cue img ima'
# Prefer the existing local system and primary core names. Different
# metadata or a different set of extensions never broadens this list.
SYSTEMS = {
    'ps1': System('PlayStation', models.PSX, 'psx ps1 psone sonypsx sonyps1 sonyplaystation',
                  (('mednafen_psx_hw', 'cue toc ccd chd pbp bin'),
                   ('mednafen_psx', 'cue toc ccd chd pbp bin'),
                   ('pcsx_rearmed', 'bin cue img mdf pbp toc cbn ccd chd iso'),
                   ('swanstation', 'cue bin img iso chd pbp ecm mds'))),
    'ps2': System('PlayStation 2', 'libretro.sony.playstation.2', 'ps2 sonyps2 sonyplaystation2',
                  (('pcsx2', 'iso ciso cue bin chd cso zso mdf nrg img'),)),
    'saturn': System('Sega Saturn', 'platform.sega.saturn', 'saturn ss',
                     (('mednafen_saturn', 'ccd chd cue toc'), ('kronos', 'ccd chd cue iso mds'),
                      ('yabause', 'bin ccd chd cue iso mds'))),
    'dreamcast': System('Sega Dreamcast', 'platform.sega.dreamcast', 'dreamcast dc',
                        (('flycast', 'chd cdi bin cue gdi'), ('flycast_gles2', 'chd cdi bin cue gdi iso'))),
    'segacd': System('Sega CD', 'libretro.sega.sega.cd.mega.cd',
                     'megacd segamegacd segacdmegacd segamegacdsegacd',
                     (('genesis_plus_gx', 'cue iso chd'), ('picodrive', 'cue iso chd'))),
    'pcecd': System('PC Engine CD', 'libretro.nec.pc.engine.cd.turbografx.cd',
                    'pcecd tgcd turbografxcd turbografx16cd necpcenginecd necpcenginecdturbografxcd',
                    (('mednafen_pce_fast', _PCE), ('mednafen_pce', _PCE))),
    'gc': System('GameCube', 'platform.nintendo.gamecube', 'gc gcn ngc nintendogamecube',
                 (('dolphin', _GC),)),
    'wii': System('Wii', 'platform.nintendo.wii', 'nintendowii', (('dolphin', _GC),)),
    'cdi': System('Philips CD-i', 'libretro.philips.cd.i', 'cdi', (('same_cdi', 'chd iso cue'),)),
    'cd32': System('Amiga CD32', 'libretro.commodore.amiga.cd32', 'cd32 commodoreamigacd32',
                   (('puae', _AMIGA_CD), ('puae2021', _AMIGA_CD))),
    'cdtv': System('Amiga CDTV', 'libretro.commodore.amiga.cdtv', 'cdtv commodoreamigacdtv',
                   (('puae', _AMIGA_CD), ('puae2021', _AMIGA_CD))),
    'amiga': System('Commodore Amiga', models.AMIGA, 'amiga a500 a600 a1200 amiga500 amiga1200',
                    (('puae', _AMIGA), ('puae2021', _AMIGA), ('amiberry', _AMIGA))),
    'atarist': System('Atari ST', models.ATARI_ST, 'atariste ste ataristste',
                      (('hatari', _ATARI), ('hatarib', _ATARI), ('hatari2014', _ATARI))),
    'atari8': System('Atari 8-bit Computers', models.ATARI_XL, 'atari8bit atari800 atari800xl atarixl',
                     (('atari800', 'xfd atr dcm atx'),)),
    'c64': System('Commodore 64', models.C64, 'c64 cbm64', (('vice_x64', _CBM), ('vice_x64sc', _CBM))),
    'c128': System('Commodore 128', 'libretro.commodore.commodore.128', 'c128 cbm128', (('vice_x128', _CBM),)),
    'vic20': System('Commodore VIC-20', models.VIC20, 'vic20', (('vice_xvic', _CBM),)),
    'plus4': System('Commodore Plus/4', models.PLUS4, 'plus4 cplus4', (('vice_xplus4', _CBM),)),
    'pet': System('Commodore PET', models.PET, 'cbmpet', (('vice_xpet', _CBM),)),
    'cbmii': System('Commodore CBM-II', models.CBM610, 'cbmii cbm610', (('vice_xcbm2', _CBM),)),
    'cbm5': System('Commodore CBM-5x0', models.CBM510, 'cbm5x0 cbm510', (('vice_xcbm5x0', _CBM),)),
    'cpc': System('Amstrad CPC', models.CPC, 'cpc cpc464 cpc6128', (('cap32', _DRIVE),)),
    'pcw': System('Amstrad PCW', 'libretro.amstrad.pcw', 'pcw', (('zesarpcw', _DRIVE),)),
    'msx': System('MSX', models.MSX, 'msx1 microsoftmsx', (('fmsx', 'dsk fdi'), ('bluemsx', _DRIVE))),
    'msx2': System('MSX2', models.MSX2, 'microsoftmsx2', (('fmsx', 'dsk fdi'), ('bluemsx', _DRIVE))),
    'spectrum': System('ZX Spectrum', models.ZX_SPECTRUM, 'zxspectrum sinclairzxspectrum spectrum zxs',
                       (('fuse', 'scl trd dsk ipf'),)),
    'appleii': System('Apple II', 'libretro.apple.apple.ii', 'apple2 appleii apple2e appleiie',
                      (('applewin', 'do dsk nib po woz 2mg 2img'),)),
    'adam': System('Coleco ADAM', 'libretro.coleco.adam', 'adam', (('gearcoleco', 'ddp dsk'),)),
    'x68k': System('Sharp X68000', 'libretro.sharp.x68000', 'x68000 x68k',
                   (('px68k', 'dim img d88 88d hdm dup 2hd xdf'),)),
    'pc88': System('NEC PC-88', 'libretro.nec.pc.88', 'pc88 pc8801', (('quasi88', 'd88 u88'),)),
    'towns': System('Fujitsu FM Towns', 'libretro.other.computers.fujitsu.fm.towns', 'fmtowns',
                    (('geartowns', 'cue chd iso d77 d88 hdm xdf img mfm'),)),
    'dos': System('DOS', models.DOS, 'msdos pcdos dosbox', (('dosbox_pure', _PC), ('dosbox', _PC),
                  ('86box', 'iso cue chd mds ccd img ima flp vfd dsk 86f imd td0 fdi mfm xdf'))),
    'fds': System('Famicom Disk System', 'libretro.nintendo.famicom.disk.system', 'fds nintendofamicomdisksystem',
                  (('fceumm', 'fds'),)),
    'pcfx': System('NEC PC-FX', 'libretro.nec.pc.fx', 'pcfx', (('mednafen_pcfx', 'cue ccd toc chd'),)),
    '3do': System('3DO', 'libretro.other.consoles.3do', 'panasonic3do the3docompany3do',
                  (('opera', 'cue iso bin chd'),)),
    'psp': System('PlayStation Portable', 'libretro.sony.playstation.portable',
                  'psp sonypsp sonyplaystationportable', (('ppsspp', 'iso cso pbp chd'),)),
}

# A single file can already contain several sides (e.g. an FDS image).
# These players do not advertise multi-file playlist support.
SINGLE_ONLY = frozenset({'fds', 'pcfx', '3do', 'psp'})
FORMATS = frozenset('.' + e for system in SYSTEMS.values() for _, value in system.players for e in value.split())
OPTICAL = frozenset('.' + e for e in
                    'cue toc ccd gdi cdi mds iso chd cso ciso zso nrg rvz wbfs gcm gcz wia pbp mdf ecm cbn bin'.split())
PLAYLISTS = {'.m3u', '.m3u8'}
SHEETS = {'.cue', '.gdi', '.ccd', '.mds', '.toc'}
# Some formats (notably .dsk and .img) can represent quite different machines.
_TYPICAL = {
    **{'.' + e: 'c64' for e in _CBM.split()}, '.d71': 'c128',
    '.gcm': 'gc', '.wbfs': 'wii', '.msa': 'atarist', '.st': 'atarist', '.stx': 'atarist',
    '.cdi': 'dreamcast', '.gdi': 'dreamcast', '.adf': 'amiga', '.adz': 'amiga', '.dms': 'amiga',
}
_ROUTES = {f'media.{key}.{core}': core for key, system in SYSTEMS.items() for core, _ in system.players}


def media_core(route):
    """The compatibility check also runs in the final launcher."""
    return _ROUTES.get(route)


def _norm(name):
    return re.sub('[^a-z0-9]', '', name.casefold())


_FOLDERS = {_norm(name): key for key, system in SYSTEMS.items()
            for name in (system.name, *system.aliases.split())}


def candidates(paths):
    extensions = {p.suffix.lower()[1:] for p in paths}
    return tuple(key for key, system in SYSTEMS.items() if (len(paths) == 1 or key not in SINGLE_ONLY)
                 and system.eligible(extensions))


def folder_hint(path):
    for parent in path.parents[:4]:
        hint = _FOLDERS.get(_norm(parent.name))
        if hint:
            return hint
    return ''


def signature_hint(path):
    """Positive identification only. Never mount an image or read the whole disc."""
    try:
        with directory(path.parent) as folder, regular(folder.fd, path.name, single=False) as (stream, _):
            data = stream.read(64 << 10)
    except (OSError, ValueError):
        return ''
    for offset in (0, 16, 24):
        sector = data[offset:offset+32]
        if sector.startswith(b'SEGA SEGASATURN'):
            return 'saturn'
        if sector.startswith(b'SEGADISCSYSTEM'):
            return 'segacd'
        if sector.startswith(b'SEGA SEGAKATANA'):
            return 'dreamcast'
    for offset in (16*2048, 16*2352+16, 16*2352+24):
        if data[offset+1:offset+6] == b'CD001' and data[offset+8:offset+19] == b'PLAYSTATION':
            if b'BOOT2' in data or b'SYSTEM.CNF;1' in data and b'PS2DVD' in data:
                return 'ps2'
            return ''  # PS1 and PS2 share the system identifier.
    if data[24:28] == bytes.fromhex('5d1c9ea3'):
        return 'wii'
    if data[28:32] == bytes.fromhex('c2339f3d'):
        return 'gc'
    if data.startswith((b'MV - CPCEMU Disk-File', b'EXTENDED CPC DSK File')):
        return 'cpc'
    if data.startswith((b'WOZ1', b'WOZ2', b'2IMG')):
        return 'appleii'
    return ''


def identify(paths, tracks, *, inspect=True):
    hints = set(filter(None, map(folder_hint, paths)))
    if len(hints) > 1:
        return '', 'The files are in folders for different systems.'
    hint = next(iter(hints), '')
    # Don't inspect opaque compressed images or unrelated computer files.
    for path in paths if inspect else ():
        if path.suffix.lower() == '.cue':
            files = tracks.get(path, ())
            if not files:
                continue
            path = files[0]
        if path.suffix.lower() in {'.iso', '.gcm', '.bin', '.img', '.dsk', '.woz', '.2mg'}:
            positive = signature_hint(path)
            if positive:
                if hint and positive != hint:
                    return '', 'The disc contents and system folder do not agree.'
                hint = positive
    possible = candidates(paths)
    if hint:
        if hint not in possible:
            if hint in SINGLE_ONLY and len(paths) > 1:
                return hint, f'{SYSTEMS[hint].name} supports individual images, but its player cannot open a disc list.'
            return hint, f'No compatible playlist player for this format on {SYSTEMS[hint].name}.'
        return hint, ''
    if not possible:
        return '', 'These file types cannot be opened together by one player.'
    typical = _TYPICAL.get(paths[0].suffix.lower())
    if typical in possible:
        return typical, ''
    return (possible[0] if len(possible) == 1 else ''), ''
