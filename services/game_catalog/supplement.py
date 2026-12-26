"""Additional title facts. Source links are citations only, never download targets."""
from hashlib import sha256
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from .readers import blob_id

TITLE_LIST = '5fc4e3462520a897cd692476587cb2f2748de45bd5fdf484100036e798255401'
SOFTWARE_NAMES = 'MAME game lists'


def _facts():
    with Path(__file__).with_name('platform_names.json').open('rb') as stream:
        data = stream.read(512 << 10)
    if sha256(data).hexdigest() != TITLE_LIST:
        raise ValueError('The additional game lists changed.')
    return json.loads(data)


def tic_games():
    """The released-games section excludes tools, works in progress, tech and music."""
    return _facts()['libretro.virtual.consoles.tic.80']['matched_release_names']


def platform_names():
    """Additional systems and releases, with source information for each list."""
    for system, fields in _facts().items():
        if system != SOFTWARE_NAMES:
            yield system, fields['source'], fields['titles']


def software_names():
    """Reviewed game titles only. Never follow a URL or import any ROM clause."""
    source = _facts()[SOFTWARE_NAMES]
    if source['url'] != f'https://github.com/mamedev/mame/tree/{MAME}/hash':
        raise ValueError('Different software list snapshot.')
    seen = set()
    for row in source['lists']:
        name = row['name']
        if (name in seen or not re.fullmatch('[a-z0-9_]+', name)
                or not re.fullmatch('[0-9a-f]{40}', row['blob'])):
            raise ValueError('Invalid extra software list identity.')
        seen.add(name)
        yield row['system'], name, row['games']

# MAME's CC0 software lists. Names, publishers and years are descriptive.
MAME = '67088a4f536c9686c9f8491bb53133db18ee30b5'
SOFTWARE = {
    'pcw': ('libretro.amstrad.pcw', 74019, '364e5d4377f40b148783c06b95eea089251f8286'),
    'mac_flop_orig': ('libretro.apple.macintosh.ii', 199552, '966428454b7b23b10ec49fb90faabebf7a5f0358'),
    'mac_hdflop': ('libretro.apple.macintosh.ii', 329807, 'f493d9e405987fb2107321f1db6cae4867573328'),
    'cbm2_cart': ('libretro.commodore.cbm.ii', 3435, '9b5d1d3b4554f037fd7f046f90b2fc400b655dcb'),
    'cbm2_flop': ('libretro.commodore.cbm.ii', 55868, 'e40fc9683359e7b88ebe76a7beb5234e2051a710'),
    'msxr_cart': ('libretro.microsoft.msx.turbo.r', 4573, 'd9d8854f12714470b8e7c0121c18ed0f0a736399'),
    'msxr_flop': ('libretro.microsoft.msx.turbo.r', 58329, '0d73bdc6d64e572bd6f2d769cdcb8228edd72c91'),
    'ibm5150': ('libretro.pc.ibm.pc.xt.at', 825677, 'fa800b36b18053a1b1ae2de68cfbe47284d4e22b'),
    'ibm5170': ('libretro.pc.ibm.pc.xt.at', 1162338, '5830e2e75ba098ffc34ff6a588a743f9cf7ee6f8'),
    'ibm5170_cdrom': ('libretro.pc.ibm.pc.xt.at', 456764, '516826afa4031ed5eb077dd9f25c70378120e819'),
    'p2000_cart': ('libretro.philips.p2000t', 19743, '0ec513d250f8ebbf5e3d2e0f4321275681646d09'),
    'p2000_cass': ('libretro.philips.p2000t', 80636, '2df726592d969f60f259a0cc571b2c71f55550b2'),
    'galaxy': ('libretro.other.computers.galaksija', 24085, '0467ae84f6e38b2bb202e7b42ad97a106b56b1ac'),
    'myvision': ('libretro.other.consoles.my.vision', 10839, '90014ea6191051893f636aa92e4edc7e8a4029fa'),
    'nes': ('platform.nintendo.nes', 3765282, '1ab3f0ec82591d2811b6a37a1b372f017cb627e8'),
    'nes_ade': ('platform.nintendo.nes', 3700, '82bca609bfbfde92167989cbcd244c6e53d6c9d2'),
    'nes_kstudio': ('platform.nintendo.nes', 1696, '510be7da2fa01c080bbcc2da3d3d8d736518db61'),
    'nes_ntbrom': ('platform.nintendo.nes', 1551, '3471cf97bf02ac5915384a057fa50175a1559d17'),
    'snes': ('platform.nintendo.snes', 2844508, 'f79a83fcb98ddb1436e2442467ad7b94215385ea'),
    'megadriv': ('platform.sega.genesis', 1656967, '146cce8dcd4b5ea30a46e776a894c41b07b73e4b'),
    'sms': ('platform.sega.master.system', 350461, '5410f81bc8e1900375d076f2f7ee42ee852c2c48'),
    'megaduck': ('libretro.other.handhelds.mega.duck', 19244, 'fd67e1a70a7f3eff4d97451a3064e622b212e6b2'),
    'gameboy': ('platform.nintendo.game.boy', 1136489, '7bde7c1564e808fd291a2068f3b9e56cc1fa5a3e'),
}

# Individual game ports in the pinned Libretro core-info snapshot
# 949b1ff9db5ff6790e78c874c6a16dbe5cf3bb21. Never equate a clone with an original.
PORTS = {
    'libretro.bandai.tamagotchi.p1': 'Tamagotchi P1',
    'libretro.game.engines.doom.3': 'Doom 3',
    'libretro.game.engines.duke.nukem.3d': 'Duke Nukem 3D',
    'libretro.game.engines.sdlpal': 'The Legend of Sword and Fairy',
    'libretro.game.ports.2048': '2048',
    'libretro.game.ports.anarch': 'Anarch',
    'libretro.game.ports.cruzes': 'Cruzes',
    'libretro.game.ports.dungeon.crawl.stone.soup': 'Dungeon Crawl Stone Soup',
    'libretro.game.ports.gong': 'Gong',
    'libretro.game.ports.minecraft.craft': 'Craft',
    'libretro.game.ports.pascal.pong': 'Pascal Pong',
    'libretro.game.ports.super.bros.war': 'Super Bros War',
    'libretro.game.ports.syobon.action': 'Open Syobon Action',
    'libretro.game.ports.the.powder.toy': 'The Powder Toy',
    'libretro.game.ports.tyrian': 'OpenTyrian',
}


# Libretro publishes these as No-Intro lists rather than binary databases.
MOBILE = {
    'Mobile - Palm OS': ('libretro.mobile.palm.os', 123788, 'c404d711945822524cc4afa46e0eae8b035c52d8'),
    'Mobile - Symbian': ('libretro.mobile.nokia.n.gage.symbian', 3735, '06644a21dccf792266530609ad313120dca921b5'),
}


def _checked(name, path, pins):
    _, size, blob = pins[name]
    if path.is_symlink() or path.stat().st_size != size:
        raise ValueError(f'Incorrect {name} title list size.')
    data = path.read_bytes()
    if blob_id(data) != blob or b'<!ENTITY' in data:
        raise ValueError(f'Incorrect {name} title list identity.')
    return data


def mobile_names(name, path):
    data = _checked(name, path, MOBILE).decode('utf-8')
    # Read only the top-level game labels, never any path from a ROM clause.
    for label in re.findall(r'^game \(\s*name "([^"\r\n]+)"', data, re.M):
        if label.split(' (')[0] not in ('16 MB Expansion Card', 'PalmPak Productivity Card',
                                         'Palm Tungsten E and Tungsten T3 Demo', 'GameboyEMU'):
            yield label


def software(name, path):
    data = _checked(name, path, SOFTWARE)
    root = ElementTree.fromstring(data)
    if root.tag != 'softwarelist':
        raise ValueError('Expected a software list.')
    for item in root.findall('software'):
        sgb = name == 'gameboy' and any(feature.get('name') == 'enhancement' and
                                        feature.get('value') == 'sgb' for feature in item.iter('feature'))
        yield (item.findtext('description', ''), item.findtext('year', ''), item.findtext('publisher', ''), sgb)
