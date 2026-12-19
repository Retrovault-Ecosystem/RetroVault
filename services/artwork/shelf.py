"""A small, display-only first screen while the authoritative scan runs."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from config.paths import cache_home
from services import file_guard
from .collection import Album, FORMATS, Image, ROLES, artwork_root, card_styles, key_for
from .service import apply_record

LIMIT = 36
MAX_INDEX = 512 * 1024


def _location(config):
    directory = artwork_root(config.get('paths', {}).get('artwork', {}).get('directory', ''))
    scope = [config.get('library', {}).get('sources', []), str(directory)]
    identity = sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return directory, identity, cache_home() / 'retrovault' / 'last-shelf.json'


def remember(config, games):
    """Store only artwork references and display text. Never persist launch inputs."""
    try:
        directory, tag, path = _location(config)
        rows = []
        systems = {}
        for game in games[:LIMIT]:
            key = key_for(game)
            if not key:
                continue
            local = []
            for item in getattr(game, 'artwork_items', ()):
                if item.source == 'Folder' and Path(item.path).is_relative_to(directory):
                    local.append([item.role, str(Path(item.path).relative_to(directory))])
                    if len(local) == 10:
                        break
            rows.append([key, game.name, game.platform, str(game.year or ''), local])
            systems[key] = getattr(game, 'rvdb_platform_id', '')
        payload = json.dumps(dict(scope=tag, games=rows, systems=systems), ensure_ascii=True).encode('utf-8')
        if len(payload) <= MAX_INDEX:
            with file_guard.directory(path.parent, create=True) as folder:
                current = folder.info(path.name)
                if current and folder.read(path.name, limit=MAX_INDEX, expected=current) == payload:
                    return
                folder.write(path.name, payload, expected=current)
    except (OSError, ValueError, TypeError):
        pass  # Optional and disposable, like the archive scan cache.


def preview(config):
    """No ROMs, emulator, startup preferences or actions can come from the cache."""
    try:
        directory, tag, path = _location(config)
        data = json.loads(file_guard.read(path, limit=MAX_INDEX))
        if not isinstance(data, dict) or data.get('scope') != tag or not isinstance(data.get('games'), list):
            return []
        album = Album(directory)
        card = card_styles(config)
        systems = data.get('systems', {})
        if not isinstance(systems, dict):
            return []
        result = []
        for key, name, platform, year, folder in data['games'][:LIMIT]:
            if not all(isinstance(v, str) and len(v) <= 1024 for v in (key, name, platform, year)):
                continue
            item = SimpleNamespace(name=name, platform=platform, year=year)
            local = []
            for role, rel in folder[:10]:
                candidate = Path(rel)
                if (role in ROLES and not candidate.is_absolute() and '..' not in candidate.parts
                        and candidate.suffix.lower() in FORMATS and (directory / candidate).is_file()
                        and (directory / candidate).resolve().is_relative_to(directory.resolve())):
                    local.append(Image(role, str(directory / candidate)))
            record = album.read(key)
            item.artwork = apply_record(item, local, album.available(record), record.choice,
                                        card.get(systems.get(key, ''), card['']))
            result.append(item)
        return result
    except (OSError, TypeError, ValueError, RecursionError):
        return []
