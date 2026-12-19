"""Optional desktop Media Packs. No remote code, configuration or shader installers."""
from dataclasses import dataclass
import fcntl
from hashlib import sha256
import json
from pathlib import Path

from config.paths import data_home
from services import file_guard
from services.artwork.catalog import API, RAW, Index, Target, find_png, png_index, tree, Stopped
from services.artwork.download import free_space
from services.media_paks import GENESIS, NES, SNES, MAX_FRAME_BYTES, frame_dimensions

LICENSES = {
    'catppuccin': 'https://github.com/catppuccin/palette/blob/07d02aa110ef9eb7e7427afca5c73ba9cf7f8ebd/LICENSE',
    'virix': 'https://github.com/libretro/retroarch-assets/blob/dd61d066d981ee34a7dc9ca56d98b78dcaa30855/sounds/Licence.txt',
    'sounds': 'https://creativecommons.org/licenses/by-nc/3.0/us/',
    NES: 'https://github.com/thebezelproject/bezelproject-NES',
    SNES: 'https://github.com/thebezelproject/bezelproject-SNES',
}
# These collections stay with their publisher. A pack size is a guide, not
# a pin. No site downloads, third-party unpackers or account credentials here.
BOX_PACKS = {
    NES: ('655 MB', 'https://emumovies.com/files/file/887-nintendo-entertainment-system-3d-boxes-pack-2265/'),
    SNES: ('1.05 GB', 'https://emumovies.com/files/file/1579-super-nintendo-3d-boxes-pack-no-intro/'),
    GENESIS: ('375 MB', 'https://emumovies.com/files/file/645-sega-genesis-boxes-3d-pack-1218/'),
}
HQ_HELP = 'https://emumovies.com/faq/2-questions-about-the-ftp'
CAT = RAW + 'catppuccin/palette/07d02aa110ef9eb7e7427afca5c73ba9cf7f8ebd/'
VIRIX = RAW + 'libretro/retroarch-assets/dd61d066d981ee34a7dc9ca56d98b78dcaa30855/sounds/'
FLAVORS = {'frappe': ('teal', 182), 'macchiato': ('peach', 222), 'mocha': ('mauve', 244)}
SOUNDS = {'ok': 'Confirm', 'up': 'Rise', 'down': 'Drop', 'cancel': 'Return'}


@dataclass(frozen=True)
class Download:
    url: str
    size: int
    digest: str

    @property
    def name(self):
        return self.digest + Path(self.url).suffix

    def check(self, data):
        if len(data) != self.size or sha256(data).hexdigest() != self.digest:
            raise ValueError('The downloaded file failed verification. Nothing was applied.')
        return data


THEME = Download(CAT + 'palette.json', 83516,
                 '4bc114bb6b3c9a9c9e156564aa84625aef32c5da514d9dd431cf1fcad433a05f')
CUES = {
    'ok': Download(VIRIX + 'ok.ogg', 4884, '57e61f165fcca9a6a68554138a84ec208fef577e9a842e2e319d4b85b9cd3584'),
    'up': Download(VIRIX + 'up.ogg', 4503, 'b3b42f8b5b3e5385bdcff205abdff7d30b539a456270ea80e03d99d8e1040860'),
    'down': Download(VIRIX + 'down.ogg', 4376, '6eab3296c1dd94e777f77a5ad2d076f4dd1f3fa812a80047d80713a6efb0c8be'),
    'cancel': Download(VIRIX + 'cancel.ogg', 4885, '91f3df01bfb3d5f1871aa36d485bb0f7dd24358d8de51efe017f2f4f98ff297c'),
}


def _directory():
    return data_home() / 'retrovault' / 'media' / 'downloads'


def read(item):
    return item.check(file_guard.read(_directory() / item.name, limit=item.size))


def installed(items):
    try:
        return all(read(item) for item in items)
    except (OSError, ValueError):
        return False


def obtain(items, fetch, interrupted=lambda: False):
    # Stage verified data in memory. A partially published set cannot be enabled.
    free_space(_directory())
    pending = []
    for item in items:
        if interrupted():
            raise Stopped('Cancelled.')
        try:
            read(item)
        except FileNotFoundError:
            data, _ = fetch(item.url, item.size, '')
            pending.append((item, item.check(data)))
    if interrupted():
        raise Stopped('Cancelled.')
    with file_guard.directory(_directory(), create=True, lock=fcntl.LOCK_EX) as folder:
        for item, data in pending:
            if folder.info(item.name) is None:
                folder.write(item.name, data, expected=None)
        for item in items:
            item.check(folder.read(item.name, limit=item.size))
    return len(pending)


def extra_themes():
    """Map a fixed set of upstream color tokens. Never parse an external stylesheet."""
    try:
        data = json.loads(read(THEME))
    except (OSError, ValueError):
        return {}
    result = {}
    for flavor, (accent, hue) in FLAVORS.items():
        detail = data[flavor]
        colors = detail['colors']
        result['cat.' + flavor] = (
            detail['name'], 'Catppuccin · ' + colors[accent]['name'] + ' accents',
            colors['crust']['hex'], colors['base']['hex'], colors[accent]['hex'],
            colors['surface1']['hex'], hue, .68)
    return result


# Pinned commit, single public PNG tree and SHA-256 of its ordered (name, blob, size)
# list. Do not download the repository, automatic installer or any .cfg entries.
FRAMES = {
    NES: ('NES', 'e15330d587cbb66cbfc92446434521e0a51774af', '77d3dd5c8fccb75b1044061e89683636d759ce71',
          'c0811479d8d13d453a0a86741dd5a45b53382b7c36f06a5618f2d9993c73481c'),
    SNES: ('SNES', '2917569bdf23d1ed4b50267d783d6b71bf5f6eba', '3386a6794f28c6db6f9cde613f95d579c0c05122',
           'a3e4b705ee9f896db757e5692657751ebcaec219101f2dc0ee8c1e5c2cc4f26e'),
}


def game_frame(target: Target, fetch):
    if target.platform not in FRAMES or not target.key:
        raise ValueError('Select a local NES or SNES game.')
    free_space(_directory())
    system, commit, object_id, digest = FRAMES[target.platform]
    project = 'thebezelproject/bezelproject-' + system
    rows = tree(Index(fetch).get(API + project + '/git/trees/' + object_id, digest), object_id)
    names = [(i.get('path'), i.get('sha'), i.get('size')) for i in rows
             if isinstance(i, dict) and i.get('type') == 'blob' and i.get('mode') == '100644'
             and isinstance(i.get('path'), str) and i['path'].endswith('.png')]
    encoded = json.dumps(names, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    if sha256(encoded).hexdigest() != digest:
        raise ValueError('The Bezel Project list did not match the reviewed collection.')
    prefix = RAW + project + f'/{commit}/retroarch/overlay/GameBezels/{system}/'
    candidates = find_png(png_index(rows, MAX_FRAME_BYTES), target, 'frame', 'The Bezel Project', prefix)
    if not candidates:
        raise ValueError('No exact game frame found. Try a console frame or your own picture in Bezels.')
    asset = candidates[0]
    data, _ = fetch(asset.url, asset.size, '')
    asset.verify(data)
    frame_dimensions(data)
    return data, asset.region
