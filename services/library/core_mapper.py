from services.presentation.platform_policy import (
    PlatformPresentationPolicyRegistry,
)
from services.emulators.models import ATARI_ST, ATARI_XL, DIRECT_PLATFORMS, JAGUAR, NDS, NEO_GEO, SC3000
from services.libretro_runtime.core_profiles import core_profile_for


# Supplement missing RVDB cartridge routes using the Systems page's
# platform IDs. Only unambiguous, profiled cartridges get a Library route.
# Do not infer support from file types advertised by a shared core.
_SUPPLEMENTAL_IDS = frozenset(
    platform
    for platform, title in DIRECT_PLATFORMS
    if platform.startswith('libretro.') or platform in (ATARI_ST, ATARI_XL, JAGUAR, NDS, SC3000)
)


def _supplemental_routes():
    routes = {}
    for platform, title in DIRECT_PLATFORMS:
        if platform not in _SUPPLEMENTAL_IDS:
            continue
        for suffix in core_profile_for(platform).content_suffixes:
            # These formats have multiple owners. Resolve each from
            # the bytes and applicable folder rules in the Library scanner.
            if suffix in ('.bin', '.sna', '.prg'):
                continue
            if suffix in routes:
                raise ValueError(f'Ambiguous Library extension {suffix}')
            routes[suffix] = (title, platform)
    return routes


SUPPLEMENTAL_ROUTES = _supplemental_routes()


# Historical Library display-name compatibility.
#
# Public CoreMapper.get_core(platform) behavior is preserved. The
# values are now canonical RVDB platform identities rather than an
# independent platform->core policy table.
PLATFORM_ALIASES = {
    "Nintendo Entertainment System":
        "platform.nintendo.nes",

    "NES":
        "platform.nintendo.nes",

    "Super Nintendo":
        "platform.nintendo.snes",

    "Super Nintendo Entertainment System":
        "platform.nintendo.snes",

    "SNES":
        "platform.nintendo.snes",

    "Sega Genesis":
        "platform.sega.genesis",

    "Genesis":
        "platform.sega.genesis",

    "Nintendo 64":
        "platform.nintendo.n64",

    "Arcade":
        "platform.arcade",
    'Game Gear': 'platform.sega.game.gear',
    'Sega Game Gear': 'platform.sega.game.gear',
    'Master System': 'platform.sega.master.system',
    'Sega Master System': 'platform.sega.master.system',
    'SG-1000': 'platform.sega.sg1000',
    'Sega SG-1000': 'platform.sega.sg1000',
    'Game Boy': 'platform.nintendo.game.boy',
    'Nintendo Game Boy': 'platform.nintendo.game.boy',
    'Game Boy Color': 'platform.nintendo.game.boy.color',
    'Nintendo Game Boy Color': 'platform.nintendo.game.boy.color',
    'Game Boy Advance': 'platform.nintendo.game.boy.advance',
    'Nintendo Game Boy Advance': 'platform.nintendo.game.boy.advance',
    'Atari 2600': 'platform.atari.2600',
    'Atari 5200': 'platform.atari.5200',
    'Atari 7800': 'platform.atari.7800',
    'Atari Lynx': 'platform.atari.lynx',
}


def _libretro_filename(
    core_identity,
):
    core_identity = str(
        core_identity
        or ""
    ).strip()

    if not core_identity:
        return ""

    return (
        f"{core_identity}_libretro.so"
    )


# Compatibility export retained for existing consumers/tests that
# import CORE_MAP directly. It is derived from canonical authority;
# it is no longer an independent source of platform/core truth.
CORE_MAP = {
    platform_name: _libretro_filename(
        (
            PlatformPresentationPolicyRegistry
            .compatible_core_identities(
                platform_id
            )
            or ("",)
        )[0]
    )
    for platform_name, platform_id
    in PLATFORM_ALIASES.items()
}


class CoreMapper:

    def get_core(
        self,
        platform,
    ):
        if not isinstance(platform, str):
            return ""
        if platform == NEO_GEO:
            return _libretro_filename('fbneo')
        if platform in _SUPPLEMENTAL_IDS:
            return core_profile_for(platform).filename
        platform_id = (
            platform if platform in PlatformPresentationPolicyRegistry.canonical_platform_ids()
            else PLATFORM_ALIASES.get(platform, "")
        )

        if not platform_id:
            return ""

        cores = (
            PlatformPresentationPolicyRegistry
            .compatible_core_identities(
                platform_id
            )
        )

        # CoreMapper historically selected exactly one core. Preserve
        # that behavior only when canonical authority has exactly one
        # compatible core. Multiple-core policy must be chosen at a
        # higher explicit policy boundary rather than silently here.
        if len(cores) != 1:
            return ""

        return _libretro_filename(
            cores[0]
        )
