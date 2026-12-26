"""Read one selected cartridge from a local 7z without extracting files to disk."""
from hashlib import sha256
import os
from pathlib import PurePosixPath
import re
import selectors
import subprocess
from time import monotonic_ns
from zlib import crc32

from services.libretro_runtime.core_profiles import profile_for_route
from services.libretro_runtime.core_selection import ResolvedContent, _member_path
from services.libretro_runtime.launch_boundary import canonical
from services.libretro_runtime.linux_backing_store import _open_regular_source, _source_identity
from services.libretro_runtime.models import Limits


_ROM_LIMIT = Limits().rom_bytes
_MAX_LIST = 4 * 1024 * 1024
_MAX_SOURCE = 128 * 1024 * 1024
_SECOND = 1_000_000_000


def _read(fd, args, limit, deadline):
    """Bound both output and elapsed time. Only the pinned archive is mounted."""
    cmd = [
        '/usr/bin/bwrap', '--die-with-parent', '--unshare-user', '--unshare-ipc',
        '--unshare-pid', '--unshare-net', '--unshare-uts', '--unshare-cgroup',
        '--disable-userns', '--new-session', '--cap-drop', 'ALL', '--clearenv',
        '--setenv', 'LANG', 'C.UTF-8', '--ro-bind', '/usr/lib', '/usr/lib',
        '--ro-bind', '/usr/lib64', '/usr/lib64', '--symlink', 'usr/lib', '/lib',
        '--symlink', 'usr/lib64', '/lib64', '--ro-bind', '/usr/bin/prlimit', '/limit',
        '--ro-bind', f'/proc/self/fd/{fd}', '/game.7z', '--remount-ro', '/',
        '--', '/limit', '--core=0', '--cpu=5', '--as=536870912', '--',
        '/usr/lib/7zip/7z', *args, '-t7z', '-spd', '-ssc', '-r-', '-mmt=1',
        '-bd', '-sccUTF-8', '--', '/game.7z',
    ]
    end = monotonic_ns() + 6 * _SECOND
    if deadline is not None:
        end = min(end, deadline)

    def remaining():
        seconds = (end - monotonic_ns()) / _SECOND
        if seconds <= 0:
            raise TimeoutError('Reading the selected 7z cartridge timed out.')
        return seconds

    remaining()
    process = subprocess.Popen(cmd, pass_fds=(fd,), env={}, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        data = bytearray()
        with selectors.DefaultSelector() as poll:
            poll.register(process.stdout, selectors.EVENT_READ)
            while poll.select(remaining()):
                block = os.read(process.stdout.fileno(), min(65536, limit + 1 - len(data)))
                if not block:
                    break
                data.extend(block)
                if len(data) > limit:
                    raise ValueError('7z output exceeds the selected cartridge or listing size.')
            else:
                raise TimeoutError('Reading the selected 7z cartridge timed out.')
        if process.wait(timeout=remaining()):
            raise ValueError('Unable to read this archive. Check 7-Zip or use a loose cartridge file.')
        remaining()
        return bytes(data)
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError('Reading the selected 7z cartridge timed out.') from exc
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError('Could not confirm archive reader shutdown.') from exc


def _entries(raw, suffixes):
    """Accept only unambiguous regular files with an exact size and CRC."""
    members = {}
    disc = False
    seen = set()
    for record in raw.decode('utf-8').strip('\n').split('\n\n'):
        fields = {}
        for line in record.split('\n'):
            key, sep, value = line.partition(' = ')
            if not sep or key in fields:
                raise ValueError('Malformed 7z member listing.')
            fields[key] = value
        name = fields.get('Path', '')
        if name in seen or len(seen) >= 8192:
            raise ValueError('Duplicate or excessive 7z entries.')
        seen.add(name)
        if PurePosixPath(name).suffix.lower() in {'.cue', '.gdi', '.ccd', '.mds'}:
            disc = True
        if PurePosixPath(name).suffix.lower() not in suffixes:
            continue
        _member_path(name)
        attributes = fields.get('Attributes', '')
        if (fields.get('Encrypted') != '-' or fields.get('Folder', '-') != '-'
                or 'Symbolic Link' in fields or 'Hard Link' in fields
                or not re.fullmatch(r'[A-Z_]*?(?: -[rwxStTs-]{9})?', attributes)
                or 'D' in attributes.partition(' ')[0]):
            continue
        size, crc = fields.get('Size', ''), fields.get('CRC', '')
        if (re.fullmatch('[0-9]{1,9}', size) and 0 < int(size) <= _ROM_LIMIT
                and re.fullmatch('[0-9A-Fa-f]{8}', crc)):
            members[name] = (int(size), int(crc, 16))
    if disc:
        members = {name: item for name, item in members.items() if not name.casefold().endswith('.bin')}
    if not members:
        raise ValueError('This 7z has no compatible unencrypted cartridge within the 16 MiB limit.')
    return members


def _selected(source, platform, *, choose=None, expected=None, deadline=None):
    if not canonical(source) or PurePosixPath(source).suffix.lower() != '.7z':
        raise ValueError('Expected a local 7z archive.')
    suffixes = profile_for_route(platform).content_suffixes
    with _open_regular_source(source) as (fd, before):
        if not 0 < before.st_size <= _MAX_SOURCE:
            raise ValueError('7z archive must be nonempty and at most 128 MiB.')
        listing = _read(fd, ['l', '-ba', '-slt'], _MAX_LIST, deadline)
        members = _entries(listing, suffixes)
        name = expected if choose is None else choose(source, members=tuple(members))
        if name is None and choose is not None:
            return None
        if type(name) is not str or name not in members:
            raise ValueError('The selected cartridge is missing from this archive.')
        size, crc = members[name]
        # The user's time in the chooser is outside the worker startup budget.
        data = _read(fd, ['x', '-so', '-i!' + name], size, deadline)
        if (len(data) != size or crc32(data) != crc
                or _source_identity(os.fstat(fd)) != _source_identity(before)):
            raise ValueError('The selected archive or its cartridge changed while reading.')
        return name, data


def genesis_bin_member(source, name):
    """Bounded scan hint for an ambiguous member. Admission still reopens it."""
    from services.libretro_runtime.cartridge_formats import genesis_cartridge
    from .models import GENESIS

    if not name.casefold().endswith('.bin'):
        return False
    _, data = _selected(source, GENESIS, expected=name)
    return genesis_cartridge(data[:512], len(data))


def scan_member(source, name, platform):
    """Read one member through the bounded reader for identification only."""
    _, data = _selected(source, platform, expected=name)
    return data


def mega_duck_member(source, name):
    from services.libretro_runtime.cartridge_formats import mega_duck_cartridge
    from .models import MEGA_DUCK

    if not name.casefold().endswith('.bin'):
        return False
    _, data = _selected(source, MEGA_DUCK, expected=name)
    return mega_duck_cartridge(data[:512], len(data))


def resolve_archive(source, platform, choose):
    result = _selected(source, platform, choose=choose)
    if result is None:
        return None
    name, data = result
    # This is a stable logical path for candidate identity and recovery only.
    # Admission re-reads the exact member, never opens a fabricated disk path.
    return ResolvedContent(source, name, source + '/' + name, sha256(data).hexdigest())


def verified_member(candidate, deadline_ns):
    content = candidate.content
    name, data = _selected(content.source_path, candidate.route,
                           expected=content.archive_member, deadline=deadline_ns)
    if (content.path != content.source_path + '/' + name
            or sha256(data).hexdigest() != content.sha256):
        raise ValueError('The archive cartridge changed before admission.')
    return data
