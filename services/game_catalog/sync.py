"""User-initiated metadata updates. No artwork, launchers, cores or game content."""
from http.client import HTTPSConnection
from pathlib import Path
import shutil
import tempfile
from time import monotonic
from urllib.parse import quote, urlsplit

from services import file_guard
from .build import compile_index
from .pins import DATABASES, REVISION
from .readers import MAX_ARCHIVE, blob_id
from .store import home, publish, snapshot
from .supplement import MAME, MOBILE, SOFTWARE

METADATA = 'https://gamesdb.launchbox-app.com/Metadata.zip'
RESERVE = 512 * 1024**2


def _metadata(url, maximum, check):
    """A fixed HTTPS origin, no cookies, credentials, redirects or fallback mirrors."""
    parts = urlsplit(url)
    if not (url == METADATA or (parts.scheme == 'https' and parts.netloc == 'raw.githubusercontent.com'
                                and parts.path.startswith(('/libretro/libretro-database/', '/mamedev/mame/'))
                                and not parts.query and not parts.fragment and '..' not in parts.path)):
        raise ValueError('Unexpected metadata source.')
    connection = HTTPSConnection(parts.hostname, timeout=12)
    try:
        check()
        until = monotonic() + 300
        connection.request('GET', parts.path, headers={'User-Agent': 'RetroVault-Metadata/1',
                                                      'Accept-Encoding': 'identity'})
        reply = connection.getresponse()
        if reply.status != 200:
            raise ValueError(f'The metadata source returned HTTP {reply.status}.')
        size = reply.getheader('Content-Length')
        if size and (not size.isdigit() or not 0 < int(size) <= maximum):
            raise ValueError('Unexpected metadata size.')
        data = bytearray()
        while True:
            check()
            if monotonic() > until:
                raise ValueError('The metadata transfer timed out.')
            piece = reply.read(min(256 << 10, maximum + 1 - len(data)))
            if not piece:
                break
            data.extend(piece)
            if len(data) > maximum:
                raise ValueError('Game directory exceeded the download limit.')
        if not data or (size and len(data) != int(size)):
            raise ValueError('Incomplete game directory transfer.')
        return data
    finally:
        connection.close()


def pinned_files():
    base = 'https://raw.githubusercontent.com/'
    for title, (size, blob) in DATABASES.items():
        name = title + '.rdb'
        yield 'rdb', name, size, blob, base + f'libretro/libretro-database/{REVISION}/rdb/' + quote(name)
    for title, (_, size, blob) in SOFTWARE.items():
        name = title + '.xml'
        yield 'mame', name, size, blob, base + f'mamedev/mame/{MAME}/hash/' + quote(name)
    for title, (_, size, blob) in MOBILE.items():
        name = title + '.dat'
        yield 'lists', name, size, blob, base + f'libretro/libretro-database/{REVISION}/metadat/no-intro/' + quote(name)


def _pinned(sources, folder, name, size, digest, get, check):
    # Read a previously verified snapshot first. Never silently replace damaged inputs.
    with file_guard.directory(sources / folder, create=True) as root:
        saved = root.info(name)
        if saved:
            data = root.read(name, limit=size, expected=saved)
        else:
            data = get()
        if len(data) != size or blob_id(data) != digest:
            raise ValueError(f'{name} did not match the trusted system list.')
        if not saved:
            root.write(name, data, expected=None, check=check)


def synchronize(report, check, *, folder=None, seed=None, transfer=_metadata):
    """Install or refresh locally. A failed refresh never replaces the active catalog."""
    folder = folder or home()
    expected = snapshot(folder)
    sources = folder / 'sources'
    with file_guard.directory(sources, create=True):
        if shutil.disk_usage(folder).free < RESERVE + (2 << 30):
            raise ValueError('Free at least 2.5 GB before updating the game catalog.')
    jobs = tuple(pinned_files())
    for number, (section, name, size, blob, url) in enumerate(jobs, 1):
        check()
        report(f'Checking system metadata · {number} of {len(jobs)}')
        def read():
            if seed:
                return file_guard.read(seed / section / name, limit=size)
            return transfer(url, size, check)
        _pinned(sources, section, name, size, blob, read, check)
    report('Reading game names and cover references…')
    data = file_guard.read(seed / 'Metadata.zip', limit=MAX_ARCHIVE) if seed else transfer(METADATA, MAX_ARCHIVE, check)
    with tempfile.TemporaryDirectory(dir=folder, prefix='.build-') as temp:
        work = Path(temp)
        (work / 'Metadata.zip').write_bytes(data)
        del data
        for name in ('rdb', 'mame', 'lists'):
            directory = sources / name
            if directory.exists():
                with file_guard.directory(directory):
                    (work / name).symlink_to(directory, target_is_directory=True)
        def progress(message):
            check()
            report(message)
        target = work / 'catalog.sqlite'
        info = compile_index(target, work, progress)
        stats = info['stats']
        if (stats['directory records'] < 150000 or stats['image references'] < 700000
                or stats['listings'] < 250000 or stats['covers'] < 95000
                or stats.get('unusable directory records', 0) > stats['directory records'] // 100):
            raise ValueError('Unexpectedly small or invalid source. Previous catalog kept.')
        report('Saving the verified catalog…')
        publish(target, expected, folder=folder, check=check)
        return info
