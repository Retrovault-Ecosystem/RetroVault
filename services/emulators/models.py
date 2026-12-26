"""Explicit backend selection and physical-file launch input."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from services.libretro_runtime.core_selection import ResolvedContent

NES = 'platform.nintendo.nes'
DIRECT = 'libretro_direct'
SNES = 'platform.nintendo.snes'
GENESIS = 'platform.sega.genesis'
MASTER_SYSTEM = 'platform.sega.master.system'
GAME_GEAR = 'platform.sega.game.gear'
SG1000 = 'platform.sega.sg1000'
SC3000 = 'platform.sega.sc3000'
NGP = 'libretro.snk.neo.geo.pocket'
NGPC = 'libretro.snk.neo.geo.pocket.color'
NEO_GEO = 'libretro.snk.neo.geo'
GB = 'platform.nintendo.game.boy'
GBC = 'platform.nintendo.game.boy.color'
GBA = 'platform.nintendo.game.boy.advance'
ATARI_2600 = 'platform.atari.2600'
ATARI_5200 = 'platform.atari.5200'
ATARI_7800 = 'platform.atari.7800'
ATARI_XL = 'platform.atari.8.bit.computers'
GX4000 = 'libretro.amstrad.gx4000'
JAGUAR = 'platform.atari.jaguar'
LYNX = 'platform.atari.lynx'
PCE = 'libretro.nec.pc.engine.turbografx.16'
SUPERGRAFX = 'libretro.nec.supergrafx'
WS = 'libretro.bandai.wonderswan'
WSC = 'libretro.bandai.wonderswan.color'
VB = 'libretro.nintendo.virtual.boy'
MARS = 'libretro.sega.32x'
SUPERVISION = 'libretro.other.handhelds.watara.supervision'
ARDUBOY = 'libretro.other.handhelds.arduboy'
CHIP8 = 'libretro.virtual.consoles.chip.8'
WASM4 = 'libretro.virtual.consoles.wasm.4'
UZEBOX = 'libretro.other.consoles.uzebox'
POKEMINI = 'libretro.nintendo.pok.mon.mini'
MEGA_DUCK = 'libretro.other.handhelds.mega.duck'
MY_VISION = 'libretro.other.consoles.my.vision'
GAMETANK = 'libretro.other.consoles.gametank'
NDS = 'platform.nintendo.ds'
N64 = 'platform.nintendo.n64'
PICO8 = 'libretro.virtual.consoles.pico.8'
VECTREX = 'libretro.other.consoles.gce.vectrex'
ZX_SPECTRUM = 'libretro.sinclair.zx.spectrum'
CPC = 'libretro.amstrad.cpc'
MSX = 'libretro.microsoft.msx'
MSX2 = 'libretro.microsoft.msx2'
THOMSON = 'libretro.other.computers.thomson.mo.to'
ZX81 = 'libretro.sinclair.zx81'
TVC = 'libretro.other.computers.videoton.tv.computer'
C64 = 'libretro.commodore.commodore.64'
PSX = 'libretro.sony.playstation'
VIC20 = 'libretro.commodore.vic.20'
PLUS4 = 'libretro.commodore.plus.4'
MICROW8 = 'libretro.virtual.consoles.microw8'
PUZZLESCRIPT = 'libretro.game.engines.puzzlescript'
AMIGA = 'libretro.commodore.amiga'
ATARI_ST = 'platform.atari.st'
DOS = 'libretro.pc.dos'
PET = 'libretro.commodore.pet'
CBM610 = 'libretro.commodore.cbm.ii'
CBM510 = 'libretro.commodore.cbm.5x0'
P2000T = 'libretro.philips.p2000t'
VMU = 'libretro.sega.dreamcast.vmu'
LUTRO = 'libretro.game.engines.lutro'
LOWRES_NX = 'libretro.virtual.consoles.lowres.nx'
TRIAL_PLATFORMS = ((NES, 'NES'), (SNES, 'SNES'))
DIRECT_PLATFORMS = TRIAL_PLATFORMS + (
    (GENESIS, 'Sega Genesis'), (MASTER_SYSTEM, 'Sega Master System'), (GAME_GEAR, 'Sega Game Gear'),
    (SG1000, 'Sega SG-1000'),
    (SC3000, 'Sega SC-3000'),
    (NGP, 'Neo Geo Pocket'), (NGPC, 'Neo Geo Pocket Color'),
    (N64, 'Nintendo 64'),
    (NDS, 'Nintendo DS'),
    (GB, 'Game Boy'), (GBC, 'Game Boy Color'), (GBA, 'Game Boy Advance'),
    (ATARI_2600, 'Atari 2600'), (ATARI_5200, 'Atari 5200'),
    (ATARI_7800, 'Atari 7800'), (LYNX, 'Atari Lynx'),
    (ATARI_XL, 'Atari 8-bit Computers'),
    (GX4000, 'Amstrad GX4000'),
    (CPC, 'Amstrad CPC'),
    (MSX, 'MSX'),
    (MSX2, 'MSX2'),
    (THOMSON, 'Thomson MO5'),
    (TVC, 'Videoton TV-Computer'),
    (C64, 'Commodore 64'),
    (PET, 'Commodore PET'),
    (CBM510, 'CBM-5x0'),
    (P2000T, 'Philips P2000T'),
    (VMU, 'Dreamcast VMU'),
    (LUTRO, 'Lutro'),
    (LOWRES_NX, 'LowRes NX'),
    (CBM610, 'CBM-II'),
    (ATARI_ST, 'Atari ST'),
    (DOS, 'DOS'),
    (AMIGA, 'Commodore Amiga'),
    (PLUS4, 'Commodore Plus/4'),
    (VIC20, 'Commodore VIC-20'),
    (PSX, 'PlayStation · PS-X homebrew'),
    (JAGUAR, 'Atari Jaguar'),
    (PCE, 'PC Engine · TurboGrafx-16'), (SUPERGRAFX, 'SuperGrafx'),
    (WS, 'WonderSwan'), (WSC, 'WonderSwan Color'), (VB, 'Virtual Boy'),
    (MARS, 'Sega 32X'), (SUPERVISION, 'Watara Supervision'),
    (ARDUBOY, 'Arduboy'), (CHIP8, 'CHIP-8'), (WASM4, 'WASM-4'),
    (MICROW8, 'MicroW8'), (PUZZLESCRIPT, 'PuzzleScript'),
    (UZEBOX, 'Uzebox'),
    (POKEMINI, 'Pokémon Mini'),
    (MEGA_DUCK, 'Mega Duck'),
    (MY_VISION, 'My Vision'),
    (GAMETANK, 'GameTank'),
    (PICO8, 'PICO-8'),
    (ZX_SPECTRUM, 'ZX Spectrum'),
    (ZX81, 'ZX81'),
    (VECTREX, 'GCE Vectrex'),
)
RETROARCH = 'retroarch'
SNES9X = 'snes9x'
UNAVAILABLE = 'unavailable'
STANDALONE_NOTICE = ('Snes9x standalone uses its own display, controls and saves. '
                     'Other players’ overlays, filters and cheats are not applied.')
_DIRECT_IDS = frozenset(key for key, _ in DIRECT_PLATFORMS)
_TRIAL_IDS = frozenset(key for key, _ in TRIAL_PLATFORMS)


def preferred_player(config):
    return config.get('emulation', {}).get('preferred_player', DIRECT)


def alternate_backend(config, platform_id, *, installed=None):
    """The actual alternative to managed play, if one exists."""
    if platform_id == SNES:
        backend = config.get('emulation', {}).get('snes_backend', RETROARCH)
        if backend == SNES9X:
            return SNES9X
        if backend != RETROARCH:
            raise ValueError(f'Unsupported SNES backend: {backend}')
    if installed is None:
        from services.retroarch.discovery import retroarch_installed
        installed = retroarch_installed(config)
    return RETROARCH if installed else UNAVAILABLE


def selected_backend(config, platform_id, *, installed=None):
    """Resolve before launch. A failed launch never changes the selected player."""
    emulation = config.get('emulation', {})
    supported = platform_id in (_TRIAL_IDS if emulation.get('desktop_trial') else _DIRECT_IDS)
    if supported:
        if platform_id in emulation.get('libretro_direct_platforms', ()):
            return DIRECT
        if (preferred_player(config) == DIRECT and platform_id not in emulation.get('alternate_platforms', ())
                and not (platform_id == SNES and emulation.get('snes_backend') == SNES9X)):
            return DIRECT
    backend = alternate_backend(config, platform_id, installed=installed)
    if supported and backend == UNAVAILABLE:
        return DIRECT  # Keep the saved alternative dormant until it is installed again.
    return backend


def managed_platforms(config, *, installed=None):
    """Effective choices for Settings and Core Manager, including first-use offers."""
    if installed is None:
        from services.retroarch.discovery import retroarch_installed
        installed = retroarch_installed(config)
    return [key for key, _ in DIRECT_PLATFORMS if selected_backend(config, key, installed=installed) == DIRECT]


def selected_route(config, platform_id):
    """Return the remembered desktop player without changing the active backend."""
    from services.libretro_runtime.core_profiles import route_key

    choices = config.get('emulation', {}).get('libretro_core_choices', {})
    return route_key(platform_id, choices[platform_id]) if platform_id in choices else platform_id


def executable_path(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Configure the Snes9x GTK executable in Settings.')
    expanded = os.path.expanduser(value.strip())
    if '/' in expanded and not Path(expanded).is_absolute():
        raise ValueError('Snes9x executable must be an absolute path or a command on PATH.')
    resolved = shutil.which(expanded)
    if not resolved or not Path(resolved).is_file():
        raise ValueError('Snes9x GTK executable is unavailable or not executable.')
    return str(Path(resolved).absolute())


@dataclass(frozen=True)
class StandaloneRequest:
    game: str
    rom: str
    platform_id: str
    local_file_id: str
    executable: str
    controller_preferences: dict | None = None


@dataclass(frozen=True, slots=True)
class LibraryDirectRequest:
    platform_id: str
    local_file_id: str
    cartridge_path: str
    archive_content: 'ResolvedContent | None' = None
    core_id: str | None = None

    @property
    def route(self) -> str:
        from services.libretro_runtime.core_profiles import core_profile_for, route_key
        if self.core_id is None:
            core_profile_for(self.platform_id)
            return self.platform_id
        return route_key(self.platform_id, self.core_id)


# Experimental request type is separate from persistent backend selection.
from services.libretro_runtime.models import LaunchRequest as DirectLaunchRequest
