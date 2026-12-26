"""Validate known configuration fields without inspecting installations or writing."""
from pathlib import Path


def validate_config(data):
    def mapping(value, field):
        if not isinstance(value, dict):
            raise ValueError(f'{field} must be a mapping.')
        return value

    def string(value, field, *, path=False):
        if not isinstance(value, str):
            raise ValueError(f'{field} must be a string.')
        if path and value and not Path(value).expanduser().is_absolute():
            raise ValueError(f'{field} must be an absolute path or begin with ~.')

    mapping(data, 'Configuration')
    if 'controllers' in data:
        from .controller_preferences import validate_preferences
        validate_preferences(data['controllers'])
    if 'retroarch' in data:
        section = mapping(data['retroarch'], 'retroarch')
        for key in ('executable', 'primary_config'):
            if key in section:
                string(section[key], f'retroarch.{key}', path=key == 'primary_config')
        executable = section.get('executable', '')
        if '/' in executable:
            string(executable, 'retroarch.executable', path=True)
        if 'cores' in section:
            cores = mapping(section['cores'], 'retroarch.cores')
            if 'directory' in cores:
                string(cores['directory'], 'retroarch.cores.directory', path=True)
    if 'paths' in data:
        for key in ('overlays', 'shaders', 'artwork'):
            paths = mapping(data['paths'], 'paths')
            if key in paths:
                entry = mapping(paths[key], f'paths.{key}')
                if 'directory' in entry:
                    string(entry['directory'], f'paths.{key}.directory', path=True)
    if 'library' in data:
        section = mapping(data['library'], 'library')
        if 'display' in section:
            from .library_preferences import LibraryPreferences
            display = mapping(section['display'], 'library.display')
            LibraryPreferences.from_values({**LibraryPreferences().to_dict(), **display})
        if 'sources' in section:
            sources = section['sources']
            if not isinstance(sources, list):
                raise ValueError('library.sources must be a list.')
            identities = set()
            for index, source in enumerate(sources):
                field = f'library.sources[{index}]'
                mapping(source, field)
                for key in ('id', 'name', 'type', 'path'):
                    string(source.get(key), f'{field}.{key}', path=key == 'path')
                    if not source[key].strip():
                        raise ValueError(f'{field}.{key} cannot be empty.')
                if source['type'] != 'local':
                    raise ValueError(f'{field}.type must be local.')
                if type(source.get('enabled')) is not bool:
                    raise ValueError(f'{field}.enabled must be a boolean.')
                if 'rom_choices' in source:
                    choices = mapping(source['rom_choices'], f'{field}.rom_choices')
                    for relative, members in choices.items():
                        if (not isinstance(relative, str) or '\x00' in relative
                                or any(p in ('', '.', '..') for p in relative.split('/'))
                                or not isinstance(members, list)):
                            raise ValueError(f'Invalid file in {field}.rom_choices.')
                        if members:
                            from services.retroarch.archive_runtime import ArchiveRuntime
                            from services.library.media_formats import FORMATS, PLAYLISTS
                            if (not relative.casefold().endswith(('.7z', '.zip'))
                                    or not all(ArchiveRuntime.playable_name(m) for m in members)
                                    or (relative.casefold().endswith('.zip') and any(
                                        not m.casefold().endswith(tuple(FORMATS | PLAYLISTS)) for m in members))
                                    or len(set(members)) != len(members)):
                                raise ValueError(f'Invalid archive choices in {field}.rom_choices.')
                if source['id'] in identities:
                    raise ValueError(f'{field}.id duplicates {source["id"]}.')
                identities.add(source['id'])
    if 'emulation' in data:
        section = mapping(data['emulation'], 'emulation')
        if section.get('preferred_player', 'libretro_direct') not in ('libretro_direct', 'retroarch'):
            raise ValueError('Invalid emulation.preferred_player.')
        backend = section.get('snes_backend', 'retroarch')
        if backend not in ('retroarch', 'snes9x'):
            raise ValueError('emulation.snes_backend must be retroarch or snes9x.')
        if 'snes9x_executable' in section:
            value = section['snes9x_executable']
            string(value, 'emulation.snes9x_executable')
            if '/' in value:
                string(value, 'emulation.snes9x_executable', path=True)
        if 'libretro_core_choices' in section:
            from services.libretro_runtime.core_profiles import route_key

            choices = mapping(section['libretro_core_choices'], 'emulation.libretro_core_choices')
            for platform, core_id in choices.items():
                route_key(platform, core_id)
        for key in ('libretro_direct_platforms', 'alternate_platforms'):
            if key not in section:
                continue
            from services.emulators.models import DIRECT_PLATFORMS

            supported = {platform for platform, _ in DIRECT_PLATFORMS}
            platforms = section[key]
            if (type(platforms) is not list or len(platforms) > len(supported)
                    or any(type(platform) is not str or platform not in supported for platform in platforms)
                    or len(set(platforms)) != len(platforms)):
                raise ValueError(f'emulation.{key} must list distinct supported console IDs.')
        if set(section.get('alternate_platforms', ())).intersection(section.get('libretro_direct_platforms', ())):
            raise ValueError('A system cannot have two player selections.')
    return data
