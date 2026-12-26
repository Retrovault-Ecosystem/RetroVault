"""Reviewed Libretro system metadata and cartridge candidate policy."""

from dataclasses import dataclass, replace
from enum import Enum
from types import MappingProxyType

from .abi import FCEUMM_GAMEPAD, RETRO_DEVICE_JOYPAD, RETRO_DEVICE_TYPE_SHIFT
from .core_acquisition import PinnedCoreArtifact
from .launch_boundary import hex_digest
from .models import SOURCE_COMMIT
from .pcm_resample import JAGUAR_NTSC_FPS, JAGUAR_NTSC_RATE


def standard_lorom_save_size(data, size: int) -> int:
    """Identify conventional SNES LoROM SRAM. No extra chips or RTC."""
    offset = size % 32768
    base = offset + 0x7fc0
    header = data[base:base + 64]
    if (offset not in (0, 512) or len(header) != 64 or size > len(data)
            or header[21] not in (0x20, 0x30) or header[22] not in (0, 2)
            or not 5 <= header[23] <= 12 or not 0 <= header[24] <= 7
            or (header[22] == 0) != (header[24] == 0) or header[61] < 128
            or not 512 << header[23] < size - offset <= 1024 << header[23]):
        raise ValueError('This core needs a standard LoROM cartridge. Select Snes9x for other SNES games.')
    return 1024 << header[24] if header[24] else 0


class NativeContentMode(Enum):
    FULL_PATH = 'full_path'
    BUFFER = 'buffer'


@dataclass(frozen=True, slots=True)
class CoreBuildPin:
    """Artifact and build identities supplied by a trusted verification step."""

    artifact: PinnedCoreArtifact
    source_commit: str
    manifest_sha256: str


@dataclass(frozen=True, slots=True)
class CoreProfile:
    core_id: str
    library_name: str
    source_commit: str
    content_suffixes: frozenset[str]
    advertised_extensions: str
    content_mode: NativeContentMode
    sample_rate_hz: int | float
    port_zero_device: int
    # A few older pinned ports expose no options and never call SET_VARIABLES.
    fixed_options: bool = False

    @property
    def filename(self) -> str:
        return f'{self.core_id}_libretro.so'

    def audio_rate(self, fps: float) -> int | float:
        """Select the fixed source clock before the first native frame."""
        if self.core_id == 'parallel_n64':
            from .pcm_resample import n64_clock
            n64_clock(fps)
        if self.core_id == 'virtualjaguar' and fps != JAGUAR_NTSC_FPS:
            raise ValueError('Unexpected Jaguar television timing.')
        if self.core_id == 'clownmdemu':
            # The native mixer emits one sample per sixteen Z80 cycles.
            if fps == 50:
                return 53203424 // (15 * 16)
            if fps != 60000 / 1001:
                raise ValueError('Unexpected ClownMDEmu television timing.')
        if self.core_id in ('prosystem', 'stella', 'stella2023'):
            # Two samples per television scanline. Do not accept mixed
            # NTSC and PAL timing pairs or a rate change during play.
            if fps == 50:
                return 50 * 312 * 2
            if fps != 60:
                raise ValueError(f'Unexpected {self.library_name} television timing.')
        return self.sample_rate_hz

    def verify_build(self, artifact: PinnedCoreArtifact, approved_build: CoreBuildPin) -> None:
        """Require the selected binary to match the independently supplied pin."""
        if (type(artifact) is not PinnedCoreArtifact or type(approved_build) is not CoreBuildPin
                or type(approved_build.artifact) is not PinnedCoreArtifact):
            raise TypeError('Expected the exact core artifact and build pin types.')
        if (artifact.filename != self.filename or artifact != approved_build.artifact
                or type(approved_build.source_commit) is not str
                or approved_build.source_commit != self.source_commit
                or not hex_digest(approved_build.manifest_sha256)):
            raise ValueError('The core artifact or build identity differs from the profile and approved build.')

    def verify_metadata(
        self,
        *,
        library_name: str,
        valid_extensions: str,
        need_fullpath: bool,
        block_extract: bool,
        sample_rate: int | float,
        fps: float | None = None,
    ) -> None:
        """Compare bounded ABI observations after artifact and build checks."""
        if (type(library_name) is not str or library_name != self.library_name
                or type(valid_extensions) is not str or valid_extensions != self.advertised_extensions
                or need_fullpath is not (self.content_mode is NativeContentMode.FULL_PATH)
                # Cores with archive handlers only receive the verified
                # raw member, never the original container or its path.
                or block_extract is not (self.core_id in ('parallel_n64', 'puae', 'puae2021', 'hatarib', 'dosbox_pure', 'dosbox') or self.core_id.startswith('vice_'))
                or type(sample_rate) not in (int, float)
                or sample_rate != (self.sample_rate_hz if fps is None else self.audio_rate(fps))):
            raise ValueError('Observed Libretro system metadata differs from the reviewed profile.')


_FCEUMM = CoreProfile(
    core_id='fceumm',
    library_name='FCEUmm',
    source_commit=SOURCE_COMMIT,
    content_suffixes=frozenset(('.nes', '.unf', '.unif')),
    advertised_extensions='fds|nes|unf|unif',
    content_mode=NativeContentMode.FULL_PATH,
    sample_rate_hz=48000,
    port_zero_device=FCEUMM_GAMEPAD,
)
_SNES9X = CoreProfile(
    core_id='snes9x',
    library_name='Snes9x',
    source_commit='185488cd83aaf274752a742c94d45561cbecb7af',
    content_suffixes=frozenset(('.sfc', '.smc')),
    advertised_extensions='smc|sfc|swc|fig|bs|st',
    content_mode=NativeContentMode.BUFFER,
    sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GENESIS_PLUS_GX = CoreProfile(
    core_id='genesis_plus_gx',
    library_name='Genesis Plus GX',
    source_commit='f2b40ca6c97b2ff7f70d3c00d7ace84200bb31eb',
    content_suffixes=frozenset(('.bin', '.gen', '.md', '.smd')),
    advertised_extensions='m3u|mdx|md|smd|gen|bin|cue|iso|chd|bms|sms|gg|sg|68k|sgd',
    content_mode=NativeContentMode.FULL_PATH,
    sample_rate_hz=44100,
    # Genesis Plus GX declares the Mega Drive 3-button pad as joypad subclass 0.
    port_zero_device=(1 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_MASTER_SYSTEM = replace(
    _GENESIS_PLUS_GX,
    content_suffixes=frozenset(('.sms',)),
    # The Master System 2-button pad is joypad subclass 2 of the same core.
    port_zero_device=(3 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_GAME_BOY = CoreProfile(
    core_id='gambatte', library_name='Gambatte',
    source_commit='c0d68b5558324305da54bd5d1a31af66c4b0bf5a',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc|dmg',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_ADVANCE = CoreProfile(
    core_id='mgba', library_name='mGBA',
    source_commit='0756cfb071bf1031b60777cfa02efa360a015c32',
    content_suffixes=frozenset(('.gba',)), advertised_extensions='gba|gb|gbc|sgb',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=65536,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VCS = CoreProfile(
    core_id='stella2014', library_name='Stella 2014',
    source_commit='7d1361e407e63f29e52892655069e5fb4096e691',
    content_suffixes=frozenset(('.a26',)), advertised_extensions='a26|bin|mvc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=31400,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PROSYSTEM = CoreProfile(
    core_id='prosystem', library_name='ProSystem',
    source_commit='8a88014287c7a01cd568067e5a557d0a2b2a051f',
    content_suffixes=frozenset(('.a78',)), advertised_extensions='a78|bin|cdf',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=60 * 262 * 2,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PCE = CoreProfile(
    core_id='mednafen_pce_fast', library_name='Beetle PCE Fast',
    source_commit='2e08e70fdb558ad865b738d48ffab5b03c4716e7',
    content_suffixes=frozenset(('.pce',)), advertised_extensions='pce|cue|ccd|chd|toc|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SUPERGRAFX = CoreProfile(
    core_id='mednafen_supergrafx', library_name='Beetle SuperGrafx',
    source_commit='9c11dcd213a79d57d2c86313971631af801f2cdc',
    content_suffixes=frozenset(('.sgx',)), advertised_extensions='pce|sgx|cue|ccd|chd|toc|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_WONDERSWAN = CoreProfile(
    core_id='mednafen_wswan', library_name='Beetle WonderSwan',
    source_commit='4b01295838ea89e3f1355bbe4cb5cf98aa6108cd',
    content_suffixes=frozenset(('.ws',)), advertised_extensions='ws|wsc|pc2',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VIRTUAL_BOY = CoreProfile(
    core_id='mednafen_vb', library_name='Beetle VB',
    source_commit='3d8052cfee21bf3987545edc684c37f150155d4f',
    content_suffixes=frozenset(('.vb', '.vboy')), advertised_extensions='vb|vboy|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SUPERVISION = CoreProfile(
    core_id='potator', library_name='Potator',
    source_commit='227c5f6f3ce74d32e9002ce24c1420288559a860',
    content_suffixes=frozenset(('.sv',)), advertised_extensions='bin|sv',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MARS = CoreProfile(
    core_id='picodrive', library_name='PicoDrive',
    source_commit='dbdec263599e9aed2a845899ee7e2c32ee74ef0c',
    content_suffixes=frozenset(('.32x',)),
    advertised_extensions='bin|gen|smd|md|32x|cue|iso|chd|m3u|sms|gg|sg|sc|68k|sgd|pco|vgm|vgz',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_CHIP8 = CoreProfile(
    core_id='jaxe', library_name='JAXE',
    source_commit='c767afd785e01a15bcd575a2d93b737add82b675',
    content_suffixes=frozenset(('.ch8', '.sc8', '.xo8')), advertised_extensions='ch8|sc8|xo8|hc8',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_ARDUBOY = CoreProfile(
    core_id='arduous', library_name='arduous',
    source_commit='831b83e67ad46e8c86b8165649ff81bc6fc6c157',
    content_suffixes=frozenset(('.hex',)), advertised_extensions='hex',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_WASM4 = CoreProfile(
    core_id='wasm4', library_name='WASM-4',
    source_commit='a79314df03c7c859239f81a3958152c09c3aeaf9',
    content_suffixes=frozenset(('.wasm',)), advertised_extensions='wasm',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_A5200 = CoreProfile(
    core_id='a5200', library_name='a5200',
    source_commit='40c6f2f1ad4a3145b328d5baaf010fae6c7e752b',
    content_suffixes=frozenset(('.a52',)), advertised_extensions='a52|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_HANDY = CoreProfile(
    core_id='handy', library_name='Handy',
    source_commit='bc55d462f0b2d6b073ea93dc552ebd73cec60fd1',
    content_suffixes=frozenset(('.lnx',)), advertised_extensions='lnx|lyx|o',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GEARSYSTEM = CoreProfile(
    core_id='gearsystem', library_name='Gearsystem',
    source_commit='68274737200a1a1af361c74a433731edc3bd6dad',
    content_suffixes=frozenset(('.sg',)), advertised_extensions='sms|gg|sg|mv|bin|rom',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_NEO_POCKET = CoreProfile(
    core_id='mednafen_ngp', library_name='Beetle NeoPop',
    source_commit='a50d5ac288a81f2104ddf43195a4efdd15c72227',
    content_suffixes=frozenset(('.ngp',)), advertised_extensions='ngp|ngc|ngpc|npc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_UZE = CoreProfile(
    core_id='uzem', library_name='Uzem',
    source_commit='d991ee94547c8294abc1c4cb73d63116aa58b5bc',
    content_suffixes=frozenset(('.uze',)), advertised_extensions='uze',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=15734,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MINI = CoreProfile(
    core_id='pokemini', library_name='PokeMini',
    source_commit='132111b76343559860532a1ccc094f93f1ed5650',
    content_suffixes=frozenset(('.min',)), advertised_extensions='min',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_XL = CoreProfile(
    core_id='atari800', library_name='Atari800',
    source_commit='05debffb99f6c6dd51ba5206c08614bcda280762',
    content_suffixes=frozenset(('.car',)), advertised_extensions='xfd|atr|dcm|cas|bin|a52|zip|atx|car|rom|com|xex|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD | (2 << RETRO_DEVICE_TYPE_SHIFT),
)
_GX4000 = CoreProfile(
    core_id='cap32', library_name='cap32',
    source_commit='53ad3c3757fb8a7db1e77188248414be21ae20a0',
    content_suffixes=frozenset(('.cpr',)), advertised_extensions='dsk|sna|zip|tap|cdt|voc|cpr|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_JAGUAR = CoreProfile(
    core_id='virtualjaguar', library_name='Virtual Jaguar',
    source_commit='f0f6e0e0f82cecb9ec1157ec60a22492a23e7fcb',
    content_suffixes=frozenset(('.j64', '.jag')),
    advertised_extensions='j64|jag|rom|abs|cof|bin|prg|cue|cdi|chd',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=JAGUAR_NTSC_RATE,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SMSPLUS = CoreProfile(
    core_id='smsplus', library_name='SMS Plus GX',
    source_commit='ebb3fe198834b655162aed6a58cba270ff3de508',
    content_suffixes=frozenset(('.sms',)), advertised_extensions='sms|bin|rom|col|gg|sg',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=(1 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_GX_WIDE = CoreProfile(
    core_id='genesis_plus_gx_wide', library_name='Genesis Plus GX Wide',
    source_commit='b7ad005431f5f0b55e559f6d598d1ed2479bf13b',
    content_suffixes=frozenset(('.bin', '.gen', '.md', '.smd')), advertised_extensions='m3u|mdx|md|smd|gen|bin|cue|iso|chd|bms|sms|gg|sg|68k|sgd',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=_GENESIS_PLUS_GX.port_zero_device,
)
_GX_WIDE_8BIT = CoreProfile(
    core_id='genesis_plus_gx_wide', library_name='Genesis Plus GX Wide',
    source_commit='b7ad005431f5f0b55e559f6d598d1ed2479bf13b',
    content_suffixes=frozenset(('.sms',)), advertised_extensions='m3u|mdx|md|smd|gen|bin|cue|iso|chd|bms|sms|gg|sg|68k|sgd',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=_MASTER_SYSTEM.port_zero_device,
)
_NESTOPIA = CoreProfile(
    core_id='nestopia', library_name='Nestopia',
    source_commit='d071ee07c39b5501bb7de5122beae05e11649fc6',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes|fds|unf|unif|nsf',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=(1 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_QUICKNES = CoreProfile(
    core_id='quicknes', library_name='QuickNES',
    source_commit='26bb785c9deddb66a17717b21bb4e328f03ade32',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SNES9X2010 = CoreProfile(
    core_id='snes9x2010', library_name='Snes9x 2010',
    source_commit='7ed573616f6d2048634d9408d73b201fe51c0cb7',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|sfc|gd3|gd7|dx2|bsx|swc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SNES9X2005 = CoreProfile(
    core_id='snes9x2005', library_name='Snes9x 2005',
    source_commit='a79dfe9047e7fec58808aefe48ad2bf499c7af11',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|sfc|gd3|gd7|dx2|bsx|swc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MEDNAFEN_SUPAFAUST = CoreProfile(
    core_id='mednafen_supafaust', library_name='Beetle Supafaust',
    source_commit='642d1d1b6684aa7e306a02a89885f3f5456a5157',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|swc|sfc|fig',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GEARBOY = CoreProfile(
    core_id='gearboy', library_name='Gearboy',
    source_commit='c609e3382a3b39560c53d7454d47b8e66b7c5ebf',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|dmg|gbc|cgb|sgb',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MEDNAFEN_GBA = CoreProfile(
    core_id='mednafen_gba', library_name='Beetle GBA',
    source_commit='b158166237b17253188cfdbe73a8a0b9fe4b3a8c',
    content_suffixes=frozenset(('.gba',)), advertised_extensions='gba|agb|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GEARGRAFX = CoreProfile(
    core_id='geargrafx', library_name='Geargrafx',
    source_commit='9e871983493275a77c56829a33d432d940e18f39',
    content_suffixes=frozenset(('.pce',)), advertised_extensions='pce|sgx|hes|cue|chd|mmi',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MEDNAFEN_PCE = CoreProfile(
    core_id='mednafen_pce', library_name='Beetle PCE',
    source_commit='974fe085a9842be2069afc95beaf469a90e9ae44',
    content_suffixes=frozenset(('.pce',)), advertised_extensions='pce|sgx|cue|ccd|chd|toc|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SNES9X2002 = CoreProfile(
    core_id='snes9x2002', library_name='Snes9x 2002',
    source_commit='42779d0fae5da7cb66a5fef21f504a079078d91a',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|sfc|gd3|gd7|dx2|bsx|swc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_CHIMERASNES = CoreProfile(
    core_id='chimerasnes', library_name='ChimeraSNES',
    source_commit='04c57c2902c25f36ae5a5d9c57aff851a772c868',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|sfc|gd3|gd7|dx2|bsx|bs|swc|st',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MESEN = CoreProfile(
    core_id='mesen', library_name='Mesen',
    source_commit='db07fcfce64cb09e95b4c61bff39d94c457eeddb',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes|fds|unf|unif',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MESEN_S = CoreProfile(
    core_id='mesen-s', library_name='Mesen-S',
    source_commit='9e4fdeb9b336470bc96beb8765b2e79c86a2da1e',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|fig|swc|gb|gbc|bs',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VBAM = CoreProfile(
    core_id='vbam', library_name='VBA-M',
    source_commit='115defb3a318258ab84746d45258a1aec19d0b4b',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='dmg|gb|gbc|cgb|sgb|gba',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SAMEBOY = CoreProfile(
    core_id='sameboy', library_name='SameBoy',
    source_commit='aa158a889a48b538a0302873704a34577c8eb67d',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VBA_NEXT = CoreProfile(
    core_id='vba_next', library_name='VBA Next',
    source_commit='3368846492beb2632d8d6b013582abb3b720689e',
    content_suffixes=frozenset(('.gba',)), advertised_extensions='gba',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_CLOWNMDEMU = CoreProfile(
    core_id='clownmdemu', library_name='ClownMDEmu',
    source_commit='a4e557c73258e890fd94542d88c6249d8d98ed75',
    content_suffixes=frozenset(('.bin', '.gen', '.md')), advertised_extensions='bin|md|gen|cue|iso|chd',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=223721,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_STELLA = CoreProfile(
    core_id='stella', library_name='Stella',
    source_commit='8842b8846e5266de47fadb054be8aa1ccf1b921c',
    content_suffixes=frozenset(('.a26',)), advertised_extensions='a26|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=31440,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SAMEDUCK = CoreProfile(
    core_id='sameduck', library_name='SameDuck',
    source_commit='040e19c379f00dae10afe0eb0c1b2b019b985bbe',
    content_suffixes=frozenset(('.bin',)), advertised_extensions='bin',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_JOLLYCV = CoreProfile(
    core_id='jollycv', library_name='JollyCV',
    source_commit='2790d59c7194d29e83f8603ffd7e9da17f11575e',
    content_suffixes=frozenset(('.myv',)), advertised_extensions='col|rom|myv|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BNES = CoreProfile(
    core_id='bnes', library_name='bnes',
    source_commit='8e26e89a93bef8eb8992d1921b539dce1792660a',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_SNES9X2005_PLUS = CoreProfile(
    core_id='snes9x2005_plus', library_name='Snes9x 2005 Plus',
    source_commit='a79dfe9047e7fec58808aefe48ad2bf499c7af11',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|sfc|gd3|gd7|dx2|bsx|swc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MEDNAFEN_SNES = CoreProfile(
    core_id='mednafen_snes', library_name='Mednafen bSNES',
    source_commit='5f05e4c785e936c928ac468e129c55b6f08592cb',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|fig|bs|st|sfc',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_BLASTEM = CoreProfile(
    core_id='blastem', library_name='BlastEm',
    source_commit='b910633a2564a167939891c1c66b8b8de0c6f22f',
    content_suffixes=frozenset(('.bin', '.gen', '.md', '.smd')), advertised_extensions='md|gen|smd|32x|sms|gg|sg|sg1|sc|sc3|sf7|col|cue|toc|iso|chd|m3u|vgm|vgz|flac|wav|bin|rom|gz',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES2014_PERFORMANCE = CoreProfile(
    core_id='bsnes2014_performance', library_name='bsnes2014',
    source_commit='3c1394e042ee444c8248e1b9210e14ea55e836e9',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_BSNES2014_BALANCED = CoreProfile(
    core_id='bsnes2014_balanced', library_name='bsnes2014',
    source_commit='3c1394e042ee444c8248e1b9210e14ea55e836e9',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_BSNES2014_ACCURACY = CoreProfile(
    core_id='bsnes2014_accuracy', library_name='bsnes2014',
    source_commit='3c1394e042ee444c8248e1b9210e14ea55e836e9',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_BSNES_MERCURY_PERFORMANCE = CoreProfile(
    core_id='bsnes_mercury_performance', library_name='bsnes-mercury',
    source_commit='79d7f9de218b6ffa65a80bbdc5828532bc239232',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES_MERCURY_BALANCED = CoreProfile(
    core_id='bsnes_mercury_balanced', library_name='bsnes-mercury',
    source_commit='79d7f9de218b6ffa65a80bbdc5828532bc239232',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES_MERCURY_ACCURACY = CoreProfile(
    core_id='bsnes_mercury_accuracy', library_name='bsnes-mercury',
    source_commit='79d7f9de218b6ffa65a80bbdc5828532bc239232',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|bml',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES_CPLUSPLUS98 = CoreProfile(
    core_id='bsnes_cplusplus98', library_name='bSNES',
    source_commit='baec09aa4796b7575aba1c1ae7335f493c2216af',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32040.5,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_TGBDUAL = CoreProfile(
    core_id='tgbdual', library_name='TGB Dual',
    source_commit='0392c9c469e653205e471114c7949c07c83bfce9',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|dmg|gbc|cgb|sgb',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GPSP = CoreProfile(
    core_id='gpsp', library_name='gpSP',
    source_commit='6d362f608b1ea758062c8a0720f921946229ecf6',
    content_suffixes=frozenset(('.gba',)), advertised_extensions='gba|bin|agb|gbz|u1',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_RACE = CoreProfile(
    core_id='race', library_name='RACE',
    source_commit='c660d9ab5aafb47aefff90182ca90d319ad9b077',
    content_suffixes=frozenset(('.ngc', '.ngpc', '.npc')), advertised_extensions='ngp|ngc|ngpc|npc',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES = CoreProfile(
    core_id='bsnes', library_name='bsnes',
    source_commit='f9344df74b3a6de49996cd4841038443ef595502',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|sfc|gb|gbc|bs',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES_HD_BETA = CoreProfile(
    core_id='bsnes_hd_beta', library_name='bsnes-hd beta',
    source_commit='fc26b25ea236f0f877f0265d2a2c37dfd93dfde9',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|sfc|gb|gbc|bs',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_STELLA2023 = CoreProfile(
    core_id='stella2023', library_name='Stella 2023',
    source_commit='ba52c43b9eda950eb0c0eec69cda9b17dee8c39b',
    content_suffixes=frozenset(('.a26',)), advertised_extensions='a26|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=31440,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_ARDENS = CoreProfile(
    core_id='ardens', library_name='Ardens',
    source_commit='5653e15d75e61ce748699bd8f3283deac52c829f',
    content_suffixes=frozenset(('.hex',)), advertised_extensions='hex',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=50000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
    fixed_options=True,
)
_GAMETANK = CoreProfile(
    core_id='gametank', library_name='GameTank',
    source_commit='b9d0436ba70786912e9ef2dda9b3b3ee8e1c3c13',
    content_suffixes=frozenset(('.gtr',)), advertised_extensions='gtr',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=315000000.0 / 88 / 81,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MELONDS = CoreProfile(
    core_id='melonds', library_name='melonDS',
    source_commit='4081e8358e66f1ea11879560be6b813dfeaab75a',
    content_suffixes=frozenset(('.nds',)), advertised_extensions='nds|ids|dsi',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_TIA = CoreProfile(
    core_id='tia', library_name='tia',
    source_commit='6ae5bf998fe7a7842294089db17fc86fd73db1f0',
    content_suffixes=frozenset(('.a26',)), advertised_extensions='a26|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=31400,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_METEOR = CoreProfile(
    core_id='meteor', library_name='Meteor GBA',
    source_commit='9ea6c358eae6acd1a346647d96b832ccaffad0aa',
    content_suffixes=frozenset(('.gba',)), advertised_extensions='gba',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    fixed_options=True,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_SKYEMU = CoreProfile(
    core_id='skyemu', library_name='SkyEmu',
    source_commit='e339dc73ef72f2a941c2d75b288ef90c47ecbcbf',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc|gba|nds',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PARALLEL_N64 = CoreProfile(
    core_id='parallel_n64', library_name='ParaLLEl N64',
    source_commit='df52ac47ba39cc9708ce493cd046950d8a51c886',
    content_suffixes=frozenset(('.n64', '.v64', '.z64')), advertised_extensions='n64|v64|z64|bin|u1|ndd|zip|7z',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=32040,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_DOUBLECHERRYGB = CoreProfile(
    core_id='doublecherrygb', library_name='DoubleCherryGB',
    source_commit='6be19af844e7d443aeaeae5bde9bb5d8714fa4f8',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|dmg|gbc|cgb|sgb',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_NOODS = CoreProfile(
    core_id='noods', library_name='NooDS',
    source_commit='9a2665306927ede64f4b5c109df79f4015607dbc',
    content_suffixes=frozenset(('.nds',)), advertised_extensions='nds',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_JGENESIS = CoreProfile(
    core_id='jgenesis', library_name='jgenesis',
    source_commit='d06e0fea915075fcf466e0ebcb824f3c763054d3',
    content_suffixes=frozenset(('.bin', '.gen', '.md')), advertised_extensions='sg|sms|gg|gen|md|bin|smd|32x|nes|sfc|smc|gb|gbc|gba|pce|cue|chd|m3u',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BSNES_JG = CoreProfile(
    core_id='bsnes-jg', library_name='bsnes-jg',
    source_commit='85a51c2c92b404cc104767e4fec15f8c19abc16d',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='smc|sfc|gb|gbc|bs|st',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_IROGB = CoreProfile(
    core_id='irogb', library_name='IroGB',
    source_commit='430917297bbe5d5fdcbcc29aee7e03fc5b670fd9',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc|zip',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_RUSTYNES = CoreProfile(
    core_id='rustynes', library_name='RustyNES',
    source_commit='a0e4f95156aa429066bfd98a31c06cf64289a29e',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes|fds|unf|unif',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BOYTACEAN = CoreProfile(
    core_id='boytacean', library_name='Boytacean',
    source_commit='bb9daf24f18d96c1a0c7c01c6d47b504a11687ed',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc|gba',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_FAKE08 = CoreProfile(
    core_id='fake08', library_name='fake-08',
    source_commit='814991a2571ad3970e386cef48f3b148aa1c27b9',
    content_suffixes=frozenset(('.p8',)), advertised_extensions='p8|png',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=22050,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VECX = CoreProfile(
    core_id='vecx', library_name='VecX',
    source_commit='dccff5402a16d1ea7c112095a8e42632bf149506',
    content_suffixes=frozenset(('.vec',)), advertised_extensions='bin|vec',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=187500,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_FUSE = CoreProfile(
    core_id='fuse', library_name='Fuse',
    source_commit='17dc5532aa29448a764a922a1b99f57d5e308dde',
    content_suffixes=frozenset(('.sna',)), advertised_extensions='tzx|tap|z80|rzx|scl|trd|dsk|dck|sna|szx|ipf|zip|m3u',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=(1 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_CROCODS = CoreProfile(
    core_id='crocods', library_name='crocods',
    source_commit='a9c63b29443715ae2add392010fca4eae7f93e67',
    content_suffixes=frozenset(('.sna',)), advertised_extensions='sna|dsk|kcr',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_BLUEMSX = CoreProfile(
    core_id='bluemsx', library_name='blueMSX',
    source_commit='75de53a3c851e1e951f09add6b59314cdf06b46b',
    content_suffixes=frozenset(('.mx1',)), advertised_extensions='rom|ri|mx1|mx2|dsk|col|sg|sc|sf|cas|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_THEODORE = CoreProfile(
    core_id='theodore', library_name='theodore',
    source_commit='83d1fab9b7443aaabb2fd62daafa056d81b6327b',
    content_suffixes=frozenset(('.m5',)), advertised_extensions='fd|sap|k7|m7|m5|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=22050,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EIGHTYONE = CoreProfile(
    core_id='81', library_name='EightyOne',
    source_commit='23d3c04f6b0ad608a70a6a958aa2164952a35444',
    content_suffixes=frozenset(('.p',)), advertised_extensions='p|tzx|t81',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EP128EMU_CORE = CoreProfile(
    core_id='ep128emu_core', library_name='ep128emu',
    source_commit='6af5d03de220e6effcd0ffcd99e0fb8e8c77cc9e',
    content_suffixes=frozenset(('.crt',)), advertised_extensions='img|dsk|vhd|tap|dtf|com|trn|128|bas|cas|crt|cdt|tzx|wav|tvcwav|.',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=(4 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_MEDNAFEN_LYNX = CoreProfile(
    core_id='mednafen_lynx', library_name='Beetle Lynx',
    source_commit='fcdefcfb3c11d6d2e71be076a5d3df2e88ab73ed',
    content_suffixes=frozenset(('.lnx',)), advertised_extensions='lnx|lyx|bll|o',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_X64 = CoreProfile(
    core_id='vice_x64', library_name='VICE x64',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_X64SC = CoreProfile(
    core_id='vice_x64sc', library_name='VICE x64sc',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XSCPU64 = CoreProfile(
    core_id='vice_xscpu64', library_name='VICE xscpu64',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_X128 = CoreProfile(
    core_id='vice_x128', library_name='VICE x128',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PCSX_REARMED_INTERPRETER = CoreProfile(
    core_id='pcsx_rearmed_interpreter', library_name='PCSX-ReARMed',
    source_commit='e18c57469424764a191275868fa292da5899cb42',
    content_suffixes=frozenset(('.exe',)), advertised_extensions='bin|cue|img|mdf|pbp|toc|cbn|m3u|chd|iso|exe',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_NSIDE_SFC_BALANCED = CoreProfile(
    core_id='nside_sfc_balanced', library_name='higan (Super Famicom Balanced)',
    source_commit='5b2b5da3a9654d88b2e51fb7a1637808ac601a18',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|gb|gbc|bml|rom',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_HIGAN_SFC = CoreProfile(
    core_id='higan_sfc', library_name='higan (Super Famicom Accuracy)',
    source_commit='d3f592013a27cb78f17d84f90a6be6cf6f6af1d1',
    content_suffixes=frozenset(('.sfc', '.smc')), advertised_extensions='sfc|smc|gb|gbc|bml|rom',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XVIC = CoreProfile(
    core_id='vice_xvic', library_name='VICE xvic',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|20|40|60|a0|b0|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XPLUS4 = CoreProfile(
    core_id='vice_xplus4', library_name='VICE xplus4',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_UW8 = CoreProfile(
    core_id='uw8', library_name='uw8',
    source_commit='1a64f4bde9662cb3dc04214d2b9f8ead19c85f0a',
    content_suffixes=frozenset(('.uw8',)), advertised_extensions='uw8|wasm',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD, fixed_options=True,
)
_XL_5200 = CoreProfile(
    core_id='atari800', library_name='Atari800',
    source_commit='05debffb99f6c6dd51ba5206c08614bcda280762',
    content_suffixes=frozenset(('.a52',)), advertised_extensions='xfd|atr|dcm|cas|bin|a52|zip|atx|car|rom|com|xex|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD | (3 << RETRO_DEVICE_TYPE_SHIFT),
)
_HOLANI = CoreProfile(
    core_id='holani', library_name='holani',
    source_commit='d0d79b4928e3d32695294142784c033ce7aeda9b',
    content_suffixes=frozenset(('.lnx',)), advertised_extensions='lnx|o',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    fixed_options=True,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_DESMUME = CoreProfile(
    core_id='desmume', library_name='DeSmuME',
    source_commit='95b4d798731caa809125b6c3c11d17cc332ff6ef',
    content_suffixes=frozenset(('.nds',)), advertised_extensions='nds|ids|bin',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MUPEN64PLUS_NEXT = CoreProfile(
    core_id='mupen64plus_next', library_name='Mupen64Plus-Next',
    source_commit='8623e490a8773fcb6c10f424cebbdb0ac44e88ea',
    content_suffixes=frozenset(('.n64', '.v64', '.z64')), advertised_extensions='n64|v64|z64|bin|u1',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PUZZLESCRIPT = CoreProfile(
    core_id='puzzlescript', library_name='PuzzleScript',
    source_commit='3e1a7aceae449760c8188bc9a7357da0c31b3202',
    content_suffixes=frozenset(('.pz', '.pzp')), advertised_extensions='pz|pzp',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PUAE = CoreProfile(
    core_id='puae', library_name='PUAE',
    source_commit='cf9ae8b26fdb9a8c81f49cb4cc2345df9e758c53',
    content_suffixes=frozenset(('.adf',)), advertised_extensions='adf|adz|dms|fdi|raw|ipf|hdf|hdz|lha|slave|info|cue|ccd|nrg|mds|iso|chd|uae|m3u|zip|7z|/',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_DESMUME2015 = CoreProfile(
    core_id='desmume2015', library_name='DeSmuME 2015',
    source_commit='422b688009ccb9f2917c086a8fe79c8cecb030ae',
    content_suffixes=frozenset(('.nds',)), advertised_extensions='nds|bin',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_HATARIB = CoreProfile(
    core_id='hatarib', library_name='hatarib',
    source_commit='793b4e009125c2549a27b6c63ef43d0d929b6494',
    content_suffixes=frozenset(('.st',)), advertised_extensions='st|msa|dim|stx|ipf|ctr|m3u|m3u8|zip|zst|gz|acsi|ahd|vhd|scsi|shd|ide|gem',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_DOSBOX_PURE = CoreProfile(
    core_id='dosbox_pure', library_name='DOSBox-pure',
    source_commit='e39497e7c2a32c67c26e6598dd14f6d58c384bfd',
    content_suffixes=frozenset(('.com',)), advertised_extensions='zip|dosz|exe|com|bat|iso|chd|cue|ins|img|ima|vhd|jrc|m3u|m3u8|conf|/',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=(1 << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD,
)
_PUAE2021 = CoreProfile(
    core_id='puae2021', library_name='PUAE 2021',
    source_commit='7cb57adb4b83f7d00c02c34f84a400afd4d0613e',
    content_suffixes=frozenset(('.adf',)), advertised_extensions='adf|adz|dms|fdi|raw|ipf|hdf|hdz|lha|slave|info|cue|ccd|nrg|mds|iso|chd|uae|m3u|zip|7z|/',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_X64DTV = CoreProfile(
    core_id='vice_x64dtv', library_name='VICE x64dtv',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_HATARI2014 = CoreProfile(
    core_id='hatari2014', library_name='Hatari2014',
    source_commit='ab55c3ed0e620c91e7f059a6d3fbef7acf9bfca8',
    content_suffixes=frozenset(('.st',)), advertised_extensions='ST|MSA|ZIP|STX|DIM|IPF|VHD|GEM|IDE|M3U',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_DOSBOX_X = CoreProfile(
    core_id='dosbox', library_name='DOSBox-X',
    source_commit='becf28bd945b18b588a9995bf7e4bcfd814050a9',
    content_suffixes=frozenset(('.com',)), advertised_extensions='exe|com|bat|conf|img|ima|vhd|iso|cue|chd|m3u|zip|7z',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XPET = CoreProfile(
    core_id='vice_xpet', library_name='VICE xpet',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_HATARI = CoreProfile(
    core_id='hatari', library_name='hatari',
    source_commit='97182f74909036b99ac898f9fc6b6f420a6a7941',
    content_suffixes=frozenset(('.st',)), advertised_extensions='st|msa|dim|stx|ipf|m3u|ide|vhd|gem',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_MESEN2 = CoreProfile(
    core_id='mesen2', library_name='Mesen2',
    source_commit='355db60085898d413a5283b754295bc4419b4b69',
    content_suffixes=frozenset(('.sms',)), advertised_extensions='nes|fds|unf|unif|sfc|smc|gb|gbc|gba|pce|sgx|cue|sms|gg|ws|wsc',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_GEARLYNX = CoreProfile(
    core_id='gearlynx', library_name='Gearlynx',
    source_commit='669d1271870eb6b81bd6eecf43b6e92cd4444b41',
    content_suffixes=frozenset(('.lnx',)), advertised_extensions='lnx|lyx|o|bin',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_FMSX = CoreProfile(
    core_id='fmsx', library_name='fMSX',
    source_commit='4de11755ce4f196ac1c8a7bb20bb4eccbc87a7d4',
    content_suffixes=frozenset(('.mx1',)), advertised_extensions='rom|mx1|mx2|dsk|fdi|cas|m3u',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EMUX_SMS = CoreProfile(
    core_id='emux_sms', library_name='emux (sms)',
    source_commit='3e558cb15157fcb1944846a845547d369605c963',
    content_suffixes=frozenset(('.sms',)), advertised_extensions='sms|bin|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EMUX_CHIP8 = CoreProfile(
    core_id='emux_chip8', library_name='emux (chip8)',
    source_commit='3e558cb15157fcb1944846a845547d369605c963',
    content_suffixes=frozenset(('.ch8',)), advertised_extensions='ch8|bin|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EMUX_NES = CoreProfile(
    core_id='emux_nes', library_name='emux (nes)',
    source_commit='3e558cb15157fcb1944846a845547d369605c963',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes|bin|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_EMUX_GB = CoreProfile(
    core_id='emux_gb', library_name='emux (gb)',
    source_commit='3e558cb15157fcb1944846a845547d369605c963',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|bin|rom',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XCBM2 = CoreProfile(
    core_id='vice_xcbm2', library_name='VICE xcbm2',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VICE_XCBM5X0 = CoreProfile(
    core_id='vice_xcbm5x0', library_name='VICE xcbm5x0',
    source_commit='cd72607de795d70fee50b77b8ada053c7847ef55',
    content_suffixes=frozenset(('.prg',)), advertised_extensions='d64|d71|d80|d81|d82|g64|g41|x64|t64|tap|prg|p00|crt|bin|zip|7z|gz|d6z|d7z|d8z|g6z|g4z|x6z|cmd|m3u|vfl|vsf|nib|nbz|d2m|d4m|/|tcrt',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_M2000 = CoreProfile(
    core_id='m2000', library_name='M2000',
    source_commit='dd0e04b12526e79ffd4dec27ba8969f36a627e9d',
    content_suffixes=frozenset(('.cas',)), advertised_extensions='cas',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=48000,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_FIXGB = CoreProfile(
    core_id='fixgb', library_name='fixGB',
    source_commit='c7865087b8c8126b8bc60fddb75b20efad992458',
    content_suffixes=frozenset(('.gb',)), advertised_extensions='gb|gbc|gbs',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=262144,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_FIXNES = CoreProfile(
    core_id='fixnes', library_name='fixNES',
    source_commit='72af6c6fd9d3b6c23d334ba7385b6a09225f2276',
    content_suffixes=frozenset(('.nes',)), advertised_extensions='nes|fds|qd|nsf',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=55930,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_VEMULATOR = CoreProfile(
    core_id='vemulator', library_name='VeMUlator',
    source_commit='27a062f6ae532e5028e4fb54f523cc689e78146a',
    content_suffixes=frozenset(('.vms',)), advertised_extensions='vms|bin|dci',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=32768,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_LUTRO = CoreProfile(
    core_id='lutro', library_name='lutro',
    source_commit='7784e02033bf9d786ba55ea1fd33cb0c06fc66b4',
    content_suffixes=frozenset(('.lutro',)), advertised_extensions='lutro|love|zip|lua',
    content_mode=NativeContentMode.FULL_PATH, sample_rate_hz=44100,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_LOWRESNX = CoreProfile(
    core_id='lowresnx', library_name='LowRes NX',
    source_commit='63d5988f74e1eea2ecd6ea0445a8ce260b0a9822',
    content_suffixes=frozenset(('.nx',)), advertised_extensions='nx',
    content_mode=NativeContentMode.BUFFER, sample_rate_hz=44100,
    fixed_options=True,
    port_zero_device=RETRO_DEVICE_JOYPAD,
)
_PROFILES = MappingProxyType({
    'libretro.virtual.consoles.lowres.nx': _LOWRESNX,
    'libretro.game.engines.lutro': _LUTRO,
    'libretro.sega.dreamcast.vmu': _VEMULATOR,
    'libretro.philips.p2000t': _M2000,
    'libretro.commodore.cbm.5x0': _VICE_XCBM5X0,
    'libretro.commodore.cbm.ii': _VICE_XCBM2,
    'libretro.commodore.pet': _VICE_XPET,
    'libretro.pc.dos': _DOSBOX_PURE,
    'platform.atari.st': _HATARIB,
    'libretro.commodore.amiga': _PUAE,
    'libretro.game.engines.puzzlescript': _PUZZLESCRIPT,
    'libretro.virtual.consoles.microw8': _UW8,
    'libretro.commodore.plus.4': _VICE_XPLUS4,
    'libretro.commodore.vic.20': _VICE_XVIC,
    'libretro.sony.playstation': _PCSX_REARMED_INTERPRETER,
    'libretro.commodore.commodore.64': _VICE_X64,
    'libretro.other.computers.videoton.tv.computer': _EP128EMU_CORE,
    'libretro.sinclair.zx81': _EIGHTYONE,
    'libretro.other.computers.thomson.mo.to': _THEODORE,
    'platform.sega.sc3000': replace(_BLUEMSX, content_suffixes=frozenset(('.sc',))),
    'libretro.microsoft.msx2': replace(_BLUEMSX, content_suffixes=frozenset(('.mx2',))),
    'libretro.microsoft.msx': _BLUEMSX,
    'libretro.amstrad.cpc': _CROCODS,
    'libretro.sinclair.zx.spectrum': _FUSE,
    'libretro.other.consoles.gce.vectrex': _VECX,
    'libretro.virtual.consoles.pico.8': _FAKE08,
    'platform.nintendo.n64': _PARALLEL_N64,
    'platform.nintendo.ds': _MELONDS,
    'libretro.other.consoles.gametank': _GAMETANK,
    'libretro.other.consoles.my.vision': _JOLLYCV,
    'libretro.other.handhelds.mega.duck': _SAMEDUCK,
    'platform.atari.jaguar': _JAGUAR,
    'libretro.amstrad.gx4000': _GX4000,
    'platform.atari.8.bit.computers': _XL,
    'libretro.nintendo.pok.mon.mini': _MINI,
    'libretro.other.consoles.uzebox': _UZE,
    'libretro.snk.neo.geo.pocket': _NEO_POCKET,
    'libretro.snk.neo.geo.pocket.color': replace(_NEO_POCKET, content_suffixes=frozenset(('.ngc', '.ngpc', '.npc'))),
    'platform.sega.sg1000': _GEARSYSTEM,
    'platform.atari.5200': _A5200,
    'platform.atari.lynx': _HANDY,
    'platform.nintendo.nes': _FCEUMM,
    'platform.nintendo.snes': _SNES9X,
    'platform.sega.genesis': _GENESIS_PLUS_GX,
    'platform.sega.master.system': _MASTER_SYSTEM,
    'platform.sega.game.gear': replace(_MASTER_SYSTEM, content_suffixes=frozenset(('.gg',))),
    'platform.nintendo.game.boy': _GAME_BOY,
    'platform.nintendo.game.boy.color': replace(_GAME_BOY, content_suffixes=frozenset(('.gbc',))),
    'platform.nintendo.game.boy.advance': _ADVANCE,
    'platform.atari.2600': _VCS,
    'platform.atari.7800': _PROSYSTEM,
    'libretro.nec.pc.engine.turbografx.16': _PCE,
    'libretro.nec.supergrafx': _SUPERGRAFX,
    'libretro.bandai.wonderswan': _WONDERSWAN,
    'libretro.bandai.wonderswan.color': replace(_WONDERSWAN, content_suffixes=frozenset(('.wsc',))),
    'libretro.nintendo.virtual.boy': _VIRTUAL_BOY,
    'libretro.sega.32x': _MARS,
    'libretro.other.handhelds.watara.supervision': _SUPERVISION,
    'libretro.other.handhelds.arduboy': _ARDUBOY,
    'libretro.virtual.consoles.chip.8': _CHIP8,
    'libretro.virtual.consoles.wasm.4': _WASM4,
})

DIRECT_SYSTEMS = tuple(_PROFILES)

# A console can have several individually reviewed players. Keep its original
# profile as the default and the canonical platform ID on all worker requests.
# Only the desktop catalog needs another lookup key.
_ALTERNATES = MappingProxyType({
    'libretro.virtual.consoles.chip.8': (
        _EMUX_CHIP8,
    ),
    'libretro.microsoft.msx': (
        _FMSX,
    ),
    'libretro.bandai.wonderswan': (
        replace(_MESEN2, content_suffixes=frozenset(('.ws',))),
    ),
    'libretro.bandai.wonderswan.color': (
        replace(_MESEN2, content_suffixes=frozenset(('.wsc',))),
    ),
    'libretro.pc.dos': (
        _DOSBOX_X,
    ),
    'platform.atari.st': (
        _HATARI,
        _HATARI2014,
    ),
    'libretro.commodore.amiga': (
        _PUAE2021,
    ),
    'platform.sega.sc3000': (
        replace(_MARS, content_suffixes=_PROFILES['platform.sega.sc3000'].content_suffixes),
    ),
    'platform.nintendo.n64': (
        _MUPEN64PLUS_NEXT,
    ),
    'platform.atari.5200': (
        _XL_5200,
    ),
    'libretro.commodore.commodore.64': (
        _VICE_X64DTV,
        _VICE_X64SC,
        _VICE_XSCPU64,
        _VICE_X128,
    ),
    'platform.atari.lynx': (
        _GEARLYNX,
        _HOLANI,
        _MEDNAFEN_LYNX,
    ),
    'platform.nintendo.ds': (
        _DESMUME2015,
        _DESMUME,
        _NOODS,
    ),
    'libretro.other.handhelds.arduboy': (
        _ARDENS,
    ),
    'libretro.snk.neo.geo.pocket.color': (
        _RACE,
    ),
    'libretro.snk.neo.geo.pocket': (
        replace(_RACE, content_suffixes=frozenset(('.ngp',))),
    ),
    'platform.atari.2600': (
        _TIA,
        _STELLA2023,
        _STELLA,
    ),
    'platform.nintendo.game.boy': (
        _FIXGB,
        _EMUX_GB,
        replace(_MESEN2, content_suffixes=frozenset(('.gb',))),
        _BOYTACEAN,
        _IROGB,
        replace(_JGENESIS, content_suffixes=frozenset(('.gb',))),
        _DOUBLECHERRYGB,
        replace(_ADVANCE, sample_rate_hz=131072, content_suffixes=frozenset(('.gb',))),
        replace(_MESEN_S, content_suffixes=frozenset(('.gb',))),
        _SKYEMU,
        _TGBDUAL,
        _VBAM,
        _SAMEBOY,
        _GEARBOY,
    ),
    'platform.nintendo.game.boy.color': (
        replace(_FIXGB, content_suffixes=frozenset(('.gbc',))),
        replace(_MESEN2, content_suffixes=frozenset(('.gbc',))),
        replace(_BOYTACEAN, content_suffixes=frozenset(('.gbc',))),
        replace(_IROGB, content_suffixes=frozenset(('.gbc',))),
        replace(_JGENESIS, content_suffixes=frozenset(('.gbc',))),
        replace(_DOUBLECHERRYGB, content_suffixes=frozenset(('.gbc',))),
        replace(_ADVANCE, sample_rate_hz=131072, content_suffixes=frozenset(('.gbc',))),
        replace(_MESEN_S, content_suffixes=frozenset(('.gbc',))),
        replace(_SKYEMU, content_suffixes=frozenset(('.gbc',))),
        replace(_TGBDUAL, content_suffixes=frozenset(('.gbc',))),
        replace(_VBAM, content_suffixes=frozenset(('.gbc',))),
        replace(_SAMEBOY, content_suffixes=frozenset(('.gbc',))),
        replace(_GEARBOY, content_suffixes=frozenset(('.gbc',))),
    ),
    'platform.nintendo.game.boy.advance': (
        replace(_MESEN2, content_suffixes=frozenset(('.gba',))),
        replace(_SKYEMU, content_suffixes=frozenset(('.gba',))),
        _METEOR,
        _GPSP,
        replace(_VBAM, content_suffixes=frozenset(('.gba',))),
        _VBA_NEXT,
        _MEDNAFEN_GBA,
    ),
    'libretro.nec.pc.engine.turbografx.16': (
        replace(_MESEN2, content_suffixes=frozenset(('.pce',))),
        replace(_SUPERGRAFX, content_suffixes=frozenset(('.pce',))),
        _GEARGRAFX,
        _MEDNAFEN_PCE,
    ),
    'libretro.nec.supergrafx': (
        replace(_MESEN2, content_suffixes=frozenset(('.sgx',))),
        replace(_GEARGRAFX, content_suffixes=frozenset(('.sgx',))),
        replace(_MEDNAFEN_PCE, content_suffixes=frozenset(('.sgx',))),
    ),
    'platform.nintendo.nes': (
        _FIXNES,
        _EMUX_NES,
        replace(_MESEN2, content_suffixes=frozenset(('.nes',))),
        _RUSTYNES,
        replace(_JGENESIS, content_suffixes=frozenset(('.nes',))),
        _BNES,
        _MESEN,
        _NESTOPIA,
        _QUICKNES,
    ),
    'platform.nintendo.snes': (
        replace(_MESEN2, content_suffixes=frozenset(('.sfc',))),
        _NSIDE_SFC_BALANCED,
        _HIGAN_SFC,
        _BSNES_JG,
        replace(_JGENESIS, content_suffixes=frozenset(('.sfc',))),
        _BSNES,
        _BSNES_HD_BETA,
        _BSNES2014_PERFORMANCE,
        _BSNES2014_BALANCED,
        _BSNES2014_ACCURACY,
        _BSNES_MERCURY_PERFORMANCE,
        _BSNES_MERCURY_BALANCED,
        _BSNES_MERCURY_ACCURACY,
        _BSNES_CPLUSPLUS98,
        _SNES9X2005_PLUS,
        _MEDNAFEN_SNES,
        _SNES9X2002,
        _CHIMERASNES,
        _MESEN_S,
        _SNES9X2010,
        _SNES9X2005,
        _MEDNAFEN_SUPAFAUST,
    ),
    'platform.sega.genesis': (
        _JGENESIS,
        _BLASTEM,
        _CLOWNMDEMU,
        _GX_WIDE,
        replace(_MARS, content_suffixes=_PROFILES['platform.sega.genesis'].content_suffixes),
    ),
    'platform.sega.master.system': (
        _EMUX_SMS,
        _MESEN2,
        replace(_JGENESIS, content_suffixes=frozenset(('.sms',))),
        replace(_BLASTEM, content_suffixes=frozenset(('.sms',))),
        _SMSPLUS,
        _GX_WIDE_8BIT,
        replace(_MARS, content_suffixes=_PROFILES['platform.sega.master.system'].content_suffixes),
        replace(_GEARSYSTEM, content_suffixes=_PROFILES['platform.sega.master.system'].content_suffixes),
    ),
    'platform.sega.game.gear': (
        replace(_MESEN2, content_suffixes=frozenset(('.gg',))),
        replace(_JGENESIS, content_suffixes=frozenset(('.gg',))),
        replace(_BLASTEM, content_suffixes=frozenset(('.gg',))),
        replace(_SMSPLUS, content_suffixes=frozenset(('.gg',))),
        replace(_GX_WIDE_8BIT, content_suffixes=frozenset(('.gg',))),
        replace(_MARS, content_suffixes=_PROFILES['platform.sega.game.gear'].content_suffixes),
        replace(_GEARSYSTEM, content_suffixes=_PROFILES['platform.sega.game.gear'].content_suffixes),
    ),
    'platform.sega.sg1000': (
        replace(_MARS, content_suffixes=_PROFILES['platform.sega.sg1000'].content_suffixes),
        replace(_BLUEMSX, content_suffixes=frozenset(('.sg',))),
        replace(_JGENESIS, content_suffixes=frozenset(('.sg',))),
        replace(_BLASTEM, content_suffixes=frozenset(('.sg',))),
        replace(_GX_WIDE_8BIT, content_suffixes=frozenset(('.sg',))),
        replace(_MASTER_SYSTEM, content_suffixes=_PROFILES['platform.sega.sg1000'].content_suffixes),
    ),
})


def core_profile_for(platform_id: str) -> CoreProfile:
    """Resolve a canonical Library platform without selecting a fallback."""
    if type(platform_id) is not str or platform_id not in _PROFILES:
        raise ValueError('No direct candidate policy for this canonical platform.')
    return _PROFILES[platform_id]


def profiles_for(platform_id: str) -> tuple[CoreProfile, ...]:
    primary = core_profile_for(platform_id)
    return (primary, *_ALTERNATES.get(platform_id, ()))


def route_key(platform_id: str, core_id: str) -> str:
    """Resolve one exact pair. Never infer support from an extension or name."""
    for index, profile in enumerate(profiles_for(platform_id)):
        if type(core_id) is str and core_id == profile.core_id:
            return platform_id if index == 0 else f'{platform_id}@{core_id}'
    raise ValueError('That core is not approved for this console.')


def profile_for_route(route: str) -> CoreProfile:
    if type(route) is not str:
        raise ValueError('Expected a direct player ID.')
    platform, sep, identifier = route.partition('@')
    if not sep:
        return core_profile_for(platform)
    for profile in profiles_for(platform)[1:]:
        if profile.core_id == identifier:
            return profile
    raise ValueError('Unknown direct player for this console.')


def profile_for_artifact(platform_id: str, artifact: PinnedCoreArtifact) -> CoreProfile:
    if type(artifact) is not PinnedCoreArtifact:
        raise TypeError('Expected a pinned core artifact.')
    for profile in profiles_for(platform_id):
        if type(artifact.filename) is str and artifact.filename == profile.filename:
            return profile
    raise ValueError('Pinned core is incompatible with the selected platform.')
