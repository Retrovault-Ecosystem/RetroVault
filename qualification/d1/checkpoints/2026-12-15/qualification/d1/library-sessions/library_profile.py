"""Pinned cartridge-specific oracles shared by the guest and independent reader."""
from struct import pack, unpack

from verify_fixture_capture import GENESIS_ASPECT, _video_metrics, pcm_metrics, sega_pcm_metrics

NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'
GX = 'platform.sega.genesis'
FPS = {NES: 1008307711 / 16777215, SNES: 21477272 / 357366, GX: 53693175.0 / 262 / 3420}
EXPECTED_RATE = {NES: 48000, SNES: 32040, GX: 44100}
ASPECTS = {name: unpack('=f', pack('=f', ratio))[0]
           for name, ratio in ((NES, 64 / 49), (SNES, 4 / 3), (GX, GENESIS_ASPECT))}
INPUT_MASKS = {'X': 256, 'Z': 1}


def validate_ready(platform, ready):
    if (ready['fps'] != FPS[platform] or ready['source_sample_rate'] != EXPECTED_RATE[platform]
            or ready['sample_rate'] != 48000 or ready['width'] != 256
            or ready['height'] != (192 if platform == GX else 224)):
        raise ValueError('Loaded cartridge timing or geometry differs')


def audio_metrics(platform, raw):
    return (sega_pcm_metrics if platform == GX else pcm_metrics)(raw)


def video_metrics(platform, raw, viewport, volatile, saved):
    if type(volatile) is not int or volatile not in range(4) or saved is not None and (
            type(saved) is not int or saved != 1):
        raise ValueError('Unexpected persistence checkpoint')
    if platform == NES:
        def marker(name, x, y, on):
            return name, x, y, (255 if on else 0,) * 3
        patches = (marker('anchor', 52, 76, True), marker('black', 212, 76, False),
                   marker('volatile-low', 100, 76, volatile & 1),
                   marker('volatile-high', 164, 76, volatile & 2),
                   marker('valid', 68, 140, saved is not None),
                   marker('save-low', 116, 140, (saved or 0) & 1),
                   marker('save-high', 164, 140, (saved or 0) & 2))
        return _video_metrics(raw, viewport, patches)
    if platform not in (SNES, GX):
        raise ValueError('Unknown cartridge platform')
    markers = ((0, 0, 1), (0, 1, 1), (1, 0, 1), (1, 1, 1))
    patches = (('red', 60, 52, (1, 0, 0)), ('green', 188, 52, (0, 1, 0)),
               ('volatile', 60, 164, markers[volatile]),
               ('saved', 188, 164, (int(saved is None), 1, 0)))
    if platform == SNES:
        patches = tuple((name, x, y, tuple(255 * channel for channel in rgb))
                        for name, x, y, rgb in patches)
    return _video_metrics(raw, viewport, patches, (256, 224), ASPECTS[platform].as_integer_ratio(),
                          0, platform, channel_bands=platform == GX)


def buttons(platform, second):
    advance, commit = ('X', 'Z') if platform == NES else ('Z', 'X')
    presses = (advance,) if second else (advance, commit, advance, advance)
    return tuple(key + edge for key in presses for edge in ('_DOWN', '_UP'))


def validate_sram(platform, data):
    if type(data) is not bytes:
        raise ValueError('Missing exact SRAM bytes')
    if platform == GX:
        if data != bytes.fromhex('5256000100fe'):
            raise ValueError('Expected the six modified Genesis bytes')
    elif (platform not in (NES, SNES) or len(data) != 8192 or data[:4] != bytes.fromhex('525601fe')
          or (platform == NES and data[4:] != bytes(8188))):
        raise ValueError('Failed cartridge SRAM capacity, magic, count, complement or NES tail check')
