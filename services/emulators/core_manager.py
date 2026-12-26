"""Read-only core discovery for regular RetroVault.

Names in the upstream index are searchable hints. An installed RetroArch file,
an admitted desktop build and a completed direct-play check are different facts.
No file in the configured RetroArch folder is loaded or automatically copied.
"""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import stat
from types import MappingProxyType

from config.paths import cache_home
from services import file_guard
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_profiles import core_profile_for, profiles_for, route_key
from services.retroarch.core_identity import canonical_libretro_core_identity
from services.retroarch.core_resolver import core_suffix
from services.retroarch.system_index import CORE_NAMES as INDEX_NAMES, FAMILIES

from .models import (
    JAGUAR,
    GX4000,
    ATARI_XL,
    POKEMINI,
    UZEBOX,
    NGP, NGPC, NEO_GEO,
    SG1000,
    LYNX, ATARI_5200,
    CHIP8, WASM4, ARDUBOY,
    ATARI_2600, ATARI_7800, DIRECT_PLATFORMS, GAME_GEAR, GB, GBA, GBC, GENESIS, MASTER_SYSTEM, NES, SNES,
    MARS, PCE, SUPERGRAFX, SUPERVISION, VB, WS, WSC,
)


@dataclass(frozen=True, slots=True)
class Console:
    name: str
    platform: str
    family: str
    aliases: str

    def score(self, terms: set[str]) -> int:
        """Prefer the exact system to variants that share words with it."""
        name = _words(self.name).split()
        family = _words(self.family).split()
        tokens = set((*family, *name, *_words(self.aliases).split(), *_words(self.platform).split()))
        if not terms:
            return 0
        if not terms <= tokens:
            return 1 if all(any(word.startswith(t) for word in tokens) for t in terms) else 0
        if terms == set(name) or terms == set(name + family):
            return 3
        return 2 if terms <= set(family + name) else 1


@dataclass(frozen=True, slots=True)
class Core:
    identifier: str
    name: str
    consoles: tuple[Console, ...]
    direct: tuple[str, ...]
    search: str


@lru_cache(maxsize=2048)
def _words(text: str) -> str:
    return ' '.join(''.join(c.casefold() if c.isalnum() else ' ' for c in text).split())


def _console_names():
    """Index exact system names before combining console and core keywords."""
    systems = defaultdict(set)
    for platform, label in DIRECT_PLATFORMS:
        systems[_words(label)].add(platform)
    for family, rows in FAMILIES.items():
        for title, _, platform, _, collections, _ in rows:
            labels = [name.partition(' - ')[2] for name in collections if ' - ' in name]
            for name in (*title.split(' · '), title, *collections, *labels):
                if not name:
                    continue
                for label in (name, family + ' ' + name):
                    key = _words(label)
                    if key:
                        systems[key].add(platform)
    return {key: frozenset(platforms) for key, platforms in systems.items()}


_SYSTEM_NAMES = _console_names()

# The public index has mixed-case entries, including DoubleCherryGB.
# Use the same filename identity for search, installation and direct play.
CORE_NAMES = MappingProxyType({key.casefold(): value for key, value in INDEX_NAMES.items()})
if len(CORE_NAMES) != len(INDEX_NAMES):
    raise ValueError('Ambiguous core identifier in the system index')


def display_name(profile) -> str:
    """Several upstream variants report the same library name to the worker."""
    return CORE_NAMES.get(profile.core_id, profile.library_name)


def catalog() -> tuple[Core, ...]:
    """Join the pinned index to reviewed routes by exact ID, never by label."""
    associations = defaultdict(list)
    # Some verified profiles cover a narrower set than the catalog family.
    # For example the compatible system is MO / TO, the direct build is MO5.
    direct_names = dict(DIRECT_PLATFORMS)
    for family, systems in FAMILIES.items():
        for title, _, platform, aliases, collections, cores in systems:
            labels = (aliases, *collections, direct_names.get(platform, ''))
            console = Console(title, platform, family, ' '.join(filter(None, labels)))
            # The pinned database omits Color on SkyEmu. The library itself
            # advertises .gbc and the direct cartridge test exercises Color.
            if platform == GBC and 'skyemu' not in cores:
                cores = (*cores, 'skyemu')
            # MesenCE adds SMS and Game Gear to the upstream Mesen2 list.
            if platform in (MASTER_SYSTEM, GAME_GEAR) and 'mesen2' not in cores:
                cores = (*cores, 'mesen2')
            # PicoDrive exposes separate SG and SC hardware modes.
            if platform in (SG1000, 'platform.sega.sc3000') and 'picodrive' not in cores:
                cores = (*cores, 'picodrive')
            if platform == 'platform.sega.sc3000' and 'bluemsx' not in cores:
                cores = (*cores, 'bluemsx')
            if platform == NEO_GEO and 'fbneo' not in cores:
                cores = (*cores, 'fbneo')
            for identifier in cores:
                associations[identifier.casefold()].append(console)
    direct = defaultdict(list)
    for platform, _ in DIRECT_PLATFORMS:
        for profile in profiles_for(platform):
            if route_key(platform, profile.core_id) not in desktop_catalog.ROUTES:
                raise ValueError('A direct route has no desktop build.')
            if not any(c.platform == platform for c in associations[profile.core_id]):
                raise ValueError('The direct route does not match its console in the catalog.')
            direct[profile.core_id].append(platform)
    entries = []
    for identifier, name in CORE_NAMES.items():
        consoles = tuple(associations[identifier])
        words = [identifier, name]
        for console in consoles:
            words.extend((console.family, console.name, console.aliases, console.platform))
        entries.append(Core(identifier, name, consoles, tuple(direct[identifier]), _words(' '.join(words))))
    return tuple(sorted(entries, key=lambda c: (not c.direct, c.name.casefold(), c.identifier)))


def matches(core: Core, text: str, *, platform: str = '') -> bool:
    query = _words(text)
    if platform:
        # Inside an explicit system filter, match only that system or the
        # core itself. Another associated system cannot grant direct play.
        console = next((c for c in core.consoles if c.platform == platform), None)
        if not console:
            return False
        if not query:
            return True
        words = _words(' '.join((core.identifier, core.name, console.name,
                                 console.family, console.aliases, console.platform)))
        if not all((' ' + term) in (' ' + words) for term in query.split()):
            return False
        systems = _SYSTEM_NAMES.get(query)
        if systems and platform not in systems:
            return (' ' + query + ' ') in (' ' + _words(core.name) + ' ')
        return True
    # "Game Gear" used to find Gearboy by combining its name and Game Boy.
    # A recognized system must be present in this core's compatibility list.
    systems = _SYSTEM_NAMES.get(query)
    if systems and query not in (_words(core.name), _words(core.identifier)):
        return any(c.platform in systems for c in core.consoles)
    # "NES" should not match the middle of "Genesis" or the end of "SNES".
    if not all((' ' + term) in (' ' + core.search) for term in query.split()):
        return False
    return not _outside_name(core, query) or bool(matching_systems(core, text))


def _outside_name(core: Core, query: str) -> set[str]:
    words = ' ' + _words(core.name) + ' ' + _words(core.identifier)
    return {term for term in query.split() if ' ' + term not in words}


def matching_systems(core: Core, text: str) -> tuple[Console, ...]:
    """Resolve a console query separately from a name or a partial core ID.

    The catalog can associate many more systems with a core than our worker
    admits. Searching for e.g. Sega CD must never suggest installing the
    Genesis profile to play discs.
    """
    query = _words(text)
    systems = _SYSTEM_NAMES.get(query)
    if systems:
        return tuple(c for c in core.consoles if c.platform in systems)
    terms = set(query.split())
    if not terms or terms in (set(_words(core.name).split()), set(_words(core.identifier).split())):
        return ()
    # Keep the system qualifier in a mixed search such as "PicoDrive Sega CD".
    # Otherwise the name token rules out all consoles and exposes an unrelated
    # direct cartridge choice for a disc game.
    scores = [(c.score(terms), c) for c in core.consoles]
    if not any(score for score, _ in scores):
        extra = _outside_name(core, query)
        if extra and extra != terms:
            scores = [(c.score(extra), c) for c in core.consoles]
    best = max((n for n, _ in scores), default=0)
    return tuple(c for n, c in scores if n and n == best)


def build_path(platform: str) -> Path:
    """The uninstalled build cache is separate from both players."""
    return _build_path(desktop_catalog.entry(platform).artifact)


def _build_path(pin) -> Path:
    return cache_home() / 'retrovault-core-builds' / pin.sha256 / pin.filename


def available_build(platform: str) -> Path | None:
    """Check for a local candidate without executing or installing it.

    This observation is only for the button. The import transaction hashes
    every byte and checks for concurrent replacements before publishing.
    """
    pin = desktop_catalog.entry(platform).artifact
    path = _build_path(pin)
    try:
        with file_guard.directory(path.parent) as folder:
            directory = os.fstat(folder.fd)
            file = folder.info(path.name)
            if (directory.st_uid == os.geteuid() and not directory.st_mode & 0o077
                    and file and stat.S_ISREG(file.st_mode) and file.st_nlink == 1
                    and file.st_uid == os.geteuid() and not file.st_mode & 0o022
                    and file.st_size == pin.size):
                return path
    except (OSError, ValueError):
        pass
    return None


@dataclass(frozen=True, slots=True)
class FolderScan:
    files: dict[str, tuple[Path, ...]]
    problem: str = ''

    def paths_for(self, core: Core) -> tuple[Path, ...]:
        return self.files.get(core.identifier.casefold(), ())


def retroarch_files(directory: str, *, canceled=lambda: False) -> FolderScan:
    """One bounded pass over the configured folder, with no native inspection.

    A scan that stops early never publishes a partial list. Never follow a
    directory link or turn a missing preference into a current-directory scan.
    """
    if not isinstance(directory, str) or not directory.strip():
        return FolderScan({}, 'No RetroArch core folder selected.')
    suffix = core_suffix()
    by_id = defaultdict(list)

    def reject(error):
        raise error

    try:
        root = Path(directory.strip()).expanduser()
        if not root.is_absolute() or root == Path(root.anchor) or not stat.S_ISDIR(root.lstat().st_mode):
            return FolderScan({}, 'Choose a local RetroArch core folder in Settings.')
        remaining = 20000
        for base, folders, files in os.walk(root, onerror=reject, followlinks=False):
            remaining -= len(folders) + len(files)
            if remaining < 0:
                return FolderScan({}, 'That folder is too large. Select just the RetroArch cores folder.')
            for item in files:
                if canceled():
                    raise InterruptedError
                if not item.lower().endswith('_libretro' + suffix):
                    continue
                candidate = Path(base) / item
                details = candidate.lstat()
                if stat.S_ISREG(details.st_mode) and details.st_size and os.access(candidate, os.R_OK):
                    by_id[canonical_libretro_core_identity(item)].append(candidate)
    except InterruptedError:
        raise
    except (OSError, ValueError, RuntimeError):
        return FolderScan({}, 'Could not read the complete RetroArch core folder. Check the path in Settings.')
    return FolderScan({key: tuple(sorted(paths)) for key, paths in by_id.items()})


def player_files(directory: str, *, canceled=lambda: False, executable='') -> FolderScan:
    """Include on-demand files without writing to or changing the user's folder."""
    from services.retroarch import core_download
    from services.retroarch.core_resolver import CoreResolver

    scan = retroarch_files(directory, canceled=canceled)
    files = dict(scan.files)
    resolver = CoreResolver({'retroarch': {'executable': executable, 'cores': {'directory': directory}}})
    for identity in ('fbneo', 'mame'):
        if canceled():
            raise InterruptedError('Core inspection was canceled.')
        result = resolver.flatpak_arcade(identity)
        if result is not None:
            files.pop(identity, None)
            if result.path:
                files[identity] = (Path(result.path),)
    for core, paths in retroarch_files(str(core_download.directory()), canceled=canceled).files.items():
        if core not in files:
            files[core] = paths
    return FolderScan(files, scan.problem)


# A successful diagnostic is scoped to the exact desktop template, including
# the binary, effective options and hardware mode. Installing another binary
# or recognizing another extension cannot add a qualification record.
VERIFIED_TEMPLATES = MappingProxyType({
    'libretro.virtual.consoles.lowres.nx': '2bb5177904b56e05a598869219b8089f94c442ee4d508e4d5b961e4d0dd41ab2',
    'libretro.game.engines.lutro': '1bb2f068537832bf6f7f17fddbaca489ff844b2b5c5fdfbfc98ec3e49826adb1',
    'libretro.sega.dreamcast.vmu': '8788b206c460dcb8b233230ce7d718dd958a9dc6bd7820214b31788e48e42463',
    'platform.nintendo.nes@fixnes': '018d6b1882ebfb6f26a674954c9c6c34ddda2d3024f69fa0108b2efa1c679065',
    'platform.nintendo.game.boy.color@fixgb': '0d9f049dba338e6df4b1113a9e79db0d65f147a046c3505d8fbef97da4d18656',
    'platform.nintendo.game.boy@fixgb': '1eb636fa4586bc188d66b2f4d0d61977ab6490bc3b6bf5589f393cfb01f092d2',
    'libretro.philips.p2000t': '5629035be70e381846d52d3b449e1863754868b1a19f654993f8b144be2c91d3',
    'libretro.commodore.cbm.5x0': 'a895baf2ec8a4533275dac03750f96fae692b33f234aba95b5b1c14da47fdf51',
    'libretro.commodore.cbm.ii': 'b2d653a97e91fc359ff9397b1f35b167c2d67d6998dded6893a7585d0feab2c2',
    'platform.nintendo.game.boy@emux_gb': '6b3fcc01c8f0c8f3d088bbf31e7e81e8b6e9aba9d244501a79e0da78b7b967df',
    'platform.nintendo.nes@emux_nes': 'd7f06401a14b801da8eabd5b9996835437b932ba4ee52afc95ebcc7fb886014b',
    'libretro.virtual.consoles.chip.8@emux_chip8': '1efc6374de6b353a05e249628f915d1a618c73ccd7705c613c3cd6b0505f2af0',
    'platform.sega.master.system@emux_sms': '04bc2173c439c1a56ed9671265eb4e5fb50fdf67f61e649cc2141b731c1dd763',
    'libretro.microsoft.msx@fmsx': '3e033b343442186d12d8d383e97c5f4338344426a57fc5786492a55d39af0baf',
    'platform.atari.lynx@gearlynx': 'f9e6a6b83d465847bd16e0dfd36d1c74ddd280d05072984291170f6c9e6ea9d3',
    'libretro.bandai.wonderswan.color@mesen2': '0dd8f614c417e83195c36f70967383b244d00fdc422b0efd62bc7ddf61f6b218',
    'libretro.bandai.wonderswan@mesen2': '76136996b21c7baf7039826b3d72e07d368a268d1373b7c225c34740b52000d5',
    'libretro.nec.pc.engine.turbografx.16@mesen2': '519960115f6b8f64e281b0216f78e4c1cf0379b9f71dfc5a56e3074ea99c1170',
    'libretro.nec.supergrafx@mesen2': '57b5e15c0c8bc2ac5095e5a5c03c6f6fb4896c2254c3506403fb2ca07040caf8',
    'platform.nintendo.game.boy.advance@mesen2': 'a241854519c92ae10588e2cfabf09f8ec3c42459ceaedc9cab9491c1debd48fc',
    'platform.nintendo.game.boy.color@mesen2': '77e8e8eec476fac3d026b07ef0fe7b86ecc75611947c2ef5eb3752f21d6c181f',
    'platform.nintendo.game.boy@mesen2': 'c79fa1d7f6e737ba4b1b393f88f88828e5c1706fa856463d9e81f23cfc3a5e53',
    'platform.nintendo.nes@mesen2': '1b9fcd7aac73ef1facfb69e1daaef12fd81f9edd157f81c87e70e0480dc3cfd2',
    'platform.nintendo.snes@mesen2': 'cceb55f13f3f7b57bb8a658ae7785390170ec8da15779a71c36389cefb502156',
    'platform.sega.game.gear@mesen2': '82e53af37cf73a8a579966c410cbce77b9f1ebf4510b9d643ace5fb38341336c',
    'platform.sega.master.system@mesen2': 'afc5d749a97161da97f14a59510158ec3611f771325d4bffeb317ca97304e63b',
    'platform.atari.st@hatari': '3753fe44302a72cd9176ef17af8918510d7d8d3dc4eabf43c69bf15bc072de9d',
    'libretro.commodore.pet': '305f9554f8bac0b7ee9ab34d8476e04c2549dc563434510f4c52d471608ba270',
    'libretro.pc.dos@dosbox': '318355e8ad9aeb2ab70821c2de39503f79e409a2d6ffb812b2c31ea6659ab5d1',
    'platform.atari.st@hatari2014': 'eeb33d9f7a79de6125ad57b8455321b9207c5f356b018c1220fb36a1738b2742',
    'libretro.commodore.commodore.64@vice_x64dtv': 'dd0a05c068d9586b225b46e7f77108d17d3a918a3504bf7ad54bc9182d64addc',
    'libretro.commodore.amiga@puae2021': 'aece2db9ba2c30415616bc7a1593f6cc0ab73a9b4b73295a2d809edd99902f66',
    'libretro.pc.dos': 'ebb8df47b242c4640f5d97efd682e0cf31a5c8d70489f226aa4f7283c7cd417b',
    'platform.atari.st': '36461bd386d64c8d650ef9e2bb6aa898ceb0b5bf7958da6cbd7940db85585dfd',
    'platform.nintendo.ds@desmume2015': 'd510c483b56688b85745a9681611cb61b1110f1802a0af20e16c461204c930cb',
    'libretro.commodore.amiga': 'a225dd082531e90393e225ea5dd046e9ffa6cf1e5fbcdafc0b812fd95df3b847',
    'platform.sega.sc3000@picodrive': 'a0e8da01da9b31468ebb71d394648bd1cd0337df05d6ac6b570b42a87b6eb14f',
    'platform.sega.sg1000@picodrive': 'aff9ff86b80b7e54a2f95e1e75a4b58ee5129ecc8432f0524295b5fdec3aa5ae',
    'libretro.game.engines.puzzlescript': '9412a8c2394cae9a2998bd65131b6850d00865f68ad340d98afea1098f552233',
    'platform.nintendo.n64@mupen64plus_next': 'b9d0e89091cf7609fe6dba302036180ad488ab685286237f2396f104db834347',
    'platform.nintendo.ds@desmume': 'd514cd3fbc106efcc8854e21481aa9082e20029e4cb7368c222f82b70364fafc',
    'platform.atari.lynx@holani': '6b63583ddfd037630f63238804de485298eb60326089acfe74ddf78a6e6ab06b',
    'platform.atari.5200@atari800': 'e882184c9da4b4797167aeb15d91c48f4d70d548b978ff79e771b2adb7567fcd',
    'libretro.virtual.consoles.microw8': 'f202e7981ca4ed4f1adb6e5fa6102bc335fe9941ecabb85dbda062a8b035b185',
    'libretro.commodore.plus.4': '86ac01d6bda04d5ccc7bad510bc14a63de833ec29b00d41fb3e2e51801f43408',
    'libretro.commodore.vic.20': '1c748c06d61d5a0b23d555b1674f770f2b9f9ecd39c755c59810ac97003c386a',
    'platform.nintendo.snes@higan_sfc': '9a4a8cacd5f5050b492c09b18fbbbdb9401efe7f021c64594ffa28b752a6e4a3',
    'platform.nintendo.snes@nside_sfc_balanced': '37be33113195377ba0f056b68a252e2bac4f728afc2b8f761bd4755d0915a936',
    'libretro.sony.playstation': 'f6ac5114dedb66797498586917d96598d5a2ed38bbf135be6520738d9700281b',
    'libretro.commodore.commodore.64@vice_x128': 'e1e84e8f1e6d5608add2bf2dc2f9dc520732cfa16536f9f52d0ca352c9b95bf5',
    'libretro.commodore.commodore.64@vice_x64sc': '7c81d49a84106a20d09673ae755eedc5a98d60110f6c5ec909da6596a5a42aaa',
    'libretro.commodore.commodore.64@vice_xscpu64': '7bb48e115e89f68363911d8f78c3e7e4ab2cb796230289e076361356d7322f49',
    'libretro.commodore.commodore.64': '245f8135adffc86163c4c6653d235382928149abe1d2db3fda273a957a3cb07f',
    'platform.atari.lynx@mednafen_lynx': 'da4dc9c863b68e86723c47f3eea8008c61eefebb16809005076f0aea35c067ba',
    'libretro.nec.pc.engine.turbografx.16@mednafen_supergrafx': '405b854a2b300b3f6f9357e97498759e7751e7fa131a7239b6d9c79e40e95b4d',
    'libretro.other.computers.videoton.tv.computer': 'a811f04965695373ff27857a40f56639e408891c646770aaf0bb93cdfd7c18e5',
    'libretro.sinclair.zx81': 'ddeab034b080fcda97e885d149a171a35cfd84351c38b00b0273d8e88866520e',
    'libretro.other.computers.thomson.mo.to': 'af43cb97a89258fd932346ee38f573b3569f500b5e18d6b1079d1573ef9569d5',
    'platform.sega.sc3000': 'ea77df755aea1f93e7763030a22af29fbf1922650ded8d6534ea8546c113d8f3',
    'platform.sega.sg1000@bluemsx': '015f16935133a0b3cda39ea067306059a12460a1a1ce57ca8eae3c9b3ec1c7a2',
    'libretro.microsoft.msx': '24cd3f2ffc0ad6faaf2d186eb7977213703d91165e98f45caa60e47bad810e7b',
    'libretro.microsoft.msx2': 'e01d7b498765a13243c4213b91d31b792f9d7cda6d733ad89f792012b77150e8',
    'libretro.amstrad.cpc': 'ba4a04d6769fbbb68ea45e6eb3d1b0e0f9f750042564380d2cb280fad5001133',
    'libretro.sinclair.zx.spectrum': 'e8e236af829b660d855b3551cf8cc084478ef36d88f5297124580f2555c0c7f7',
    'libretro.other.consoles.gce.vectrex': '39e868421af98bd665fdebf8033090c65ad5ac9bd2e54e35994fc585632e5a8d',
    'platform.sega.sg1000@jgenesis': 'bd1fbe7914ccaed1ada215c86eef6e249d185006a5c119b74f6164165c4ef2f6',
    'libretro.virtual.consoles.pico.8': 'cb21687b7ac98c8ec827d81a82c8fa217bc8809cbc7d245e963031086973fee1',
    'platform.nintendo.game.boy.color@boytacean': '2e9cdd5495723fff6878eebde806a2ec91df3578915cf4d2273623e958dcfc19',
    'platform.nintendo.game.boy@boytacean': '8e32c882c6ce969459ff1bbc492a2832cce6599ec0abb6c3b4ab259947c6377e',
    'platform.nintendo.nes@rustynes': '896c5d2152457d686fb9a6e218f15254cfc4d89c9f9da55e89f262d68c12a251',
    'platform.nintendo.game.boy.color@irogb': '86ab0e49a37ab4e58e6137d0230622810fe5a7d0fc538991c2a7a81949f0c9f6',
    'platform.nintendo.game.boy@irogb': '2140304b5c2226e0f962c830b57cf156ff6963b6774a80a06ef467790f455ce6',
    'platform.nintendo.snes@bsnes-jg': 'ecb37a5bab144c2ff737f3dac2d9a2d536ab45e4df08b723aed31043118a787d',
    'platform.nintendo.game.boy.color@jgenesis': '4369c90a1538bc28cb7042fb3822cb2a31df818701a2e501eaed91f224b0048c',
    'platform.nintendo.game.boy@jgenesis': 'cd0348e3b1240e77196641bed518de457bc37807c0d0c350ea5b884c39176b01',
    'platform.nintendo.nes@jgenesis': '82e58db4f728089bbf84a0a8117f68cbc1ba343a792bb04a4c52e124924d2a47',
    'platform.nintendo.snes@jgenesis': '9e32524a9483a7cd39a0a16fd2fbc1925fc5c3da6ab528f10bc26adfd0d180e6',
    'platform.sega.game.gear@jgenesis': 'c2c5000f89ddf7a6f33b49b10de3d755371060b3270cd60924474bf680adc34b',
    'platform.sega.genesis@jgenesis': 'c40457f834797dc455a701434335237b9feaef1639977221b98e5b2274267241',
    'platform.sega.master.system@jgenesis': '4be7b5a6e44a5bf8713a5b9eb0dc70b7b5c9b0f41e85ce84f5c4b97a1537d6ac',
    'platform.nintendo.ds@noods': 'b5eb2a04540231d0e1b80240b51cd7b30748ede112e2cfad5ba897e7032c8d69',
    'platform.nintendo.game.boy.color@doublecherrygb': 'b1eba20a2e37a490e7fc5a838625126ca7ced4f9d4b7af93cfcd8bed2c3d70b5',
    'platform.nintendo.game.boy@doublecherrygb': 'cd66dc2ae2c5801e1389dc91163a5620fadc82de0ef7cc51a3335fade90d3049',
    'platform.nintendo.game.boy.color@mesen-s': '92fca86a50a654af37ee431bbb690602307a8b9040e320bdd3d1ad4cecdee80c',
    'platform.nintendo.game.boy.color@mgba': '77b00c0da7988224291ddf6a7fafee8e83014e278a2986be6324ad2ca2dcd4e9',
    'platform.nintendo.game.boy@mesen-s': '265247fe980bf104250e096484aee39e2f20d2cb3788e7cbbc318585bcd846c7',
    'platform.nintendo.game.boy@mgba': 'a495a6cb9ec7208d07f3e83bb096a852c8828724f5b87587695e4cff2558f0c0',
    'platform.nintendo.n64': 'db71079c0b95f269cdaeb3282eb56ef0c3e071d1d3e6bacd0649d501a787dda9',
    'platform.nintendo.game.boy.advance@skyemu': '698076e964fef852ba2c114279ddb92b20f24b391487326efb55d01ed79f3b59',
    'platform.nintendo.game.boy.color@skyemu': '3d91fa241869165020a7eb52aa51e9d0e19e76a8f8b042721d0a57f9be95fd0c',
    'platform.nintendo.game.boy@skyemu': 'd0005819edfe03c461096c42c43a0ff4c99f116d6c5f4f629b1dc78d47c24937',
    'platform.atari.2600@tia': 'bd9264e67c1da2e67f5cd18c4b35c243e9ad07496440c16e9d1fdc66a17e570f',
    'platform.nintendo.game.boy.advance@meteor': '0981bc05911b63aeb0b756740a67366401383dd1b38b951bbd1bfec9e04f33ca',
    'platform.nintendo.ds': '03ed047be98f9e7df6e264bf33b885f97733a146aca865879d6e627fa53a258d',
    'libretro.other.consoles.gametank': '60fd91d3e254adafffc5741300f349d501383fd08ac7e364505d1a7e0c116d7e',
    'libretro.other.handhelds.arduboy@ardens': '0d4c88e92dd90a88f7fe53b039c569bc6326e965ebade06d2da22ecb52ac8c6d',
    'platform.atari.2600@stella2023': 'f530c1c86df861607a7be554f77e023b0316c0f7739d1516cc4a4cb5102ad902',
    'platform.nintendo.snes@bsnes': 'cf754d04e03a9ddbc53b674d58be5964efa5a3ffeba2726082d7c0d96c2e49fa',
    'platform.nintendo.snes@bsnes_hd_beta': '5e75baad7a67ab910be53ca6f5295464929a4232469212055dd452dbf76b6d60',
    'libretro.snk.neo.geo.pocket.color@race': '8e1e724019e096376eb44a38e82f329dcd1654e7b951b3e2d3b49ab1cf33abdb',
    'libretro.snk.neo.geo.pocket@race': '2e50345b58ad9b49eb67dfe297313b844a8ef8c34e206fc96c2611a42a5ee733',
    'platform.nintendo.game.boy.advance@gpsp': 'f4cfa0f75d88331599458337d589a66af62cb04641651869d8881132657afc68',
    'platform.nintendo.game.boy.color@tgbdual': '2fcd555e3705bd9f34789a8aa039de802964aff993a48c76af6a963a083312aa',
    'platform.nintendo.game.boy@tgbdual': '464bf8c6084f9e5968b8c84cbbb912d186ba72ad3adef617306f6c7e8b2b1d68',
    'platform.nintendo.snes@bsnes2014_accuracy': '7ab3d98456ea63c830e9ca68c114d5e0759cb549148f6ed2b14bddae2583b45f',
    'platform.nintendo.snes@bsnes2014_balanced': '93da32aa176996b03caed635cf28c16ac81ed55ffb3d2c853c803b9eb20ba192',
    'platform.nintendo.snes@bsnes2014_performance': 'e55eaa35c7ce24a7357167c1a3f206089eba2a45f4e90fee89fa4734d87edbae',
    'platform.nintendo.snes@bsnes_cplusplus98': '83abe7bbc034fbf2b353f2c28e46879be0c991c54f53b7300efcde36698d7413',
    'platform.nintendo.snes@bsnes_mercury_accuracy': '77d34a3a339d6e39cce61366e85afb70213b5da62a3546af2ac8587f4c605abd',
    'platform.nintendo.snes@bsnes_mercury_balanced': '1d05feefde1c49dedd495d67347c99fa5556b32a34e4ffe5b429749e1ba47ef5',
    'platform.nintendo.snes@bsnes_mercury_performance': 'a1dcd0dac7995f82008784b8c372720588eb8f7c22f23e7d3342e9a6875542ce',
    'platform.sega.game.gear@blastem': '6640121551dd2aca2eaacf9ca307a127e3974efb8e35437894029e7bad7d0ff8',
    'platform.sega.genesis@blastem': '07deed134d77cd43ae248734ad2938324fddf46f2ebaae3686d2f34c4a550cdd',
    'platform.sega.master.system@blastem': '77a06707d01bc72a6c42c04cee5535f90e96abaeb9f1c1a5f286fb8d78140ae3',
    'platform.sega.sg1000@blastem': 'a02eb1a43c218e4fe0aa245ea3536b95e0766c3ed9ab980f45d4a3754a75e764',
    'platform.nintendo.nes@bnes': 'fe9fd3e17c43f75d4473e2da0d46d4b8383740b9686c6434c2865c845b51630f',
    'platform.nintendo.snes@mednafen_snes': '319def73f2a8bc7909a048ea925d1367373f8024eccc9ecf54c7f9a69d1ab72b',
    'platform.nintendo.snes@snes9x2005_plus': '655a4b9fc67c65f9cb6031cec07eec57ada965c4b6aaf2aa04907154afc163ab',
    'libretro.other.consoles.my.vision': '16ca5da7f6ba77f762bfeb785b96d3abdcaf2cb1397c51ec144073dfe7d344f4',
    'libretro.other.handhelds.mega.duck': '5d325ab2a2fb81c92b2a356f12e67c3451fd431cb4d40cf11893f80ced0ed2c2',
    'platform.atari.2600@stella': '9ce93df909401ec05c38bc9e304436e203090400d2f68d1979fb9d72fdfdcd7c',
    'platform.sega.genesis@clownmdemu': '3b4c6de26f4cd4ae18e3c31c3b3dd400659ed7b4c3cb1fc30bbe2158fe35419c',
    'platform.nintendo.game.boy.advance@vba_next': '0ee32308c6cc42521da0bb6858bc1ab7a0a86e54e250fc8f73830e66e22d8161',
    'platform.nintendo.game.boy.advance@vbam': 'c9025dff2ddb68328771ba57092e1c80cf16f24c8bde8a9e51e9a091054c5ea2',
    'platform.nintendo.game.boy.color@sameboy': '7c8d996f0b5fb293eae0846055e73df4b1f085cd4d296cb2bfb0cf652b07900c',
    'platform.nintendo.game.boy.color@vbam': 'a2801cdd0f2e19ac41b8047df793278313793cbb6fde9015b9db98f56e8521ab',
    'platform.nintendo.game.boy@sameboy': '964472ffb3f9f9bcd49f35061a139a0b0bff8c9df5a2d74d4a0db268f5ffb128',
    'platform.nintendo.game.boy@vbam': 'c119a235c17783143fdd154ba732dd3f5e5a8641a54ced8cb06259f59c625580',
    'platform.nintendo.nes@mesen': '94f363116f8809650cf1f8a3805e28046b6321152e64918b9dffe813ff2741c1',
    'platform.nintendo.snes@chimerasnes': '6d486e8bbde2c0011d830ebfe68363c96c2a846affc3e6d1293aeaa0803d0f3a',
    'platform.nintendo.snes@mesen-s': 'ce744512eede698bad710cc09587611cbe86f854daf72e25f3af55e7ff44f49b',
    'platform.nintendo.snes@snes9x2002': 'c7376759330938759e2fdf9e00077c5f7a87c1ddb560e886cc23a565fd69c735',
    'libretro.nec.pc.engine.turbografx.16@geargrafx': '21f39038507db7d8f03cbf34dd1ab945790e43cb56a6a80a6805d35f6eea906e',
    'libretro.nec.pc.engine.turbografx.16@mednafen_pce': '812384051a487ed748042cde5157245f732d19e4759fabcc5b54dd184194dfa0',
    'libretro.nec.supergrafx@geargrafx': 'e95f2cb0b26ea2821be14e951f032e0074cd50a7b6d9604cdda6701a5dd1fc96',
    'libretro.nec.supergrafx@mednafen_pce': 'e5e7aeb2afa57cb988fe4c3f268ca3163f632e12d7d69f430aaf01f13facbf46',
    'platform.nintendo.game.boy.advance@mednafen_gba': '4214026788ebc30bb98bc857024d4ab65883b6268104d565b3b974f585854dfb',
    'platform.nintendo.game.boy.color@gearboy': 'f52905784a7796df047c87a333c05b90a8fd41f2b9c61d5c3bc7530eb7a167af',
    'platform.nintendo.game.boy@gearboy': '6babece2ac86da611e731b053d94596200c7bc11a5be7a3ead1e24657e6eb000',
    'platform.nintendo.nes@nestopia': '26540fb353944c46c461b32d2f6528b5b12c865b053dd64471f467b030737b22',
    'platform.nintendo.nes@quicknes': '14f0ea1de35212ead14ebcf96c5bc97757e31c1abd45a3d153f48d23fc70ad72',
    'platform.nintendo.snes@mednafen_supafaust': '66b88cb6403f7b25796823c5fe70aaa4ae03e210e1140dfd0db7dbedf7115041',
    'platform.nintendo.snes@snes9x2005': 'b4e2441739a284a091dc5ec6c1e09254e44ef3aa4ad40fa750d5e8eb6a630544',
    'platform.nintendo.snes@snes9x2010': '5ec2faee1c23c5de395deeee4b1475284cbfa38077db640ca457c175c52b8335',
    'platform.sega.game.gear@genesis_plus_gx_wide': '03b478fb48000f3723d5ac4fc9a9768597614a963262b6e22049dde07af52014',
    'platform.sega.game.gear@smsplus': 'f6ca5806b0840560a1c9549e2eb671312d2c1eeeb7c4c0ccdff6a24df556bdfe',
    'platform.sega.genesis@genesis_plus_gx_wide': '8b1b3e61dcd9737ec4b6d2932679ec944acfaa95d1f3985acc2dd5f0f06f7093',
    'platform.sega.master.system@genesis_plus_gx_wide': 'd96f52acf538c8cf1f282611926bd50321e4e643af9e484e559b4b73155f2721',
    'platform.sega.master.system@smsplus': '14fd10f542f689b798db0efe4004641fcbfa7779dae838fc4633777370b706eb',
    'platform.sega.sg1000@genesis_plus_gx_wide': 'e4d750787f53b4b3223cd5b5d9232e6bf9eff9d6e5ba2a09fe1b4335539d2071',
    'platform.sega.game.gear@gearsystem': '2aa429c7911d5de9793212806185ffa73b15f4b881526bc908fb71889d0631d7',
    'platform.sega.game.gear@picodrive': 'd9a860179321765b67c7674bb7526901cd981813f837b89bf04eb3e7aff1048b',
    'platform.sega.genesis@picodrive': '5dac9e2b430f91689ae41f946a8196a9e93d15d2fdc4bae701d1d89120afc832',
    'platform.sega.master.system@gearsystem': 'b862acb15f08a269b7a806e3a6118825815857f050fabcf6bf0920a45eea9cf9',
    'platform.sega.master.system@picodrive': '3860825e181a78b2b7d345cb5da0fc1436ff553ec53dea277f873aae4689d218',
    'platform.sega.sg1000@genesis_plus_gx': '80385ba5f14c82bf441bc6bb683430ab34e3d2f5075f03120749ea2b2174cc41',
    JAGUAR: '3878a7419f643d2bb36e4149a8febee7de29ff61ee69e716805def302ab138d0',
    GX4000: '3939b20c7b4338fe2a6dc4902f3ee86388d1c21127fdd30f8029c38d06000184',
    ATARI_XL: 'f72f65726d27a9f3a8e629b1862ac9903ab13de7583b7fafdb014a7f70bb5b73',
    POKEMINI: 'd26f6671b78dc3b15f14c12a6c80d798e02a0cfb3e917e861a8a9f89554069ba',
    UZEBOX: '5b21eb50baf47dce778ad511e523283ade0bd2a8dfece515a157bf5c55c4a46b',
    NGP: 'ec2123ebfaf55751393f8536acf8204a79f4c69dc519f9cc2054a44eac8193d9',
    NGPC: '6be1925c09828425dc21abf0eae37c1ed52588d33f1ea45dea158a15c1b65a87',
    SG1000: '8437e673d45e342219e054a635e361f1b0efcbdaceb525e78c30483d3f45e045',
    LYNX: '5348731575f8f1974996921986cb75938db154c3de18e7f56e17c075769dbdb3',
    ATARI_5200: '767aa523aa7316b168380dcba603520bb5ee3f0ec5f611af0a0fb1b379847415',
    CHIP8: 'c86be078a4102984bf157314c0644a27488d4229bac89e1a168bbfd1e0efc63f',
    WASM4: '4828e8ca51838cadf5e5fa626e7ef4b0897e3999690d00fa14b60a7cbca19955',
    ARDUBOY: '6cfbf67d431523bc435e36e34f87538d747de76613eb705a4a93b250f635ce95',
    NES: '22fc189cdf877f4526def393138067186931ddf20aca1a9d4c5948927bd5ffe2',
    SNES: 'ba4a21d55d77222e5077ab5d9cd9867cee07b68e93c7b20a05ccabc1f13a5575',
    GENESIS: '5c7f93e4951183ac4acf9086dc239c4d8966aa1760ca98633bec73b83dda8532',
    MASTER_SYSTEM: '1038b9f4bb8b2fcf139fa2e2deddd240a964fe26f08e473852de84425ebd3dc2',
    GAME_GEAR: '290845bbb5eb4e14b31859a7a7f318c7ac1cf9620a192fc8090e7601bb434fb4',
    GB: 'a01ce561f188d29f9535885341667b6021970f2bb51dddc778f29ee5cbc1266e',
    GBC: '9716ce85f90ff1d3f176c323a809392e002e60406af54a58f6bb31253f7a8022',
    GBA: 'bd840c7238daf8df904b326da6b6ecf755302dc1b5f9167e5951c3fafa22bdf4',
    ATARI_2600: '73499e79a6fd02891226e5ea088c20dfca4adf01d92ffd599954a51e4b43c5cd',
    ATARI_7800: '3e00263b12ebb358da96222a4669801430d839ce2fb291fc6edec669a3899a21',
    PCE: '543e69e9608755e4b0cb7eac1daa4cdd6a77a107c2b195073721675b8bbabab7',
    SUPERGRAFX: '4723c7d4a6fb1801b218af64c6f19f9693ac2eb05e572a69b9337c4c47956d07',
    WS: '16a58745df1d78ad3a1af65359440d2fe0dfe52c57b771d781144117f302dd9c',
    WSC: 'c55b43b4d0eba4c905e0dc2936361fb73be3e6837f11585320d5ce53ce84530b',
    VB: '9bb541745150912b568b629b6b1546b2e5a55470bf65f35aa56edc303c07d2e0',
    MARS: 'f9f477b5290d87da4afcb61ad8231dd71bfe10c4ad4657671d1478a2ffd1d0ff',
    SUPERVISION: '9a149f6d29304ff351291ad565b7649a449eb9321e641c7772eb37cc14efaf13',
})


def verified_for_direct_play(platform: str) -> bool:
    expected = VERIFIED_TEMPLATES.get(platform)
    return expected is not None and desktop_catalog.template_digest(platform) == expected


# Positive evidence only. The exact registered pairing reopened a battery
# save before loading a state. Other diagnostics verified state capture and
# restoration without claiming an in-game save. See core-expansion/check.py.
VERIFIED_PERSISTENCE = frozenset({
    'libretro.bandai.wonderswan',
    'libretro.bandai.wonderswan.color', 'libretro.bandai.wonderswan.color@mesen2',
    'libretro.bandai.wonderswan@mesen2',
    'libretro.nec.pc.engine.turbografx.16', 'libretro.nec.pc.engine.turbografx.16@geargrafx',
    'libretro.nec.pc.engine.turbografx.16@mednafen_pce',
    'libretro.nec.pc.engine.turbografx.16@mednafen_supergrafx',
    'libretro.nec.pc.engine.turbografx.16@mesen2',
    'libretro.nec.supergrafx', 'libretro.nec.supergrafx@geargrafx',
    'libretro.nec.supergrafx@mednafen_pce', 'libretro.nec.supergrafx@mesen2',
    'libretro.nintendo.pok.mon.mini',
    'libretro.nintendo.virtual.boy',
    'libretro.other.consoles.gametank',
    'libretro.other.consoles.uzebox',
    'libretro.other.handhelds.arduboy', 'libretro.other.handhelds.arduboy@ardens',
    'libretro.sega.32x',
    'libretro.snk.neo.geo.pocket',
    'libretro.snk.neo.geo.pocket.color', 'libretro.snk.neo.geo.pocket.color@race',
    'libretro.snk.neo.geo.pocket@race',
    'libretro.sony.playstation',
    'libretro.virtual.consoles.chip.8',
    'libretro.virtual.consoles.lowres.nx',
    'libretro.virtual.consoles.pico.8',
    'libretro.virtual.consoles.wasm.4',
    'platform.atari.jaguar',
    'platform.nintendo.ds', 'platform.nintendo.ds@desmume', 'platform.nintendo.ds@desmume2015',
    'platform.nintendo.ds@noods',
    'platform.nintendo.game.boy',
    'platform.nintendo.game.boy.advance', 'platform.nintendo.game.boy.advance@gpsp',
    'platform.nintendo.game.boy.advance@mednafen_gba', 'platform.nintendo.game.boy.advance@mesen2',
    'platform.nintendo.game.boy.advance@meteor', 'platform.nintendo.game.boy.advance@skyemu',
    'platform.nintendo.game.boy.advance@vba_next', 'platform.nintendo.game.boy.advance@vbam',
    'platform.nintendo.game.boy.color', 'platform.nintendo.game.boy.color@boytacean',
    'platform.nintendo.game.boy.color@doublecherrygb', 'platform.nintendo.game.boy.color@fixgb',
    'platform.nintendo.game.boy.color@gearboy', 'platform.nintendo.game.boy.color@irogb',
    'platform.nintendo.game.boy.color@jgenesis', 'platform.nintendo.game.boy.color@mesen-s',
    'platform.nintendo.game.boy.color@mesen2', 'platform.nintendo.game.boy.color@mgba',
    'platform.nintendo.game.boy.color@sameboy', 'platform.nintendo.game.boy.color@skyemu',
    'platform.nintendo.game.boy.color@tgbdual', 'platform.nintendo.game.boy.color@vbam',
    'platform.nintendo.game.boy@boytacean', 'platform.nintendo.game.boy@doublecherrygb',
    'platform.nintendo.game.boy@emux_gb', 'platform.nintendo.game.boy@fixgb',
    'platform.nintendo.game.boy@gearboy', 'platform.nintendo.game.boy@irogb',
    'platform.nintendo.game.boy@jgenesis', 'platform.nintendo.game.boy@mesen-s',
    'platform.nintendo.game.boy@mesen2', 'platform.nintendo.game.boy@mgba',
    'platform.nintendo.game.boy@sameboy', 'platform.nintendo.game.boy@skyemu',
    'platform.nintendo.game.boy@tgbdual', 'platform.nintendo.game.boy@vbam',
    'platform.nintendo.n64', 'platform.nintendo.n64@mupen64plus_next',
    'platform.nintendo.nes', 'platform.nintendo.nes@bnes', 'platform.nintendo.nes@emux_nes',
    'platform.nintendo.nes@fixnes', 'platform.nintendo.nes@jgenesis', 'platform.nintendo.nes@mesen',
    'platform.nintendo.nes@mesen2', 'platform.nintendo.nes@nestopia', 'platform.nintendo.nes@quicknes',
    'platform.nintendo.nes@rustynes',
    'platform.nintendo.snes', 'platform.nintendo.snes@bsnes', 'platform.nintendo.snes@bsnes-jg',
    'platform.nintendo.snes@bsnes2014_accuracy', 'platform.nintendo.snes@bsnes2014_balanced',
    'platform.nintendo.snes@bsnes2014_performance', 'platform.nintendo.snes@bsnes_cplusplus98',
    'platform.nintendo.snes@bsnes_hd_beta', 'platform.nintendo.snes@bsnes_mercury_accuracy',
    'platform.nintendo.snes@bsnes_mercury_balanced', 'platform.nintendo.snes@bsnes_mercury_performance',
    'platform.nintendo.snes@chimerasnes', 'platform.nintendo.snes@higan_sfc',
    'platform.nintendo.snes@jgenesis', 'platform.nintendo.snes@mednafen_snes',
    'platform.nintendo.snes@mednafen_supafaust', 'platform.nintendo.snes@mesen-s',
    'platform.nintendo.snes@mesen2', 'platform.nintendo.snes@nside_sfc_balanced',
    'platform.nintendo.snes@snes9x2002', 'platform.nintendo.snes@snes9x2005',
    'platform.nintendo.snes@snes9x2005_plus', 'platform.nintendo.snes@snes9x2010',
    'platform.sega.game.gear', 'platform.sega.game.gear@blastem', 'platform.sega.game.gear@gearsystem',
    'platform.sega.game.gear@genesis_plus_gx_wide', 'platform.sega.game.gear@jgenesis',
    'platform.sega.game.gear@mesen2', 'platform.sega.game.gear@picodrive',
    'platform.sega.game.gear@smsplus',
    'platform.sega.genesis', 'platform.sega.genesis@blastem', 'platform.sega.genesis@clownmdemu',
    'platform.sega.genesis@genesis_plus_gx_wide', 'platform.sega.genesis@jgenesis',
    'platform.sega.genesis@picodrive',
    'platform.sega.master.system', 'platform.sega.master.system@blastem',
    'platform.sega.master.system@emux_sms', 'platform.sega.master.system@gearsystem',
    'platform.sega.master.system@genesis_plus_gx_wide', 'platform.sega.master.system@jgenesis',
    'platform.sega.master.system@mesen2', 'platform.sega.master.system@picodrive',
    'platform.sega.master.system@smsplus',
})


def verified_in_game_save(route: str) -> bool:
    return route in VERIFIED_PERSISTENCE and verified_for_direct_play(route)

