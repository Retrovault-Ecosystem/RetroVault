"""Disk-free searches over the games already admitted to the Library."""
import re
import unicodedata


_SEPARATORS = re.compile(r'[\W_]+')
_ALIASES = {
    'platform.nintendo.nes': 'nes nintendo entertainment system',
    'platform.nintendo.snes': 'snes super nintendo entertainment system',
    'platform.sega.genesis': 'genesis mega drive megadrive',
    'platform.sega.master.system': 'master system sms',
    'platform.sega.game.gear': 'game gear gamegear gg',
    'platform.nintendo.game.boy': 'game boy gameboy gb',
    'platform.nintendo.game.boy.color': 'game boy color gameboy colour gbc',
    'platform.nintendo.game.boy.advance': 'game boy advance gameboy gba',
    'platform.atari.2600': 'atari 2600 vcs a26',
    'platform.atari.7800': 'atari 7800 prosystem a78',
    'libretro.nec.pc.engine.turbografx.16': 'nec pc engine pcengine turbografx 16 tg16 pce',
    'libretro.nec.supergrafx': 'nec supergrafx sgx',
    'libretro.bandai.wonderswan': 'bandai wonderswan ws',
    'libretro.bandai.wonderswan.color': 'bandai wonderswan color colour wsc',
    'libretro.nintendo.virtual.boy': 'nintendo virtual boy virtualboy vb',
    'libretro.sega.32x': 'sega 32x mega drive genesis mars',
    'libretro.other.handhelds.watara.supervision': 'watara supervision sv',
    'libretro.other.handhelds.arduboy': 'arduboy',
    'libretro.virtual.consoles.chip.8': 'chip 8 chip8 s chip xo chip',
    'libretro.virtual.consoles.wasm.4': 'wasm 4 wasm4',
}


def _fold(value):
    text = value.casefold()
    if not text.isascii():
        text = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return _SEPARATORS.sub(' ', text).strip()


def search_entry(game):
    """Match both joined and separated titles. Do not index private file paths."""
    title = _fold(str(game.name))
    key = title.replace(' ', '')
    fields = [str(getattr(game, field, '') or '') for field in (
        'canonical_title', 'platform', 'genre', 'year', 'developer', 'publisher', 'variant_region'
    )]
    fields.append(_ALIASES.get(getattr(game, 'rvdb_platform_id', ''), ''))
    for version in getattr(game, 'variants', ()) or ():
        if isinstance(version, dict):
            fields.extend(str(version.get(k) or '') for k in ('name', 'region', 'language'))
    return game, key, ' ' + title + ' ' + _fold(' '.join(fields)) + ' '


def find_games(entries, text):
    """Rank titles before metadata and keep collection order within each rank."""
    words = _fold(text).split()
    if not words:
        return [game for game, *_ in entries] if not text.strip() else []
    needle = ''.join(words)
    # "nes" must not also match every SNES entry. Short system names are words.
    terms = tuple(' ' + term + ' ' if term in ('nes', 'snes', 'sms') else term for term in words)
    exact, starts, contains, mixed = [], [], [], []
    for game, title, metadata in entries:
        if title == needle:
            exact.append(game)
        elif title.startswith(needle):
            starts.append(game)
        elif needle in title and needle not in ('nes', 'snes', 'sms'):
            contains.append(game)
        else:
            for term in terms:
                if term not in metadata and term not in title:
                    break
            else:
                mixed.append(game)
    return exact + starts + contains + mixed


class LibraryQuery:


    def __init__(self, games):

        self.games = games



    def all(self):

        return self.games



    def search(self, text):

        text = text.lower()


        return [
            game
            for game in self.games
            if text in game.name.lower()
        ]



    def filter_platform(self, platform):

        return [
            game
            for game in self.games
            if game.platform == platform
        ]



    def favorites(self):

        return [
            game
            for game in self.games
            if game.favorite
        ]



    def sort_name(self):

        return sorted(
            self.games,
            key=lambda game: game.name
        )



    def sort_year(self):

        return sorted(
            self.games,
            key=lambda game: game.year or 0
        )
