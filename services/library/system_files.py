"""Names only. Model-specific firmware rules for the Library import preview.

Only use the actual player when one is selected. A disc hint for a different
player is conditional and never grants that player or system a launch route.
See docs/gui.md for the source data and the limits of these checks.
"""
from dataclasses import dataclass
from pathlib import Path
import re

from services.emulators.models import DIRECT, RETROARCH, SNES9X, selected_backend, selected_route
from services.file_guard import read
from services.libretro_runtime.core_profiles import profile_for_route
from services.retroarch.archive_runtime import ArchiveRuntime
from services.retroarch.core_identity import canonical_libretro_core_identity
from services.retroarch.discovery import retroarch_installed
from services.retroarch.primary_config_runtime import PrimaryConfigRuntime


@dataclass(frozen=True, slots=True)
class SystemFile:
    name: str
    purpose: str
    condition: str = ''


# Select one matching region. Unknown or multiple regions must not require
# the entire set. Some cores supply an internal BIOS for other file types.
_DISC = {
    'ps1': ('Beetle PSX', {'Japan': 'scph5500.bin', 'USA': 'scph5501.bin', 'Europe': 'scph5502.bin'}),
    'saturn': ('Beetle Saturn', {'Japan': 'sega_101.bin', 'USA': 'mpr-17933.bin', 'Europe': 'mpr-17933.bin'}),
    'segacd': ('Genesis Plus GX', {'Japan': 'bios_CD_J.bin', 'USA': 'bios_CD_U.bin', 'Europe': 'bios_CD_E.bin'}),
    'pcecd': ('Beetle PCE Fast', {'All': 'syscard3.pce'}),
}
_DISC_NAMES = {
    'ps1': ('ps1', 'psx', 'psone', 'playstation', 'sonyplaystation', 'sonypsx', 'sonyps1'),
    'saturn': ('saturn', 'segasaturn'),
    'segacd': ('segacd', 'megacd', 'segamegacd', 'segacdmegacd', 'segamegacdsegacd'),
    'pcecd': ('pcecd', 'pcenginecd', 'turbografxcd', 'turbografx16cd', 'necpcenginecd',
              'necpcenginecdturbografxcd'),
    'ps2': ('ps2', 'playstation2', 'sonyplaystation2'),
    'dolphin': ('gamecube', 'nintendogamecube', 'wii', 'nintendowii'),
    'dreamcast': ('dreamcast', 'segadreamcast'),
}
_DISC_SYSTEM = {name: key for key, names in _DISC_NAMES.items() for name in names}
_DISC_CORES = {
    'mednafen_psx': 'ps1', 'mednafen_psx_hw': 'ps1', 'beetle_psx': 'ps1',
    'beetle_psx_hw': 'ps1', 'mednafen_saturn': 'saturn', 'beetle_saturn': 'saturn',
    'genesis_plus_gx': 'segacd', 'genesis_plus_gx_wide': 'segacd', 'picodrive': 'segacd',
    'mednafen_pce_fast': 'pcecd', 'mednafen_pce': 'pcecd', 'mednafen_supergrafx': 'pcecd',
    'dolphin': 'dolphin', 'pcsx2': 'ps2',
}
_DISC_SUFFIXES = {'.chd', '.iso', '.cue', '.gdi', '.ccd', '.m3u', '.mds', '.pbp', '.toc', '.bin',
                  '.cdi', '.cso', '.zso', '.ciso', '.mdf', '.nrg', '.rvz', '.wbfs', '.gcm', '.wia', '.gcz'}
_REGION = {'UK': 'Europe', 'France': 'Europe', 'Italy': 'Europe', 'Spain': 'Europe',
           'Germany': 'Europe', 'Netherlands': 'Europe', 'Canada': 'USA', 'Australia': 'Europe'}
_REQUIRED = {
    'gearlynx': ('lynxboot.img',), 'mednafen_lynx': ('lynxboot.img',),
    'hatari': ('tos.img',), 'hatari2014': ('tos.img',), 'emux_sms': ('bios.sms',),
    'emux_gb': ('dmg_boot.bin',), 'mednafen_pcfx': ('pcfx.rom',),
    'px68k': ('keropi/iplrom.dat', 'keropi/cgrom.dat'),
    'quasi88': ('quasi88/n88.rom', 'quasi88/n88_0.rom', 'quasi88/disk.rom'),
    'same_cdi': ('same_cdi/bios/cdimono1.zip',),
    'geartowns': ('geartowns/FMT_SYS.ROM', 'geartowns/FMT_DOS.ROM',
                  'geartowns/FMT_FNT.ROM', 'geartowns/FMT_DIC.ROM'),
    'ppsspp': ('PPSSPP/ppge_atlas.zim',),
}
_SETTING = re.compile(r'^\s*([a-zA-Z0-9_]+)\s*=\s*(?:"([^"\r\n]*)"|([^#\s"]+))\s*(?:#.*)?$')


def _key(label):
    return re.sub('[^a-z0-9]', '', label.casefold())


def _disc_type(path, member, system, player):
    if player in _DISC_CORES:
        return _DISC_CORES[player]
    # RVDB associates .cue with Saturn even though many unrelated systems
    # use it. An explicit folder is a better hint, never a routing decision.
    for folder in (Path(member).parent.name, path.parent.name, path.parent.parent.name, system):
        if _key(folder) in _DISC_SYSTEM:
            return _DISC_SYSTEM[_key(folder)]
    return ''


def _disc_files(key, regions, selected):
    if key == 'dolphin':
        return (SystemFile('dolphin-emu/Sys/codehandler.bin', 'Dolphin system data',
                           'Part of the complete Sys folder.' if selected else 'If using Dolphin, check the complete Sys folder.'),)
    if key == 'ps2':
        return (SystemFile('pcsx2/bios/', 'PlayStation 2 BIOS',
                           'For LRPS2, use the BIOS from your console. The filename varies.'),)
    if key not in _DISC:
        return ()
    label, entries = _DISC[key]
    regions = {_REGION.get(region, region) for region in regions}
    uncertain = not regions or not regions.issubset(entries)
    by_name = {}
    for region, name in entries.items():
        if uncertain or region in regions:
            by_name.setdefault(name, []).append(region)
    result = []
    for name, applicable in by_name.items():
        scope = '' if applicable == ['All'] else ' · ' + ' / '.join(applicable)
        condition = '' if selected else f'If using {label}.'
        if len(by_name) > 1:
            condition = (condition + ' Use only the file for the disc’s region.').strip()
        result.append(SystemFile(name, label + ' BIOS' + scope, condition))
    return tuple(result)


def _specific(player, path, member, platform, tags):
    """None allows the selected player's .info file to supply required names."""
    name = Path(member or path)
    suffix = name.suffix.lower()
    if player == 'opera':
        return tuple(SystemFile(file, '3DO BIOS', 'Only one compatible 3DO BIOS is needed.')
                     for file in ('panafz1.bin', 'panafz10.bin', 'panafz10-norsa.bin',
                                  'panafz10e-anvil.bin', 'panafz10e-anvil-norsa.bin',
                                  'panafz1j.bin', 'panafz1j-norsa.bin', 'goldstar.bin', 'sanyotry.bin'))
    if player == 'gearcoleco' and suffix in ('.ddp', '.dsk'):
        return (SystemFile('eos.rom', 'ADAM system software'),
                SystemFile('writer.rom', 'ADAM SmartWriter'))
    if player in ('puae', 'puae2021', 'amiberry'):
        if 'cd32' in _key(platform):
            return (SystemFile('kick40060.CD32', 'Amiga CD32 Kickstart'),
                    SystemFile('kick40060.CD32.ext', 'CD32 extended ROM', 'Needed with a separate Kickstart.'))
        if 'cdtv' in _key(platform):
            return (SystemFile('kick34005.A500', 'CDTV Kickstart'),
                    SystemFile('kick34005.CDTV', 'CDTV extended ROM'))
        return tuple(SystemFile(rom, f'Amiga Kickstart · {model}',
                                f'For {model} mode without the built-in replacement.')
                     for rom, model in (('kick34005.A500', 'A500'), ('kick40068.A1200', 'A1200')))
    if player == 'fmsx':
        names = ('MSX2.ROM', 'MSX2EXT.ROM') if suffix == '.mx2' or _key(platform) == 'msx2' else ('MSX.ROM',)
        return tuple(SystemFile(file, 'fMSX BIOS', 'For the original machine instead of a built-in replacement.')
                     for file in names)
    if player in _REQUIRED:
        return tuple(SystemFile(file, f'{player} system file') for file in _REQUIRED[player])
    if suffix in _DISC_SUFFIXES:
        if player == 'kronos':
            return (SystemFile('kronos/saturn_bios.bin', 'Kronos · Saturn BIOS'),)
        if player and player not in _DISC_CORES:
            return None
        system = _disc_type(path, member, platform, player)
        if system:
            return _disc_files(system, tags.regions, bool(player))
    if suffix == '.fds':
        return (SystemFile('disksys.rom', 'Famicom Disk System BIOS'),)
    if suffix in ('.sfc', '.smc', '.bs', '.st') and player in ('snes9x', 'snes9x_current'):
        if 'Sufami Turbo' in tags.details or re.search(r'\bsufami turbo\b', name.stem, re.I):
            return (SystemFile('STBIOS.bin', 'Sufami Turbo BIOS'),)
        if suffix == '.bs' or 'Satellaview' in tags.details or re.search(r'\b(bs-x|satellaview)\b', name.stem, re.I):
            return (SystemFile('BS-X.bin', 'Satellaview BIOS'),)
    if player == 'bluemsx':
        if suffix not in ('.mx1', '.mx2', '.dsk'):
            return ()
        return tuple(SystemFile(file, 'blueMSX system data', 'For external machine data. Keep the full Machines and Databases folders.')
                     for file in ('Databases/msxromdb.xml', 'Machines/Shared Roms/MSX.rom'))
    # The shipped gpSP includes a replacement even though some .info versions
    # mark the external GBA dump as mandatory.
    if player == 'gpsp':
        return ()
    return None


def _settings(path):
    """Read inert name/value pairs only. No includes, substitutions or commands."""
    try:
        text = read(path, 512 << 10, single=False).decode('utf-8-sig')
    except (OSError, ValueError):
        return None
    values = {}
    for line in text.splitlines():
        match = _SETTING.fullmatch(line)
        if match:
            values[match[1].casefold()] = match[2] or match[3] or ''
    return values


def _folder(value):
    if not value or '\0' in value:
        return None
    if value.startswith('~/'):
        value = str(Path.home() / value[2:])
    path = Path(value)
    return path if path.anchor == '/' and '..' not in path.parts else None


class SystemFiles:
    """One read-only player snapshot per Add games operation."""

    def __init__(self, config):
        self.config = config
        self.installed = retroarch_installed(config)
        self.players = {}
        self.metadata = {}
        self.locations = None

    def _player(self, platform_id, core):
        key = platform_id, core
        if key not in self.players:
            backend = selected_backend(self.config, platform_id, installed=self.installed)
            if backend == DIRECT:
                profile = profile_for_route(selected_route(self.config, platform_id))
                player = profile.core_id
            elif backend == SNES9X:
                player = 'snes9x'
            else:
                player = canonical_libretro_core_identity(core) if core else ''
            self.players[key] = backend, player
        return self.players[key]

    def _locations(self):
        if self.locations is None:
            conf = self.config.get('retroarch', {})
            source = conf.get('primary_config', '')
            candidates = (_folder(source),) if source else PrimaryConfigRuntime.default_config_candidates()
            settings = {}
            base = None
            for path in candidates:
                if path:
                    parsed = _settings(path)
                    if parsed is not None:
                        settings, base = parsed, path.parent
                        break
            system = _folder(settings.get('system_directory'))
            if base and not settings.get('system_directory'):
                system = base / 'system'
            info = _folder(settings.get('libretro_info_path'))
            cores = _folder(conf.get('cores', {}).get('directory'))
            roots = [info, cores, cores.parent / 'info' if cores else None,
                     base / 'info' if base else None, Path('/usr/share/libretro/info')]
            self.locations = system, tuple(dict.fromkeys(p for p in roots if p))
        return self.locations

    def _required(self, player):
        """Never label an optional entry as required, including malformed flags."""
        if player not in self.metadata:
            self.metadata[player] = ()
            if re.fullmatch(r'[a-z0-9_+-]{1,90}', player):
                for directory in self._locations()[1]:
                    data = _settings(directory / f'{player}_libretro.info')
                    if data is None:
                        continue
                    names = (data.get(f'firmware{i}_path', '') for i in range(128)
                             if data.get(f'firmware{i}_opt', '').casefold() == 'false')
                    self.metadata[player] = tuple(SystemFile(name, f'{player} system file')
                                                  for name in dict.fromkeys(names)
                                                  if ArchiveRuntime._member_is_safe(name))
                    break
        return self.metadata[player]

    def for_game(self, game_path, member, platform, platform_id, core, tags):
        backend, player = self._player(platform_id, core)
        files = _specific(player, game_path, member, platform, tags)
        if files is None:
            files = self._required(player) if backend == RETROARCH else ()
        # A host-side system file is not evidence of visibility to the isolated worker.
        directory = self._locations()[0] if files and backend == RETROARCH else None
        return files, directory, backend == DIRECT
