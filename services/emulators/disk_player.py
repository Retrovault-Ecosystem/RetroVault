"""Prepare private, deterministic disk lists for Library Play, never for import.

Only use known local paths discovered by the scanner. In particular do not
forward a user's playlist as a launch command. Some computer cores write
directly to floppy images, so keep those writes in a per-game working copy.
"""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path

from config.paths import data_home
from services.file_guard import directory, read
from services.library.media_formats import OPTICAL, SINGLE_ONLY, SYSTEMS
from services.library.media_sets import MediaSet, safe_path


_FLOPPY_LIMIT = 16 << 20
_SET_LIMIT = 128 << 20


def select(media, anchor, choose=None):
    if not isinstance(media, MediaSet) or Path(anchor) != media.anchor:
        raise ValueError('The selected disc set changed. Refresh the Library.')
    if not media.system and not media.problem and media.choices:
        if not choose:
            raise ValueError('Choose the system for these game files in the Library.')
        key = choose(media)
        if key is None:
            return None
        if key not in media.choices:
            raise ValueError('The selected system does not support this set.')
        media = replace(media, system=key)
    media.verify(for_play=True)
    return media


def _floppy(media, path):
    # DOS uses .img for diskettes. PS1 and PS2 use it for optical images.
    return (path.suffix.lower() not in OPTICAL
            and not (path.suffix.lower() == '.img' and media.system in ('ps1', 'ps2')))


def _copy(folder, name, data):
    # A previous session may have saved progress directly to the disk image.
    # Do not compare against the original, reset it or follow a substituted link.
    if folder.info(name) is None:
        folder.write(name, data, mode=0o600, expected=None)
    elif not folder.read(name, _FLOPPY_LIMIT):
        raise ValueError('The saved working disk is empty. Check ' + str(folder.path / name))


def prepare(media, local_file_id='', *, control=None):
    """Return an absolute RA content path, with no edits to the ROM directory."""
    media.verify(for_play=True)
    origin = media
    if media.packed:
        from services.library.disk_archives import unpack
        media = unpack(media, control=control)
        media.verify(for_play=True)
    if control:
        control.check()
    if len(media.paths) == 1 and not _floppy(media, media.paths[0]):
        return str(media.paths[0])
    # Include the original data fingerprints, never the changed working disk.
    # A different dump with the same title must not inherit writable images.
    digest = sha256()
    def bind(value):
        digest.update(value.encode('utf-8') + b'\0')

    bind('rv-disk-set-v2')
    bind(local_file_id or str(media.anchor))
    bind(media.system)
    floppies = {}
    size = 0
    for index, (source, path) in enumerate(zip(origin.paths, media.paths, strict=True), 1):
        if control:
            control.check()
        # Private extraction paths include timestamps and inode numbers. They
        # cannot own writable progress across a fresh copy of the same archive.
        bind(source.relative_to(origin.anchor.parent).as_posix()
             if source.is_relative_to(origin.anchor.parent) else str(source))
        if _floppy(media, path):
            data = read(path, _FLOPPY_LIMIT, single=False)
            size += len(data)
            if size > _SET_LIMIT:
                raise ValueError('Too much writable disk data for a single game.')
            bind(sha256(data).hexdigest())
            name = path.name if len(media.paths) == 1 else f'Disk {index:02d}' + path.suffix.lower()
            floppies[path] = (name, data)
        elif origin.packed:
            # Read-only entries point at this particular extraction.
            bind(str(path))
    root = data_home() / 'retrovault' / 'disk-sets' / digest.hexdigest()
    if not safe_path(root):
        raise ValueError('The player cannot safely read this Library data folder.')
    # Preserve the first image's basename for players that derive save names
    # from content. SavePolicy still uses the original source and Library ID.
    name = Path(media.member or media.anchor).stem + '.m3u'
    if len(name.encode('utf-8')) > 255:
        name = 'Discs-' + digest.hexdigest()[:16] + '.m3u'
    with directory(root, create=True) as folder:
        entries = []
        for path in media.paths:
            if control:
                control.check()
            if path in floppies:
                filename, data = floppies[path]
                _copy(folder, filename, data)
                entries.append(filename)
            else:
                # Older Genesis Plus GX and PCSX-ReARMed prepend the list
                # directory even to absolute names. Generate relative paths
                # from checked local objects, never trust a playlist's '..'.
                entries.append(os.path.relpath(path, root))
        if origin is not media:
            origin.verify(for_play=True)
        if media.system in SINGLE_ONLY or len(entries) == 1:
            if len(entries) != 1:
                raise ValueError('This player only accepts one file at a time.')
            media.verify(for_play=True)
            return str(root / entries[0])
        data = ('\n'.join(entries) + '\n').encode('utf-8')
        media.verify(for_play=True)
        if folder.info(name) is None:
            folder.write(name, data, expected=None, mode=0o600)
        if folder.read(name, len(data)) != data:
            raise ValueError('The private disk list changed. Check ' + str(root / name))
        folder.check()
    return str(root / name)


def choice_labels(media):
    return {key: SYSTEMS[key].name for key in sorted(media.choices, key=lambda k: SYSTEMS[k].name)}
