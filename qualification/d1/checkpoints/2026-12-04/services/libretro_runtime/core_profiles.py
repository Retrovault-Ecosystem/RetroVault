"""Reviewed Libretro system metadata and cartridge candidate policy."""

from dataclasses import dataclass, replace
from enum import Enum
from types import MappingProxyType

from .abi import FCEUMM_GAMEPAD, RETRO_DEVICE_JOYPAD, RETRO_DEVICE_TYPE_SHIFT
from .core_acquisition import PinnedCoreArtifact
from .launch_boundary import hex_digest
from .models import SOURCE_COMMIT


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
    sample_rate_hz: int
    port_zero_device: int

    @property
    def filename(self) -> str:
        return f'{self.core_id}_libretro.so'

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
    ) -> None:
        """Compare bounded ABI observations after artifact and build checks."""
        if (type(library_name) is not str or library_name != self.library_name
                or type(valid_extensions) is not str or valid_extensions != self.advertised_extensions
                or need_fullpath is not (self.content_mode is NativeContentMode.FULL_PATH)
                or block_extract is not False
                or type(sample_rate) not in (int, float) or sample_rate != self.sample_rate_hz):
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
    content_suffixes=frozenset(('.bin', '.gen', '.md')),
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
_PROFILES = MappingProxyType({
    'platform.nintendo.nes': _FCEUMM,
    'platform.nintendo.snes': _SNES9X,
    'platform.sega.genesis': _GENESIS_PLUS_GX,
    'platform.sega.master.system': _MASTER_SYSTEM,
})


def core_profile_for(platform_id: str) -> CoreProfile:
    """Resolve a canonical Library platform without selecting a fallback."""
    if type(platform_id) is not str or platform_id not in _PROFILES:
        raise ValueError('No direct candidate policy for this canonical platform.')
    return _PROFILES[platform_id]
