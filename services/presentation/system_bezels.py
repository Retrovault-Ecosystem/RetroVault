"""Built-in surrounds for intact Arcade and Neo Geo sets played by RetroArch."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from config.paths import APP_ROOT
from services import file_guard
from services.emulators.models import NEO_GEO

ARCADE = 'platform.arcade'
_RENDERER = 'shaders/retrovault/system-bezels/Classic.slang'
_RENDERER_SHA = '1184aac4e765c81d832705f6db488c2e9f583453d19f6a112428bca33c31b9e7'


def _checked(path, digest, maximum):
    data = file_guard.read(path, limit=maximum, single=False)
    if sha256(data).hexdigest() != digest:
        raise ValueError('The built-in system bezel has changed. Repair it or turn it off in Media → Bezels.')
    return data


@dataclass(frozen=True)
class SystemBezel:
    label: str
    design: str
    picture: str
    opening: tuple[int, int, int, int]
    picture_sha: str
    preset_sha: str

    @property
    def preset(self):
        return (APP_ROOT / 'retrovault' / self.picture).with_suffix('.slangp')

    def verified_picture(self):
        root = APP_ROOT / 'retrovault'
        _checked(root / _RENDERER, _RENDERER_SHA, 16384)
        _checked(self.preset, self.preset_sha, 2048)
        return _checked(root / self.picture, self.picture_sha, 4 * 1024 * 1024)


SYSTEM_BEZELS = {
    ARCADE: SystemBezel(
        'Arcade', 'Arcade cabinet', 'arcade/classic/RetroVault_Arcade_Classic.png',
        (270, 62, 1132, 675),
        'e14e6dbba5641afa93b9b0126709ee064eabc3fd62c86478e38ebf7c4ec13878',
        'fbd2afd4d90568d49a5ca6c6dc654e41a427e2db31208d712bb8ee0bba8b1210'),
    NEO_GEO: SystemBezel(
        'Neo Geo', 'Neo Geo AES', 'neo-geo/classic/RetroVault_Neo_Geo_Classic.png',
        (272, 70, 1128, 632),
        '0d4c2955190beeaf5725fb4cbd1bf57a6d03ba38b01a9e2b9c3a1e2a53d62c40',
        '5858c148f37aeaf9987623ba79470cf5b05427b080b98e2fc836df04ee54b78e'),
}


def system_frame(config, platform):
    """An absent choice means factory default. An explicit empty choice opts out."""
    media = (config or {}).get('media_paks', {})
    frames = media.get('frames', {}) if isinstance(media, dict) else None
    if not isinstance(frames, dict) or platform not in SYSTEM_BEZELS:
        return ''
    return 'classic' if frames.get(platform, 'classic') == 'classic' else ''


def session_bezel(platform, shader):
    """Only a verified built-in preset should change the player's viewport."""
    if not shader:
        return False
    for key, bezel in SYSTEM_BEZELS.items():
        if Path(shader) == bezel.preset:
            if key != platform:
                raise ValueError('Choose the system bezel for this game.')
            bezel.verified_picture()
            return True
    return False
