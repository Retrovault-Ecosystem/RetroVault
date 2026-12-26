import os
from pathlib import Path
import re

from .collection import (Album, FORMATS, Image, LOCAL, MANAGED, ROLES,
                         artwork_root, key_for, paint_choice)

SUPPORTED_ARTWORK_EXTENSIONS = FORMATS


def _label(value):
    return re.sub('[^a-z0-9]', '', value.lower())


def _system_label(value):
    # EmulationStation folders, Libretro collection names and RVDB often
    # spell the same system with different separators. Keep significant
    # characters such as the + in MSX2+ and all non-Latin letters.
    return re.sub(r'[\s._-]+', '', value.casefold())


_FOLDERS = {_label(name): role for role, name in ROLES.items()}
_FOLDERS.update({
    'covers': 'front', 'front': 'front', 'boxfront': 'front', 'namedboxarts': 'front',
    'boxart': 'front', 'back': 'back', 'backcovers': 'back', 'boxback': 'back',
    'boxspine': 'spine', 'spines': 'spine', 'fullbox': 'wrap', 'boxfull': 'wrap',
    '3dbox': 'render', 'box3d': 'render', '3dboxes': 'render', 'boxart3d': 'render',
    'cart': 'cart', 'cartfront': 'cart', 'cartback': 'cart_back', 'physicalmedia': 'cart',
    'discs': 'disc', 'cd': 'disc', 'namedlogos': 'logo', 'logos': 'logo', 'logo': 'logo',
    'namedsnaps': 'play', 'snap': 'play', 'snaps': 'play', 'screenshots': 'play',
    'screenshotgameplay': 'play', 'screenshot': 'play', 'namedtitles': 'title',
    'titlescreens': 'title', 'screenshottitlescreen': 'title', 'title': 'title',
    'fanartbackground': 'background', 'banners': 'banner', 'marquees': 'marquee',
    'flyers': 'flyer', 'posters': 'poster', 'manuals': 'manual', 'maps': 'map',
    'miximages': 'mix', 'wheels': 'wheel', 'icons': 'icon', 'other': 'other',
    'cabinets': 'cabinet', 'cabinet': 'cabinet', 'arcadecabinets': 'cabinet',
    'arcadecontrolpanel': 'panel', 'controlpanels': 'panel', 'arcadepcb': 'pcb',
    'pcb': 'pcb', 'instructioncards': 'instruction', '3dcarts': 'cart_3d',
    'cartridge3d': 'cart_3d', '3dcartridges': 'cart_3d', '3dcartridge': 'cart_3d',
    'boxfrontreconstructed': 'front', 'boxbackreconstructed': 'back',
    'boxspines': 'spine', 'fullboxscans': 'wrap', 'arcademarquee': 'marquee',
    'clearlogos': 'logo', 'advertisements': 'advert', 'cartbacks': 'cart_back',
    'cartridges': 'cart', 'cartridgefront': 'cart', 'screenshotsgameplay': 'play',
})


def _aliases(path, root):
    """Index conventional folders, numbered alternatives and explicit suffixes."""
    stem = path.stem.casefold()
    directories = reversed(path.relative_to(root).parts[:-1])
    role = next((_FOLDERS[_label(p)] for p in directories if _label(p) in _FOLDERS), '')
    yield stem, role or 'front'
    base = re.sub(r'[-_]\d{2,3}$', '', stem)
    if role and base != stem:
        yield base, role
    # A title can contain several dashes or dots. Try the longest recognized
    # suffix first, so "R-Type - Box - Back-02" belongs to "R-Type".
    for split in re.finditer(r'\s+-\s+|[._-]', base):
        tag = _FOLDERS.get(_label(base[split.end():]))
        if split.start() and tag:
            yield base[:split.start()], tag
            break


class ArtworkService:
    """Resolve local Library covers, independently of runtime presentation assets."""

    def __init__(self, directory=None, rvdb_resolver=None, control=None, *, card=None):
        self.control = control
        self.rvdb_resolver = rvdb_resolver
        self.card = card
        self.set_directory(directory)

    def set_directory(self, directory):
        self.directory = artwork_root(directory)
        self.album = Album(directory)
        self.invalidate()

    def invalidate(self):
        self.cache = {}
        self._index = None
        self._scopes = None

    @staticmethod
    def _identity(game):
        location = (getattr(game, "rom", "") or
                    (getattr(game, "name", ""), getattr(game, "platform", "")))
        return (location, getattr(game, "rvdb_platform_id", ""),
                getattr(game, "rvdb_game_id", ""))

    def _build_index(self):
        if self._index is not None:
            return self._index
        index = {}
        if self.directory.is_dir():
            try:
                for parent, names, files in os.walk(self.directory):
                    names[:] = sorted(n for n in names if n != MANAGED)
                    for name in sorted(files):
                        if self.control is not None:
                            self.control.check()
                        path = Path(parent) / name
                        if (path.suffix.lower() in FORMATS and not path.is_symlink()
                                and path.is_file()):
                            for stem, role in _aliases(path, self.directory):
                                index.setdefault(stem, []).append((path, role))
            except OSError:
                index = {}
        self._index = index
        return index

    def _select(self, entries, game):
        platform_id = getattr(game, "rvdb_platform_id", "")
        platform_name = str(getattr(game, "platform", "") or "").strip().casefold()
        own_names = {platform_name} - {"", "unknown"}
        if self._scopes is None:
            recognized = {}
            # Scope local files for every system, including systems that don't
            # have RVDB rows. An identically named game on another console is
            # never evidence for an automatic match.
            from services.game_catalog.platforms import SYSTEMS, PLATFORMS, REPOSITORIES
            from services.library.core_mapper import PLATFORM_ALIASES
            from services.library.media_formats import SYSTEMS as MEDIA_SYSTEMS
            from services.retroarch.system_index import FAMILIES

            def register(key, *labels):
                for label in labels:
                    if normalized := _system_label(label):
                        recognized.setdefault(normalized, set()).add(key)

            for key, (title, _, _) in SYSTEMS.items():
                register(key, key, title)
            for rows in FAMILIES.values():
                for title, _, key, *_ in rows:
                    register(key, *title.split(' · '))
            for mapping in (PLATFORMS, REPOSITORIES, PLATFORM_ALIASES):
                for label, key in mapping.items():
                    register(key, label)
            for item in MEDIA_SYSTEMS.values():
                register(item.platform, item.name, *item.aliases.split())
            # A loaded RVDB can use an older ID for the same system. Its own
            # aliases take precedence over the shipped directory spelling.
            # Two owners in that database still mean an ambiguous folder.
            database = {}
            for platform in (self.rvdb_resolver.platforms() if self.rvdb_resolver else ()):
                for label in (platform.id, platform.name, *platform.aliases):
                    if normalized := _system_label(label):
                        database.setdefault(normalized, set()).add(platform.id)
            recognized.update(database)
            self._scopes = recognized
        scoped, unscoped = [], []
        for path, role in entries:
            if not path.is_file() or path.is_symlink():
                continue
            parts = {part.casefold() for part in path.relative_to(self.directory).parts[:-1]}
            # A standalone local-folder lookup can have a display name but no
            # system ID or resolver. Keep its exact-folder/ambiguity rules.
            scopes = (set().union(*(self._scopes.get(_system_label(part), ()) for part in parts))
                      if platform_id or self.rvdb_resolver else set())
            if scopes and (not platform_id or scopes != {platform_id}):
                continue
            if scopes or parts & own_names:
                scoped.append(Image(role, str(path)))
            else:
                unscoped.append(Image(role, str(path)))
        if scoped:
            return scoped
        # Two unrelated, unrecognized system folders can contain the same
        # title. An artwork-type subfolder alone is not a system distinction.
        parents = {tuple(part.casefold() for part in Path(i.path).relative_to(self.directory).parts[:-1]
                         if _label(part) not in _FOLDERS) for i in unscoped}
        return unscoped if len(parents) <= 1 else []

    def _discover_artwork(self, game):
        rom = getattr(game, "rom", "")
        if not rom:
            return []
        index = self._build_index()
        matches = index.get(Path(rom).stem.casefold(), [])
        selected = self._select(matches, game) if matches else []
        if matches and not selected:
            return []
        game_id = getattr(game, "rvdb_game_id", "")
        title = ''
        if game_id and self.rvdb_resolver is not None:
            canonical = self.rvdb_resolver.service.game(game_id)
            if canonical and getattr(game, "rvdb_platform_id", "") in canonical.platforms:
                title = canonical.name
        if not title:
            from services.library.import_files import arcade_release
            from services.library.media_sets import media_for
            arcade = arcade_release(game)
            media = media_for(game)
            if arcade:
                title = arcade.box_title
            elif media:
                title = media.title
        if not title and self.card is not None:
            from services.library.game_variants import VariantClassifier
            variant = VariantClassifier.classify(rom)
            if variant.category.value in ('region', 'revision') and '[' not in Path(rom).stem:
                title = VariantClassifier.canonical_title(Path(rom).stem)
        if title and title.casefold() != Path(rom).stem.casefold():
            exact_roles = {i.role for i in selected}
            selected.extend(p for p in self._select(index.get(title.casefold(), []), game)
                            if p.role not in exact_roles)
        return selected

    def get_artwork(self, game):
        identity = self._identity(game)
        current = getattr(game, "artwork", "")
        origin = getattr(game, "artwork_origin", "")
        explicit = getattr(game, "artwork_explicit", "")
        if current and origin != "discovered":
            explicit = current
        personal = []
        if explicit:
            game.artwork_explicit = explicit
            path = Path(explicit).expanduser()
            if path.is_file():
                personal.append(Image('front', str(path), 'Selected'))
                self.cache[identity] = str(path)
        cached = self.cache.get(identity)
        if not personal and cached and Path(cached).is_file():
            personal.append(Image('front', cached))
        elif not personal:
            self.cache.pop(identity, None)
        personal.extend(img for img in self._discover_artwork(game)
                        if not personal or img.path != personal[0].path)
        key = key_for(game)
        record, stored = None, ()
        if key:
            try:
                record = self.album.read(key)
                stored = self.album.available(record)
            except (OSError, ValueError):
                # A broken album must not prevent discovery or launch.
                pass
        # Preserve the single-picture API's ambiguity rule. The application
        # explicitly requests a card type and can show all available faces.
        if self.card is None and not explicit and len(personal) > 1 and not stored:
            game.artwork_origin = ''
            game.artwork_items = tuple(personal)
            return None
        return apply_record(game, personal, stored, record.choice if record else '',
                            self.card or 'front') or None


def apply_record(game, personal, stored, choice, card):
    items = [p for p in personal if p.source == 'Selected']
    items.extend(p for p in stored if p.source == 'My artwork')
    items.extend(p for p in personal if p.source == 'Folder')
    items.extend(p for p in stored if p.source not in LOCAL)
    return paint_choice(game, items, choice, card)
