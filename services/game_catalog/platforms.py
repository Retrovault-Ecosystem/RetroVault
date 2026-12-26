"""Only explicit, same-system links may associate outside artwork with a Library game."""
import re
import unicodedata

from services.artwork.catalog import REGIONS
from services.retroarch.system_index import FAMILIES

# A VM configuration, a disk hosting a program and a standalone core are
# never equivalent to individual game files, even when their names match.
RVVM = 'libretro.other.computers.rvvm'
OBERON = 'libretro.other.computers.oberon.risc'
MCSOFTSERVE = 'libretro.other.computers.mcsoftserve'
DISCOVERY_ONLY = frozenset((RVVM, OBERON, MCSOFTSERVE))

# Keep independent catalog systems when the two definitions have different scopes.
# For example, Neo Geo AES, MVS and CD are distinct editions.
PLATFORMS = {
    '3DO Interactive Multiplayer': 'libretro.other.consoles.3do',
    'Amstrad CPC': 'libretro.amstrad.cpc',
    'Amstrad GX4000': 'libretro.amstrad.gx4000',
    'Apple II': 'libretro.apple.apple.ii',
    'Arcade': 'platform.arcade',
    'Arduboy': 'libretro.other.handhelds.arduboy',
    'Atari 2600': 'platform.atari.2600',
    'Atari 5200': 'platform.atari.5200',
    'Atari 7800': 'platform.atari.7800',
    'Atari 800': 'platform.atari.8.bit.computers',
    'Atari Jaguar': 'platform.atari.jaguar',
    'Atari Jaguar CD': 'libretro.atari.jaguar.cd',
    'Atari Lynx': 'platform.atari.lynx',
    'Atari ST': 'platform.atari.st',
    'BBC Microcomputer System': 'libretro.other.computers.acorn.bbc.micro',
    'Casio Loopy': 'libretro.casio.loopy',
    'Casio PV-1000': 'libretro.casio.pv.1000',
    'Coleco ADAM': 'libretro.coleco.adam',
    'ColecoVision': 'libretro.coleco.colecovision',
    'Commodore 128': 'libretro.commodore.commodore.128',
    'Commodore 64': 'libretro.commodore.commodore.64',
    'Commodore Amiga': 'libretro.commodore.amiga',
    'Commodore Amiga CD32': 'libretro.commodore.amiga.cd32',
    'Commodore CDTV': 'libretro.commodore.amiga.cdtv',
    'Commodore PET': 'libretro.commodore.pet',
    'Commodore Plus 4': 'libretro.commodore.plus.4',
    'Commodore VIC-20': 'libretro.commodore.vic.20',
    'Elektor TV Games Computer': 'libretro.other.computers.elektor.tv.games.computer',
    'Elektronika BK': 'libretro.other.computers.elektronika.bk.0010.0011',
    'Emerson Arcadia 2001': 'libretro.other.consoles.emerson.arcadia.2001',
    'Enterprise': 'libretro.other.computers.enterprise.128',
    'Entex Adventure Vision': 'libretro.other.consoles.entex.adventure.vision',
    'Epoch Super Cassette Vision': 'libretro.epoch.super.cassette.vision',
    'Fairchild Channel F': 'libretro.other.consoles.fairchild.channel.f',
    'Funtech Super Acan': 'libretro.other.consoles.funtech.super.acan',
    'GCE Vectrex': 'libretro.other.consoles.gce.vectrex',
    'GamePark GP32': 'libretro.other.handhelds.gamepark.gp32',
    'Hartung Game Master': 'libretro.other.handhelds.hartung.game.master',
    'Interton VC 4000': 'libretro.other.consoles.interton.vc.4000',
    'MS-DOS': 'libretro.pc.dos',
    'Magnavox Odyssey 2': 'libretro.philips.odyssey.videopac',
    'Mattel HyperScan': 'libretro.mattel.hyperscan',
    'Mattel Intellivision': 'libretro.mattel.intellivision',
    'Mega Duck': 'libretro.other.handhelds.mega.duck',
    'Microsoft MSX': 'libretro.microsoft.msx',
    'Microsoft MSX2': 'libretro.microsoft.msx2',
    'Microsoft MSX2+': 'libretro.microsoft.msx2.plus',
    'Microsoft Xbox': 'libretro.microsoft.xbox',
    'Microsoft Xbox 360': 'libretro.microsoft.xbox.360',
    'NEC PC-8801': 'libretro.nec.pc.88',
    'NEC PC-9801': 'libretro.nec.pc.98',
    'NEC PC-FX': 'libretro.nec.pc.fx',
    'NEC TurboGrafx-16': 'libretro.nec.pc.engine.turbografx.16',
    'NEC TurboGrafx-CD': 'libretro.nec.pc.engine.cd.turbografx.cd',
    'Nintendo 3DS': 'platform.nintendo.3ds',
    'Nintendo 64': 'platform.nintendo.n64',
    'Nintendo 64DD': 'libretro.nintendo.nintendo.64dd',
    'Nintendo DS': 'platform.nintendo.ds',
    'Nintendo Entertainment System': 'platform.nintendo.nes',
    'Nintendo Famicom Disk System': 'libretro.nintendo.famicom.disk.system',
    'Nintendo Game & Watch': 'libretro.other.handhelds.game.watch',
    'Nintendo Game Boy': 'platform.nintendo.game.boy',
    'Nintendo Game Boy Advance': 'platform.nintendo.game.boy.advance',
    'Nintendo Game Boy Color': 'platform.nintendo.game.boy.color',
    'Nintendo GameCube': 'platform.nintendo.gamecube',
    'Nintendo Pokemon Mini': 'libretro.nintendo.pok.mon.mini',
    'Nintendo Satellaview': 'libretro.nintendo.satellaview',
    'Nintendo Switch': 'libretro.nintendo.nintendo.switch',
    'Nintendo Virtual Boy': 'libretro.nintendo.virtual.boy',
    'Nintendo Wii': 'platform.nintendo.wii',
    'Nintendo Wii U': 'platform.nintendo.wii.u',
    'Nokia N-Gage': 'libretro.mobile.nokia.n.gage.symbian',
    'Nuon': 'libretro.other.consoles.vm.labs.nuon',
    'OpenBOR': 'libretro.game.engines.openbor',
    'PC Engine SuperGrafx': 'libretro.nec.supergrafx',
    'PICO-8': 'libretro.virtual.consoles.pico.8',
    'Philips CD-i': 'libretro.philips.cd.i',
    'Philips Videopac+': 'libretro.philips.videopac.plus',
    'Pioneer LaserActive': 'libretro.other.consoles.pioneer.laseractive',
    'RCA Studio II': 'libretro.other.consoles.rca.studio.ii',
    'SAM Coupé': 'libretro.other.computers.sam.coup',
    'SNK Neo Geo AES': 'libretro.snk.neo.geo',
    'SNK Neo Geo CD': 'libretro.snk.neo.geo.cd',
    'SNK Neo Geo Pocket': 'libretro.snk.neo.geo.pocket',
    'SNK Neo Geo Pocket Color': 'libretro.snk.neo.geo.pocket.color',
    'Sammy Atomiswave': 'libretro.arcade.sammy.atomiswave',
    'ScummVM': 'libretro.game.engines.scummvm',
    'Sega 32X': 'libretro.sega.32x',
    'Sega CD': 'libretro.sega.sega.cd.mega.cd',
    'Sega Dreamcast': 'platform.sega.dreamcast',
    'Sega Dreamcast VMU': 'libretro.sega.dreamcast.vmu',
    'Sega Game Gear': 'platform.sega.game.gear',
    'Sega Genesis': 'platform.sega.genesis',
    'Sega Hikaru': 'libretro.sega.hikaru',
    'Sega Master System': 'platform.sega.master.system',
    'Sega Model 1': 'libretro.sega.model.1',
    'Sega Model 2': 'libretro.sega.model.2',
    'Sega Model 3': 'libretro.sega.model.3',
    'Sega Naomi': 'libretro.sega.naomi',
    'Sega Naomi 2': 'libretro.sega.naomi.2',
    'Sega Pico': 'libretro.sega.pico',
    'Sega SC-3000': 'platform.sega.sc3000',
    'Sega SG-1000': 'platform.sega.sg1000',
    'Sega ST-V': 'libretro.sega.st.v',
    'Sega Saturn': 'platform.sega.saturn',
    'Sharp X1': 'libretro.sharp.x1',
    'Sharp X68000': 'libretro.sharp.x68000',
    'Sinclair ZX Spectrum': 'libretro.sinclair.zx.spectrum',
    'Sinclair ZX-81': 'libretro.sinclair.zx81',
    'Sony PSP': 'libretro.sony.playstation.portable',
    'Sony Playstation': 'libretro.sony.playstation',
    'Sony Playstation 2': 'libretro.sony.playstation.2',
    'Sony Playstation 3': 'libretro.sony.playstation.3',
    'Sony Playstation 4': 'libretro.sony.playstation.4',
    'Sony Playstation Vita': 'libretro.sony.playstation.vita',
    'Sony PocketStation': 'libretro.sony.pocketstation',
    'Spectravideo': 'libretro.other.computers.spectravideo.svi.318.328',
    'Super Nintendo Entertainment System': 'platform.nintendo.snes',
    'Tiger Game.com': 'libretro.other.handhelds.tiger.game.com',
    'Uzebox': 'libretro.other.consoles.uzebox',
    'VTech CreatiVision': 'libretro.vtech.creativision',
    'VTech V.Smile': 'libretro.vtech.v.smile',
    'WASM-4': 'libretro.virtual.consoles.wasm.4',
    'Watara Supervision': 'libretro.other.handhelds.watara.supervision',
    'WonderSwan': 'libretro.bandai.wonderswan',
    'WonderSwan Color': 'libretro.bandai.wonderswan.color',
}


def _label(family, title):
    if family in ('Nintendo', 'Sega', 'NEC', 'Sony', 'Casio', 'Atari', 'Amstrad', 'SNK', 'Microsoft', 'Commodore'):
        if not title.startswith(family) and family not in title:
            return family + ' ' + title
    return title


SYSTEMS = {key: (_label(family, title), family, category)
           for family, group in FAMILIES.items() for title, category, key, _, _, _ in group}
REPOSITORIES = {db: key for group in FAMILIES.values() for _, _, key, _, names, _ in group for db in names}


def external_key(name):
    """Browse all additional systems. An unfamiliar name never implies compatibility."""
    if name in PLATFORMS:
        return PLATFORMS[name]
    if name == 'Game Wave Family Entertainment System':
        name = 'GameWave'
    from hashlib import sha256
    return 'catalog.' + sha256(name.encode('utf-8')).hexdigest()[:20]


def clean_text(value, limit=300):
    if not isinstance(value, str) or len(value) > 4000:
        return ''
    # Some published titles include layout markers. Remove only these
    # non-printing marks, never arbitrary controls or directional overrides.
    text = ' '.join(value.translate(_LAYOUT).split())
    if len(text) > limit or not text.isprintable():
        return ''
    return text


_LAYOUT = str.maketrans('', '', '\xad\u200b\u200e\u200f')


def match_name(value):
    """Fold typography and sorting articles, retaining all words, digits and qualifiers."""
    text = unicodedata.normalize('NFKC', value).casefold()
    text = text.replace('’', "'").replace('‘', "'").replace('–', '-').replace('—', '-')
    article = re.fullmatch(r'(.+),\s*(the|an|a)(\s*[:-].*)?', text)
    if article:
        text = article[2] + ' ' + article[1] + (article[3] or '')
    text = text.replace('&', ' and ').replace("'", '')
    return ' '.join(re.sub(r'[^\w+#%]+|_', ' ', text).split())


def search_name(value):
    """Accent-insensitive for finding titles only. Never use a search result to identify a game."""
    return ''.join(ch for ch in unicodedata.normalize('NFKD', value.casefold())
                   if not unicodedata.combining(ch) and ch.isalnum())


# Limit stripping to well-identified region, revision and language tags. A game
# with a different subtitle, demo, mod, hack or unrecognized tag stays distinct.
_MARKET = frozenset(REGIONS)
_LANG = frozenset('en fr de es it ja nl sv da fi no pt ru zh ko pl he el tr cs ar hu sk ca ro vi hr uk bg id th'.split())
_TAG = re.compile(r'\s+\(([^()]{1,120})\)$')
_VERSION = re.compile(r'(?:(?:rev|revision|ver\.?) [a-z0-9]{1,6}|v\d+(?:\.\d+){1,3}|disc \d+|disk \d+|side [a-e])', re.I)


def release_name(value):
    value = value.strip()
    while found := _TAG.search(value):
        raw = found[1].casefold()
        parts = {t.strip() for t in raw.split(',')}
        if not (parts <= _MARKET or parts <= _LANG or _VERSION.fullmatch(raw)):
            break
        value = value[:found.start()].rstrip()
    return value


_DUMP = re.compile(r'\s*\[[^\[\]\r\n]{1,96}\]')
_TOSEC = re.compile(r'\s*\((?:[12][0-9xX-]{3,9}|----|\d{2}-\d{2}-\d{4})\)(?=\s*\()')
_MOBILE = re.compile(r' \([a-f0-9]{8}\)\.jar$', re.I)
_PROFILE = re.compile(r' \(?(?:CLDC|MIDP|MIDlet|DoJa|IMP|CDC)[- ][^()]*\)?$', re.I)


def _mobile_title(name):
    """Drop a J2ME file checksum, profile, version and publisher, from the right.

    Parentheses in the publisher were common. Never cut a name at its first
    bracket, or apply this filename convention to a different system.
    """
    found = _MOBILE.search(name)
    if not found:
        return name
    text = _PROFILE.sub('', name[:found.start()]).strip()
    # Some lists omit the CLDC profile or include only a file checksum.
    rest = text
    for _ in range(2):
        if len(rest) < 3 or not rest.endswith(')'):
            return text or name
        depth = 0
        for i in range(len(rest) - 1, 0, -1):
            depth += (rest[i] == ')') - (rest[i] == '(')
            if depth == 0:
                break
        if depth or rest[i-1] != ' ':
            return text or name
        rest = rest[:i].rstrip()
    return rest or text or name


_META = re.compile(r'(?:set [0-9]+|rev(?:ision)? [\w.]+|v[0-9]+(?:\.[0-9]+)*[a-z]?|unl|ntsc|pal|'
                   r'disc [0-9]+|side [a-z0-9]+|[0-9]+[km]|[0-9]+k min|aga|ocs|ecs|us|jp|eu|uk|'
                   r'demo|beta|proto|sample|prototype|aftermarket|pirate|alt|unlicensed|bios|hack|'
                   r'rev [^()]+|[0-9]{4}-[0-9]{2}-[0-9]{2})', re.I)
_MOD = re.compile(r'(?i)(?:\((?:proto|prototype|pirate|alpha|beta|sample|demo|hack|aftermarket|'
                  r'unlicensed|unl|bootleg|alt(?:ernate)?|baddump|promo|preview|trainer|remix|'
                  r'reproduction|kiosk|translation|translated|pirated)\b|\[(?!\!])|'
                  r'\([^()]*[, ](?:bootleg|prototype|hack|alt|trainer|pirate|beta|demo|translated)\b|'
                  r'(?:^| )(?:hack|bootleg|prototype)(?: |$))')
_SPECIAL = re.compile(r'(?i)(?:\b(?:demo|beta|prototype|bootleg|pirate|unlicensed|hack|'
                      r'alternate|trainer)(?: disc| version| build)?$|'
                      r'\b(?:demo disc|promotional demo|sample disc|demo version)\b|'
                      r'\((?:[^()]*[, ])?(?:set \d+|rev(?:ision)?[. ]+[a-z0-9]|v\d+[.-]\d|'
                      r'(?:alpha|beta|bootleg|pirate|proto(?:type)?|demo|hack|alt)[_?])|'
                      r'\((?:world|usa|japan|europe|asia) [0-9]{4,}|'
                      r'\(\d{2}[/_]\d{2}[/_]\d{2,4}\))')


def title_family(value, collection):
    """Group dump annotations for browsing; they never authorize a cover transfer."""
    if collection == 'Mobile - J2ME':
        return _mobile_title(value)
    text = value
    if match := _TOSEC.search(text):
        text = text[:match.start()]
    text = _DUMP.sub('', text).strip()
    for item in re.finditer(r'\s*\(([^()]{1,120})\)', text):
        tag = item[1].casefold()
        parts = {word.strip() for word in tag.split(',')}
        if parts <= _MARKET or parts <= _LANG or _META.fullmatch(tag):
            if text[:item.start()].strip():
                text = text[:item.start()].strip()
                break
    return text or value


def alternate_edition(name):
    return bool(_MOD.search(name) or _SPECIAL.search(release_name(name)))


_ART_EDITION = re.compile(
    r'(?i)\((?:[^()]*[, ])?(?:rev(?:ision)?[. ]+[a-z0-9]|ver(?:sion)?[. ]+[a-z0-9]|'
    r'v[\d]+[.-][\d]|(?:old|new|older|newer|first|second|special|us|final) ver|'
    r'disc \d|disk \d|side [a-z\d]|set \d|playchoice[- ]|mega-tech|'
    r'demo\b|bootleg\b|prototype\b|alt(?:ernate)?\b)|'
    r'\b(?:special|limited|collector.s|deluxe|anniversary|ultimate|bonus|remastered) edition$')

_PRINTING = re.compile(
    r'(?i)(?:\b(?:édition|edition|edición|edizione|remastered|remaster|reissue|re-release)\b|'
    r'\b(?:rev(?:ision)?|ver(?:sion)?)[. ]+(?:prg[- ]*)?(?:\d\w*|[a-z])\b|'
    r'\b(?:trial|promo(?:tional)?|alpha|preview|pre[- ]release|kiosk|alternate|sample|prototype)'
    r'(?: disc| build| version| release| copy)$|(?:^| )v\d+\.\d+[a-z\d.]*$)')
_DUMP_REVISION = re.compile(
    r'(?i)\s+(?:rev(?:ision)?|ver(?:sion)?)[. ]+(?:prg[- ]*)?(?:\d\w*|[a-z])$')

# A provider may label a sample disc, magazine or accessory as Box - Front.
# Match the release context, never just a word like "magazine" or "demo" in
# a genuine title such as Golf Magazine Presents or Doko Demo Issho.
_EXTRA_MEDIA = re.compile(
    r'(?i)(?:\b(?:sampler|demo(?:nstration)?|promotion(?:al)?|cover|service|bonus)\s+(?:dis[ck]|cd|dvd)\b|'
    r'\b(?:games?|interactive|infocom|cd)\s+sampler\b|\b(?:bonus content|sampler|preview trailer|'
    r'preview movies|playable preview|first preview|audio diagnostics|promotion-ban)$|'
    r'\b(?:euro|joypad|kids)\s+demo\b|\b(?:demo collection|interactive demo|promotion-ban)\b|'
    r'^(?:live! )?3do magazine\b|^official (?:sega dreamcast|xbox) magazine\b|'
    r'^(?:the )?official (?:uk )?playstation magazine\b|^(?:dream|square.s) preview\b|'
    r'^(?:chip-8 emulator|steam wrapper demo game)$|【demo】$)')


def extra_media(name):
    return bool(_EXTRA_MEDIA.search(release_name(name)))


def cover_variant(name):
    """A revision may identify a game, but its image must never be requested."""
    return (alternate_edition(name) or bool(_ART_EDITION.search(name) or _PRINTING.search(release_name(name)))
            or extra_media(name))


def cover_family(title):
    """Only a veto on a second cover. Never use this to authorize a match."""
    base = title
    while base.endswith(')'):
        depth = 1
        for i in range(len(base)-2, -1, -1):
            depth += (base[i] == ')') - (base[i] == '(')
            if not depth:
                break
        if depth or i == 0:
            break
        base = base[:i].rstrip()
    return search_name(_DUMP_REVISION.sub('', base))


def primary_label(label, collection):
    """A cover filename must identify the whole title, including any subtitle."""
    if alternate_edition(label):
        return ''
    # Database grouping is more permissive than permission to download.
    # In particular "(USA) - Bonus Edition" cannot supply "Game (USA)".
    title = release_name(label)
    family = title_family(label, collection)
    if not family or match_name(title) != match_name(family):
        return ''
    return title
