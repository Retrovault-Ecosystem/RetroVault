"""Selections and fixed source identities for opt-in Media Packs.

A folder link grants read access to individual matching files only. A selected
bezel is copied by content, never read from its download location on launch.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import struct
import stat

from config.paths import APP_ROOT, data_home
from services import file_guard
from services.emulators.models import DIRECT_PLATFORMS, GAME_GEAR, MASTER_SYSTEM, NEO_GEO, SG1000
from services.library.media_formats import SYSTEMS as DISK_SYSTEMS
from services.library.identity import game_identity
from services.presentation.system_bezels import SYSTEM_BEZELS, system_frame
from services.retroarch.system_index import FAMILIES

NES, SNES, GENESIS = 'platform.nintendo.nes', 'platform.nintendo.snes', 'platform.sega.genesis'
CONSOLES = {NES: 'NES', SNES: 'SNES', GENESIS: 'Sega Genesis'}
# Local frames and full screen follow the regular player's system list.
# Dedicated artwork and download sources have their own inventories.
DISPLAY_SYSTEMS = dict(DIRECT_PLATFORMS)
BEZEL_SYSTEMS = {**CONSOLES, **{key: bezel.label for key, bezel in SYSTEM_BEZELS.items()}, **DISPLAY_SYSTEMS}
# Local movies work for every linked platform. Only the original three have
# dedicated external links. Listing a core in the browser never adds a platform.
MOVIE_SYSTEMS = {**CONSOLES, **{key: name for group in FAMILIES.values()
                              for name, _, key, *_ in group
                              if key.startswith('platform.') and key not in CONSOLES}}
MOVIE_SYSTEMS.update(DISPLAY_SYSTEMS)
MOVIE_SYSTEMS[NEO_GEO] = 'Neo Geo'
for _disk in DISK_SYSTEMS.values():
    MOVIE_SYSTEMS.setdefault(_disk.platform, _disk.name)
# The existing production artwork stays intact. These apertures belong only
# to the optional, desktop-side copy of the frame.
CLASSIC = {
    NES: ('nes/classic/RetroVault_NES_Classic_1080p.png', (355, 100, 1206, 762),
          '60ef56a330ae0661e3ca4e83f2fb2daa3e071a13b0720fa808ad252fed1d7807'),
    SNES: ('snes/classic/RetroVault_SNES_Classic_1080p.png', (438, 71, 1044, 783),
           'c13afba3eb9cf7bdf7192e061ee48d9f3b87ad3720982a116446b068ffd9e169'),
    # Match the glass in the existing Genesis production master. The
    # Libretro core still controls the aspect ratio inside the opening.
    GENESIS: ('genesis/classic/RetroVault_Genesis_Classic.png', (312, 80, 1296, 770),
              '8e8ef7137843ec26dec708b3eb9404cda62dd1b924b82f69518e4e620f9332a0'),
}
SOURCES = {
    'orionsangel': 'https://forums.libretro.com/t/orionsangels-console-game-themed-bezels/10472',
    'duimon_frames': 'https://github.com/Duimon/Retroarch-Overlays',
    'duimon': 'https://github.com/Duimon/Duimon-Mega-Bezel',
    'emumovies': 'https://emumovies.com/files/category/2363-bezels-overlays/',
    NES: 'https://emumovies.com/files/file/2127-nintendo-entertainment-system-video-snaps-pack-sq-1885/',
    SNES: 'https://emumovies.com/files/file/2082-sq-super-nintendo-video-snaps-hyperlist/',
    GENESIS: 'https://emumovies.com/files/file/1548-sega-genesis-video-snaps-pack-sq/',
}
THEMES = ('midnight', 'lagoon', 'violet', 'ember')
THEME_FRAMES = {'theme.' + name: name for name in THEMES}
MAX_FRAME_BYTES = 24 * 1024 * 1024
MAX_CLIP_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class Picture:
    """Identity of a single unmodified picture. No remote manifests or presets."""
    file: str
    size: int
    digest: str
    directory: str = 'No_Curvature'

    @property
    def url(self):
        return ('https://raw.githubusercontent.com/Duimon/Retroarch-Overlays/'
                '16b11e93a6e43b6b0e82bf1384f20dd6ea7da38a/' + self.directory + '/' + self.file)

    @property
    def size_text(self):
        if self.size < 1_000_000:
            return f'{(self.size + 999) // 1000} KB'
        return f'{self.size / 1_000_000:.1f} MB'

    def check(self, data):
        if len(data) != self.size or sha256(data).hexdigest() != self.digest:
            raise ValueError('The picture did not match the original. Nothing was saved.')
        frame_dimensions(data)


# Duimon, Retroarch-Overlays, CC BY-NC-ND 4.0. Only a link and the expected
# identities ship with RetroVault. Never substitute a newer upstream revision.
PICTURES = {
    NES: {
        'day': Picture('logo/NES.png', 159091,
                       '1386f7574215398d3d435be53b760f67aff4907e48ea383d78c99e8169961e10'),
        'night': Picture('night/NES.png', 2855383,
                         '96ee256065bf335009889052d4ff1da28c6c7e385e5d7f5fa9b4a4878b08db07'),
        'alt_day': Picture('logo/NES_Alt.png', 198017,
                           '64e834c10f3bfa8da50cd956ed12341f1cd77ef45415c3ef047d1dd722d324e1'),
        'alt_night': Picture('night/NES_Alt.png', 1690132,
                             'cf6d3457da0e12a515f56c83af632c02f3d484e1e86d02e2e0490497f261fe4a'),
        'jp_day': Picture('logo/Famicom.png', 616328,
                          '87ed2a81e46a976d4801072bff136b5f5b5ffac435232cc6e48fc641b89e178a'),
        'jp_night': Picture('night/Famicom.png', 3424546,
                            '4e8b94337e6153497aa4c6871486d60bbf36403e1bee1d5b6fec23c6fc2285e1'),
    },
    SNES: {
        'day': Picture('logo/SNES.png', 246270,
                       '31ae619bdf5e7b5357a92f1c400e2c896558849463de686a504b3007739aa2a7'),
        'night': Picture('night/SNES.png', 3422093,
                         '3a93230f2fa6dce11c71f68adfc07f015d913053b43f84ba04355d9134f3655c'),
        'alt_day': Picture('logo/Super_Famicom_Alt.png', 278449,
                           '60cea665f72602eb126d7c342b87b27e408e2fd238b2348a93f0d7b9cded648d'),
        'alt_night': Picture('night/Super_Famicom_Alt.png', 3072074,
                             '796a4d3c56d2625a2178d6eab97097a850b4573e0caeac1ee51a47b54de56201'),
        'jp_day': Picture('logo/Super_Famicom.png', 240025,
                          '2ba1c361bd51759a47753fff0d3d6fb91724848f1ff58287b3a1179459ad0ca5'),
        'jp_night': Picture('night/Super_Famicom.png', 3030766,
                            'c1183249d5632c6650218469d20d9eb91623da6922c2478b8ed9dd2c41451c18'),
    },
    GENESIS: {
        'day': Picture('logo/Genesis.png', 1294269,
                       '3f144faa1b2cbd5e7e8b0157d16f686a19b03e76e67116eeba380ae3f4032d98'),
    },
    MASTER_SYSTEM: {
        'day': Picture('logo/SMS.png', 283496,
                       '747cae26a89256265a41998139d850102ec03bef00e38abc35b5a2428149f60d'),
    },
    GAME_GEAR: {
        'day': Picture('SEGA_Game_Gear/Game_Gear.png', 1923514,
                       '2136d89b91ced38df8ef69dbf9dd284087d16dca8b64e84d51f7e8af4306f6ce', directory='Logo'),
    },
    SG1000: {
        'day': Picture('logo/SG-1000.png', 379110,
                       '41fda792c4a8a6ca41aef88ab79a17514660cd2ec882f21035b82c3ac5fb0bee'),
    },
}


def media_config(config):
    section = config.get('media_paks')
    return section if isinstance(section, dict) else {}


def theme_id(config):
    value = media_config(config).get('theme')
    if isinstance(value, str) and value.startswith('cat.'):
        from services.media_catalog import extra_themes
        return value if value in extra_themes() else THEMES[0]
    return value if value in THEMES else THEMES[0]


def _setting(config, key, console):
    settings = media_config(config).get(key)
    value = settings.get(console) if isinstance(settings, dict) else ''
    return value if isinstance(value, str) else ''


def frame_id(config, console):
    if console in SYSTEM_BEZELS:
        return system_frame(config, console)
    return _setting(config, 'frames', console) if console in DISPLAY_SYSTEMS else ''


def start_fullscreen(config, console):
    """Only an explicit per-console choice can take over the screen."""
    modes = media_config(config).get('fullscreen')
    return console in DISPLAY_SYSTEMS and isinstance(modes, dict) and modes.get(console) is True


def _valid_edition(edition):
    return isinstance(edition, str) and bool(edition.strip()) and len(edition) <= 256 and '\0' not in edition


def display_editions(game):
    """A missing file ID must never silently broaden an edit to the whole console."""
    if getattr(game, 'rvdb_platform_id', '') not in DISPLAY_SYSTEMS:
        return {}
    variants = getattr(game, 'variants', None) or [
        {'rom': getattr(game, 'rom', ''), 'local_file_id': getattr(game, 'local_file_id', '')}]
    editions = {}
    for row in variants:
        if isinstance(row, dict) and _valid_edition(key := row.get('local_file_id')):
            editions.setdefault(key, str(row.get('rom') or ''))
    return editions


def _display_key(console, edition):
    """An edition is the Library file (including an archive), never a display title."""
    if console not in DISPLAY_SYSTEMS or not _valid_edition(edition):
        raise ValueError('Choose a local game for a Managed Libretro system in the Library.')
    return sha256((console + '\0' + edition).encode('utf-8', 'surrogatepass')).hexdigest()


@dataclass(frozen=True)
class GameDisplay:
    # None inherits the console. An empty frame and False are explicit opt-outs.
    frame: str | None = None
    fullscreen: bool | None = None

    @property
    def customized(self):
        return self.frame is not None or self.fullscreen is not None


def game_display(config, console, edition):
    key = _display_key(console, edition)
    saved = media_config(config).get('game_display', {})
    row = saved.get(key, {}) if isinstance(saved, dict) else {}
    if not isinstance(row, dict):
        return GameDisplay()
    frame, fullscreen = row.get('frame'), row.get('fullscreen')
    return GameDisplay(frame if isinstance(frame, str) else None,
                       fullscreen if type(fullscreen) is bool else None)


def movie_folder(config, console):
    return _setting(config, 'movies', console) if console in MOVIE_SYSTEMS else ''


def _movie_key(game):
    """A selection follows the Library's own file identity, never just the title."""
    platform = getattr(game, 'rvdb_platform_id', '')
    if platform not in MOVIE_SYSTEMS or not (getattr(game, 'local_file_id', '') or getattr(game, 'rom', '')):
        return ''
    identity = platform + '\0' + game_identity(game)
    return sha256(identity.encode('utf-8', 'surrogateescape')).hexdigest()


def movie_override(config, game):
    if not media_config(config).get('game_movies'):
        return ''
    key = _movie_key(game)
    return _setting(config, 'game_movies', key) if key else ''


def _image_folder():
    return data_home() / 'retrovault' / 'media' / 'frames'


def frame_dimensions(data):
    """Bound the decoder before invoking Qt and reject animated images."""
    if (not 33 <= len(data) <= MAX_FRAME_BYTES or data[:8] != b'\x89PNG\r\n\x1a\n'
            or data[8:16] != b'\0\0\0\rIHDR'):
        raise ValueError('Choose a single PNG picture up to 24 MB.')
    width, height = struct.unpack('>II', data[16:24])
    if not (320 <= width <= 4096 and 180 <= height <= 4096 and width * height <= 9_000_000):
        raise ValueError('Choose a frame between 320 × 180 and 4K (up to 9 million pixels).')
    pos = 8
    for _ in range(8192):
        if pos + 12 > len(data):
            break
        length, kind = struct.unpack_from('>I4s', data, pos)
        pos += 12 + length
        if kind == b'acTL':
            raise ValueError('Animated frames are not supported. Choose one still PNG.')
        if kind == b'IEND':
            if length == 0 and pos == len(data):
                return width, height
            break
    raise ValueError('This PNG is incomplete or has extra data.')


def read_local_frame(path):
    """Allow a PNG or one detached, local PNG referenced by a plain overlay."""
    path = Path(path)
    if path.suffix.lower() == '.cfg':
        raw = file_guard.read(path, limit=32_768).decode('utf-8-sig')
        fields = {}
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(('#', ';')):
                continue
            match = re.fullmatch(r'([a-zA-Z0-9_]+)\s*=\s*(?:"([^"]*)"|([^"\s]+))', stripped)
            if not match or match[1] in fields:
                raise ValueError('Choose the frame PNG itself. This setup file uses extra instructions.')
            fields[match[1]] = match[2] if match[2] is not None else match[3]
        name = fields.get('overlay0_overlay', '')
        if (fields.get('overlays') != '1' or fields.get('overlay0_descs', '0') != '0'
                or not re.fullmatch(r'[^/\\:\x00-\x1f]+\.png', name, re.I)):
            raise ValueError('Choose one static frame PNG from the same folder. Controls cannot be imported.')
        path = path.with_name(name)
    if path.suffix.lower() != '.png' or not path.is_absolute():
        raise ValueError('Choose a local PNG or a setup file for one PNG.')
    data = file_guard.read(path, limit=MAX_FRAME_BYTES)
    frame_dimensions(data)
    return data


def frame_data(console, choice):
    if console in SYSTEM_BEZELS and choice == 'classic':
        bezel = SYSTEM_BEZELS[console]
        return bezel.verified_picture(), bezel.opening
    if console not in DISPLAY_SYSTEMS:
        raise ValueError('Choose a Managed Libretro system.')
    if choice == 'classic':
        if console not in CLASSIC:
            raise ValueError('Choose a Skyline frame or your own picture for this system.')
        path, aperture, expected = CLASSIC[console]
        data = read_local_frame(APP_ROOT / 'retrovault' / path)
        if sha256(data).hexdigest() != expected or frame_dimensions(data) != (1920, 1080):
            raise ValueError('This picture does not match the RetroVault Classic frame.')
        return data, aperture
    if not re.fullmatch(r'[0-9a-f]{64}', choice):
        raise ValueError('This saved frame is not recognized.')
    data = read_local_frame(_image_folder() / (choice + '.png'))
    if sha256(data).hexdigest() != choice:
        raise ValueError('The picture has changed. Select it again to review it.')
    return data, None


def _retain_frame(data):
    frame_dimensions(data)
    digest = sha256(data).hexdigest()
    name = digest + '.png'
    with file_guard.directory(_image_folder(), create=True) as folder:
        if folder.info(name) is None:
            folder.write(name, data, expected=None)
        if folder.read(name, limit=MAX_FRAME_BYTES) != data:
            raise ValueError('The local frame copy could not be verified.')
    return digest


def store_console_frame(console, style, data):
    """Make a reviewed frame available for preview without changing anyone's preferences."""
    picture = PICTURES.get(console, {}).get(style)
    if not picture:
        raise ValueError('Choose an available console frame.')
    picture.check(data)
    return _retain_frame(data)


def _frame_reference(console, edition, group):
    key = _display_key(console, edition)
    try:
        record = file_guard.read(_image_folder() / group / key, limit=129)
    except FileNotFoundError:
        return ''
    if not re.fullmatch(key.encode('ascii') + b':[a-f0-9]{64}', record):
        raise ValueError('The downloaded bezel does not match this game file.')
    return record[65:].decode('ascii')


def installed_bezel(console, edition):
    """Look up one offline offer. It is never the user's active frame by default."""
    return _frame_reference(console, edition, 'games')


def overlay_picture(console, edition):
    """The verified picture behind a game overlay. This is not a player setting."""
    return _frame_reference(console, edition, 'game-overlays')


def _remember_frame(console, edition, group, digest):
    key = _display_key(console, edition)
    record = (key + ':' + digest).encode('ascii')
    with file_guard.directory(_image_folder() / group, create=True) as folder:
        if folder.info(key) is None:
            folder.write(key, record, expected=None)
        if folder.read(key, limit=len(record)) != record:
            raise ValueError('A different border is already installed for this game file.')
    return digest


def remember_overlay_picture(console, edition, data):
    """Cache the source by content so changing player never requires a second transfer."""
    _display_key(console, edition)
    return _remember_frame(console, edition, 'game-overlays', _retain_frame(data))


def install_bezel(console, edition, data):
    """Keep a verified game picture available without changing display preferences."""
    existing = installed_bezel(console, edition)
    if existing and existing != sha256(data).hexdigest():
        raise ValueError('A different bezel is already installed for this game file.')
    return _remember_frame(console, edition, 'games', _retain_frame(data))


class MediaPreferences:
    """Merge one explicit selection at a time under the existing settings lock."""

    def __init__(self, settings):
        self.loader = settings.config_loader
        self.writer = settings.config_writer

    def config(self):
        return self.loader.load()

    def _save(self, key, value):
        current = self.config().get('media_paks', {})
        if not isinstance(current, dict) or (isinstance(value, dict) and not isinstance(current.get(key, {}), dict)):
            raise ValueError('Existing Media Packs settings need repair. Nothing was replaced.')
        self.writer.update({'media_paks': {key: value}})

    def show_studio_before_play(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('Choose whether to show Media Studio.')
        self._save('show_before_play', enabled)

    def choose_theme(self, key):
        if key not in THEMES and theme_id({'media_paks': {'theme': key}}) != key:
            raise ValueError('Choose a RetroVault theme.')
        self._save('theme', key)

    def choose_sound(self, sound, volume):
        from services.media_catalog import SOUNDS, installed, CUES
        if (type(volume) is not int or not 0 <= volume <= 100 or not isinstance(sound, str)
                or (sound and (sound not in SOUNDS or not installed(CUES.values())))):
            raise ValueError('Choose an installed sound or switch menu audio off.')
        self._save('menu_sound', {'key': sound, 'volume': volume})

    def _save_display(self, console, edition, **changes):
        key = _display_key(console, edition)
        rows = media_config(self.config()).get('game_display', {})
        if not isinstance(rows, dict) or not isinstance(rows.get(key, {}), dict):
            raise ValueError('The saved display choice needs repair. Nothing was replaced.')
        self._save('game_display', {key: changes})

    def use_console_defaults(self, console, edition):
        self._save_display(console, edition, frame=None, fullscreen=None)

    def choose_frame(self, console, choice, *, edition=None):
        if console in SYSTEM_BEZELS:
            if edition is not None or choice not in ('classic', ''):
                raise ValueError('Choose a built-in system bezel or turn it off.')
            if choice:
                SYSTEM_BEZELS[console].verified_picture()
            self._save('frames', {console: choice})
            return choice
        if console not in DISPLAY_SYSTEMS:
            raise ValueError('Choose a Managed Libretro system.')
        if choice == 'classic' and console not in CLASSIC:
            raise ValueError('This system has no Classic frame.')
        if isinstance(choice, bytes):
            choice = _retain_frame(choice)
        elif choice not in ('', 'classic', *THEME_FRAMES):
            raise ValueError('Choose a frame first.')
        if edition is None:
            self._save('frames', {console: choice})
        else:
            self._save_display(console, edition, frame=choice)
        return choice

    def choose_fullscreen(self, console, enabled, *, edition=None):
        if console not in DISPLAY_SYSTEMS or type(enabled) is not bool:
            raise ValueError('Choose a display mode for a Managed Libretro system.')
        if edition is None:
            self._save('fullscreen', {console: enabled})
        else:
            self._save_display(console, edition, fullscreen=enabled)

    def choose_folder(self, console, directory):
        if console not in MOVIE_SYSTEMS:
            raise ValueError('Choose a console.')
        if directory:
            directory = str(Path(directory))
            if not Path(directory).is_absolute():
                raise ValueError('Choose a local folder.')
            with file_guard.directory(directory) as opened:
                opened.check()
        elif directory != '':
            raise ValueError('Choose a local folder.')
        self._save('movies', {console: directory})

    def choose_movie(self, game, filename):
        key = _movie_key(game)
        if not key:
            raise ValueError('Choose a game in the Library first.')
        if filename:
            _individual_clip(Path(filename), inspect=True)
        elif filename != '':
            raise ValueError('Choose a local MP4.')
        self._save('game_movies', {key: str(filename)})

    def add_missing_movie(self, game, filename):
        """A selected pack can fill a gap, never overwrite a link or a folder match."""
        key = _movie_key(game)
        if not key:
            raise ValueError('Choose a game in the Library first.')
        _individual_clip(Path(filename), inspect=True)

        def require_missing(current):
            section = current.get('media_paks', {})
            if not isinstance(section, dict) or not isinstance(section.get('game_movies', {}), dict):
                raise ValueError('The video choices need repair. No links were replaced.')
            if key in section.get('game_movies', {}) or find_movie(current, game):
                raise ValueError('A video choice already exists. It was left in place.')

        self.writer.update({'media_paks': {'game_movies': {key: str(filename)}}},
                           check_current=require_missing)


def clip_names(game):
    """Prefer the exact cartridge filename, then the displayed game title."""
    rom = getattr(game, 'rom', '')
    names = (Path(rom).stem if rom else '', getattr(game, 'name', ''))
    return tuple(dict.fromkeys(name for name in names if isinstance(name, str)
                               and name not in ('', '.', '..') and len(name.encode('utf-8', 'replace')) <= 250
                               and not re.search(r'[/\\\x00-\x1f]', name)))


@dataclass(frozen=True)
class Movie:
    path: Path
    version: tuple
    size: int

    def read(self):
        with file_guard.directory(self.path.parent) as folder:
            current = folder.info(self.path.name)
            if file_guard.identity(current) != self.version:
                raise ValueError('This movie changed. Select the game again.')
            data = folder.read(self.path.name, limit=MAX_CLIP_BYTES, expected=current)
        _check_mp4(data, len(data))
        return data


def _check_mp4(data, size):
    if len(data) < 12 or data[4:8] != b'ftyp' or not 12 <= int.from_bytes(data[:4], 'big') <= size:
        raise ValueError('This file does not look like an MP4 video.')


def _movie_entry(folder, path, info):
    if info is None:
        raise ValueError('The linked movie is missing. Select another MP4 or unlink it.')
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Choose a regular MP4 file without links.')
    if not 12 <= info.st_size <= MAX_CLIP_BYTES:
        raise ValueError('Movies must be individual MP4 clips up to 128 MB.')
    folder.check()
    return Movie(path, file_guard.identity(info), info.st_size)


def _individual_clip(path, *, inspect=False):
    if not path.is_absolute() or path.suffix.lower() != '.mp4':
        raise ValueError('Choose a local MP4.')
    with file_guard.directory(path.parent) as folder:
        info = folder.info(path.name)
        entry = _movie_entry(folder, path, info)
        if inspect:
            with file_guard.regular(folder.fd, path.name, expected=info) as (source, _):
                _check_mp4(source.read(12), info.st_size)
            folder.check()
        return entry


def find_movie(config, game):
    """Constant number of lookups. Never scan the user's entire collection."""
    override = movie_override(config, game)
    if override:
        return _individual_clip(Path(override))
    folder = movie_folder(config, getattr(game, 'rvdb_platform_id', ''))
    if not folder:
        return None
    if not Path(folder).is_absolute():
        raise ValueError('Please link an absolute movie folder.')
    with file_guard.directory(folder) as opened:
        for name in clip_names(game):
            for suffix in ('.mp4', '.MP4'):
                info = opened.info(name + suffix)
                if info is not None:
                    return _movie_entry(opened, Path(folder) / (name + suffix), info)
    return None
