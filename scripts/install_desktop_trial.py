#!/usr/bin/python3.14 -IB
"""User-local desktop trial. No downloads, core copies, privileged writes or release changes.

The self-contained launcher bundles this file and its local file guard. The application
and its interpreter are pinned separately so rollback can select either version.
"""
import argparse
from contextlib import ExitStack, contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import io
import secrets
import zipfile


_BASE = Path(__file__).absolute().parents[1]
_MARK = b'RetroVault desktop trial v1\n'
_NAME = 'retrovault-trial'
_PACKAGED = Path(__file__).parent.name == _NAME
if __package__ or _PACKAGED:
    from services import file_guard as guard
else:
    from importlib.util import module_from_spec, spec_from_file_location
    _SPEC = spec_from_file_location('file_guard', _BASE / 'services/file_guard.py')
    guard = module_from_spec(_SPEC)
    _SPEC.loader.exec_module(guard)

_CHECK = """
import inspect, json, sys
if sys.version_info[:2] != (3, 14) or not sys.flags.isolated or not sys.dont_write_bytecode:
    raise RuntimeError('Python 3.14 in isolated mode required')
import yaml
from PyQt6.QtCore import PYQT_VERSION_STR, qVersion
from PyQt6.QtMultimedia import QAudioSink
from PyQt6.QtWidgets import QApplication
sys.path.insert(0, sys.argv[1])
from app import main
from config.paths import RVDB_BUNDLE
from services.rvdb import RVDBService
from services.libretro_runtime import desktop_catalog
from services.emulators import trial_runtime, desktop_player
RVDBService.from_bundle(RVDB_BUNDLE)
for route in getattr(desktop_catalog, 'ROUTES', desktop_catalog.PLATFORMS):
    desktop_catalog.entry(route)
inspect.signature(main).bind(desktop_trial=True)
print(json.dumps([sys.version, PYQT_VERSION_STR, qVersion(), yaml.__version__]))
"""
_RUN = """
import sys
sys.path.insert(0, sys.argv[1])
sys.argv[:] = ['retrovault-trial']
from app import main
raise SystemExit(main(desktop_trial=True))
"""


def _digest(data):
    return sha256(data).hexdigest()


def _json(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode()


def _locations():
    home = Path.home()
    data = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not data.is_absolute():
        data = home / '.local/share'
    launcher = home / '.local/bin' / _NAME
    if not re.fullmatch(r'/[a-zA-Z0-9_./ -]+', str(launcher)):
        raise ValueError('Unsupported desktop launcher path.')
    return data / 'retrovault/desktop-trial', launcher, data / 'applications/retrovault-trial.desktop'


def _desktop(launcher):
    return ('[Desktop Entry]\nType=Application\nName=RetroVault (Desktop Trial)\n'
            f'Exec="{launcher}"\nTerminal=false\nCategories=Game;Emulator;\n').encode()


def _path(path):
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError(f'Use an absolute path without redirects: {path}')
    return path


def _read(path, *, owned=True):
    _path(path)
    with guard.directory(path.parent) as parent:
        info = parent.info(path.name)
        if info is None or owned and (info.st_uid != os.geteuid() or info.st_mode & 0o022):
            raise ValueError(f'Unexpected file ownership: {path}')
        return parent.read(path.name, 32 * 1024**2, expected=info, single=owned)


def _program():
    """An isolated zipapp keeps the launcher independent of the source tree."""
    output = io.BytesIO()
    output.write(b'#!/usr/bin/python3.14 -IB\n')
    with zipfile.ZipFile(output, 'w') as program:
        program.writestr(zipfile.ZipInfo('__main__.py'), _read(Path(__file__).absolute(), owned=False))
        program.writestr(zipfile.ZipInfo('services/__init__.py'), b'')
        program.writestr(zipfile.ZipInfo('services/file_guard.py'), _read(_BASE/'services/file_guard.py', owned=False))
    return output.getvalue()


def _owned(folder, *, private=False):
    info = os.fstat(folder.fd)
    if info.st_uid != os.geteuid() or info.st_mode & (0o077 if private else 0o002):
        raise ValueError(f'Unexpected installation directory: {folder.path}')
    return folder


@contextmanager
def _locked(root, create=False):
    with guard.directory(_path(root), create=create, lock=fcntl.LOCK_EX) as owner:
        _owned(owner, private=True)
        if create and not os.listdir(owner.fd):
            owner.write('owner', _MARK, expected=None)
            if os.listdir(owner.fd) != ['owner']:
                raise guard.Changed('Trial directory changed during setup')
        marker = owner.info('owner')
        if _read(root/'owner') != _MARK:
            raise ValueError('Unrecognized trial directory.')
        with owner.child('versions', create=create) as versions:
            _owned(versions)

            def check():
                owner.check()
                owner.verify('owner', marker)
                versions.check()

            check()
            yield owner, versions, check


def _files(repo):
    """Use the working tree, including the SDK modules absent from the release builder."""
    tracked = subprocess.check_output(
        ['/usr/bin/git', '--no-optional-locks', 'ls-files', '-z', '--', 'config', 'controllers',
         'models', 'services', 'ui', 'data/presentation', 'retrovault'], cwd=repo, timeout=15)
    names = {'app.py', 'config/retroarch.yaml', 'data/rvdb/rvdb.bundle.json',
             'services/libretro_runtime/desktop_catalog.json', 'services/emulators/trial_runtime.py',
             'services/libretro_runtime/desktop_worker.py'}
    for path in filter(None, tracked.decode().split('\0')):
        if path.endswith('.py') or (path.startswith(('data/presentation/', 'retrovault/'))
                and path.endswith(('.json', '.cfg', '.png', '.slang', '.slangp'))):
            names.add(path)
    for module in ('services/libretro_runtime', 'services/emulators'):
        for child in _path(repo / module).iterdir():
            if re.fullmatch(r'(?:__init__|[a-z][a-z0-9_]*)\.py', child.name) and not re.search(
                    r'(^test_|secret|password|private_key|^local_settings)', child.name):
                names.add(f'{module}/{child.name}')
    for name in ('scripts/desktop_trial.py', 'services/file_guard.py'):
        if (repo / name).is_file():
            names.add(name)
    if 'ui/pages/visuals_page.py' in names:
        names.update(f'services/game_catalog/{module}.py' for module in (
            '__init__', 'pins', 'thumbnail_pins', 'platforms', 'readers', 'media', 'build',
            'supplement', 'store', 'sync', 'library', 'browse'))
        names.update({'ui/pages/game_catalog.py', 'services/game_catalog/platform_names.json',
                      'services/game_catalog/fronts.json.gz'})
        names.update({'services/media_paks.py', 'ui/pages/media_paks.py', 'ui/widgets/media_preview.py',
                      'services/emulators/core_manager.py', 'ui/pages/core_manager.py',
                      'services/emulators/on_demand.py', 'services/retroarch/core_download.py',
                      'services/emulators/core_source.py',
                      'ui/widgets/core_download.py',
                      'ui/widgets/browser_filter.py', 'ui/widgets/frame_download.py', 'ui/themes/chevron.svg',
                      'services/emulators/play_setup.py', 'ui/widgets/play_setup.py', 'ui/library/quick_find.py',
                      'services/library/rom_tags.py', 'services/library/import_review.py',
                      'services/library/import_files.py', 'services/library/system_files.py',
                      'services/library/media_formats.py', 'services/library/media_sets.py',
                      'services/emulators/disk_player.py', 'services/library/disk_archives.py',
                      'services/library/arcade_files.json.gz',
                      'ui/library/widgets/import_versions.py',
                      'ui/library/widgets/disk_setup.py',
                      'services/artwork/catalog.py', 'services/artwork/collection.py',
                      'services/artwork/download.py', 'services/artwork/shelf.py',
                      'services/media_catalog.py', 'ui/library/artwork_jobs.py',
                      'services/artwork/provider_index.py', 'services/artwork/provider_types.py',
                      'services/artwork/source_pass.py', 'services/media_sources.py',
                      'services/media_borders.py', 'services/member_packs.py', 'ui/pages/media_sources.py',
                      'services/presentation/system_bezels.py',
                      'retrovault/shaders/retrovault/system-bezels/Classic.slang',
                      'retrovault/neo-geo/classic/RetroVault_Neo_Geo_Classic.png',
                      'retrovault/neo-geo/classic/RetroVault_Neo_Geo_Classic.slangp',
                      'retrovault/arcade/classic/RetroVault_Arcade_Classic.png',
                      'retrovault/arcade/classic/RetroVault_Arcade_Classic.slangp',
                      'ui/widgets/member_session.py',
                      'ui/library/widgets/artwork_viewer.py', 'ui/library/widgets/box_art.py',
                      'ui/pages/artwork.py', 'ui/pages/media_downloads.py',
                      'ui/widgets/media_download.py',
                      'services/retroarch/system_index.py', 'ui/widgets/system_browser.py',
                      'ui/widgets/play_guide.py', 'ui/navigation/workspaces.py', 'ui/pages/media_hub.py',
                      'services/emumovies.py', 'services/media_archive.py',
                      'ui/pages/emumovies.py', 'ui/widgets/emumovies_browser.py',
                      'ui/library/widgets/media_studio.py', 'ui/library/widgets/studio_targets.py',
                      'ui/library/widgets/studio_editors.py', 'ui/library/widgets/studio_assets.py'})
    files = {name: _read(repo / name, owned=False) for name in sorted(names)}
    # The legacy producer bundle can include a machine-specific ROM path.
    # The Library resolves local editions independently from this portable graph.
    bundle = 'data/rvdb/rvdb.bundle.json'
    graph = json.loads(files[bundle])
    for entity in graph['nodes'].values():
        entity.get('metadata', {}).pop('rom_path', None)
    files[bundle] = _json(graph)
    return files


@contextmanager
def _interpreter(python):
    if not python.is_absolute() or not os.access(python, os.X_OK):
        raise ValueError(f'Invalid trial interpreter: {python}')
    resolved = python.resolve(strict=True)
    with guard.directory(resolved.parent) as parent:
        with guard.regular(parent.fd, resolved.name, single=False) as (stream, info):
            digest = guard.fingerprint(stream.fileno(), info.st_size).hex()
            if python.resolve(strict=True) != resolved:
                raise guard.Changed('Trial interpreter mapping changed')
            yield stream.fileno(), digest
        parent.check()


def _dependencies(python, folder, *, expected=None):
    for program in ('bwrap', 'systemctl', 'systemd-run', 'python3.14'):
        if not os.access('/usr/bin/' + program, os.X_OK):
            raise ValueError(f'Missing desktop dependency: {program}')
    with _interpreter(python) as (fd, digest):
        if expected is not None and digest != expected:
            raise ValueError('Desktop dependency identity changed.')
        folder.check()
        probe = subprocess.run([str(python), '-I', '-B', '-c', _CHECK, f'/proc/self/fd/{folder.fd}'], cwd='/',
                               executable=f'/proc/self/fd/{fd}', pass_fds=(fd, folder.fd),
                               text=True, capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    if probe.returncode:
        raise ValueError('Desktop dependency check failed: ' + probe.stderr[-1000:])
    return {'python': str(python), 'sha256': digest, 'versions': json.loads(probe.stdout)}


def _state(root):
    raw = _read(root / 'state.json')
    data = json.loads(raw)
    if (type(data) is not dict or data.keys() != {'current', 'previous', 'launcher'}
            or not all(isinstance(v, str) and re.fullmatch('[a-f0-9]{64}', v)
                       for k, v in data.items() if not (k == 'previous' and v is None))
            or _json(data) != raw):
        raise ValueError('Invalid trial state.')
    return data


def _verify(folder):
    _owned(folder)
    raw = _read(folder.path / 'manifest.json')
    if _digest(raw) != folder.path.name:
        raise ValueError('Trial manifest digest differs.')
    pin = json.loads(raw)
    observed = {}
    allowed = {str(part) for name in pin['files'] for part in Path(name).parents if str(part) != '.'}

    def inspect(parent, name, relative, info):
        if stat.S_ISDIR(info.st_mode):
            if relative not in allowed or info.st_uid != os.geteuid() or info.st_mode & 0o002:
                raise ValueError('Unexpected trial directory')
        elif relative != 'manifest.json':
            with guard.regular(parent, name, expected=info) as (stream, _):
                if info.st_uid != os.geteuid() or info.st_mode & 0o022 or info.st_size > 32 * 1024**2:
                    raise ValueError('Unexpected installed file')
                observed[relative] = guard.fingerprint(stream.fileno(), info.st_size).hex()

    pins = guard.scan(folder.fd, inspect)
    if observed != pin['files'] or folder.read('manifest.json', len(raw)) != raw:
        raise ValueError('Desktop trial inventory changed.')
    python = Path(pin['dependencies']['python'])
    digest = pin['dependencies']['sha256']
    guard.verify_tree(folder.fd, pins)
    if _dependencies(python, folder, expected=digest) != pin['dependencies']:
        raise ValueError('Desktop dependency identity changed.')
    guard.verify_tree(folder.fd, pins)
    folder.check()
    return python, digest, pins


def _entrypoints(launcher, desktop, expected):
    if (not os.access(launcher, os.X_OK) or _digest(_read(launcher)) != expected
            or _read(desktop) != _desktop(launcher)):
        raise ValueError('Desktop trial entry point changed.')


def _candidate(versions, files, python):
    name = '.assembling-' + secrets.token_hex(16)
    with versions.child(name, create=True, exclusive=True) as work:
        pins = guard.populate(work, files)
        try:
            manifest = _json({'files': {path: _digest(data) for path, data in files.items()},
                              'dependencies': _dependencies(python, work)})
            guard.verify_tree(work.fd, pins)
            info = work.write('manifest.json', manifest, expected=None)
            pins.update({'manifest.json': info, '.': os.fstat(work.fd)})
            version = _digest(manifest)
            if versions.info(version) is None:
                work.check()
                guard.verify_tree(work.fd, pins)
                guard.rename(versions.fd, name, versions.fd, version, guard.NOREPLACE)
                guard.require(version, pins['.'], versions.info(version), moved=True)
                guard.verify_tree(work.fd, pins, moved=True)
                versions.check()
                os.fsync(versions.fd)
                return version
        except BaseException as error:
            try:
                if versions.info(name) is not None:
                    guard.remove_tree(versions, name, pins)
            except (OSError, ValueError) as failure:
                error.add_note(f'Retained trial candidate {name}: {failure}')
            raise
        guard.remove_tree(versions, name, pins)
        return version


def _selection(stack, root, launcher, desktop, create=False):
    owner, versions, check = stack.enter_context(_locked(root, create))
    selected = owner.info('state.json')
    state = _state(root) if selected is not None or not create else None
    entries = {}
    for path in (launcher, desktop):
        parent = _owned(stack.enter_context(guard.directory(_path(path.parent), create=create)))
        info = parent.info(path.name)
        if state is None and info is not None:
            raise FileExistsError(f'Existing entry point is not owned by this trial: {path}')
        entries[path] = (parent, info)
    if state:
        _entrypoints(launcher, desktop, state['launcher'])

    def verify(*, except_path=None, state_check=True):
        check()
        if state_check:
            owner.verify('state.json', selected)
        for path, (parent, info) in entries.items():
            parent.check()
            if path != except_path:
                parent.verify(path.name, info)

    verify()
    return owner, versions, selected, state, entries, verify


def install(python=Path('/usr/bin/python3.14')):
    root, launcher, desktop = _locations()
    program = _program()
    with ExitStack() as stack:
        owner, versions, selected, previous, entries, verify = _selection(stack, root, launcher, desktop, True)
        version = _candidate(versions, _files(_BASE), Path(python))
        folder = stack.enter_context(versions.child(version))
        _, _, pins = _verify(folder)

        def ready(except_path=None, state_check=True):
            verify(except_path=except_path, state_check=state_check)
            folder.check()
            guard.verify_tree(folder.fd, pins)

        changes = []
        try:
            for path, data in ((launcher, program), (desktop, _desktop(launcher))):
                parent, before = entries[path]
                if before is not None and (path == desktop or previous['launcher'] == _digest(program)):
                    continue
                prior = _read(path) if before is not None else None
                info = parent.write(path.name, data, mode=0o700 if path == launcher else 0o600,
                                    expected=before, check=lambda: ready(except_path=path))
                changes.append((parent, path.name, info, prior))
                entries[path] = (parent, info)
            _entrypoints(launcher, desktop, _digest(program))
            old_version = previous and previous['current']
            state = {'current': version, 'launcher': _digest(program),
                     'previous': previous['previous'] if old_version == version else old_version}
            owner.write('state.json', _json(state), expected=selected, check=lambda: ready(state_check=False))
        except BaseException as error:
            for parent, name, published, prior in reversed(changes):
                try:
                    owner.verify('state.json', selected)
                    parent.check()
                    if prior is None:
                        with guard.detached(parent.fd, name, published) as (temporary, moved):
                            parent.verify(temporary, moved)
                            os.unlink(temporary, dir_fd=parent.fd)
                        os.fsync(parent.fd)
                    else:
                        parent.write(name, prior, mode=0o700, expected=published)
                except (ValueError, OSError) as cleanup:
                    error.add_note(f'Trial entry point needs review: {name}: {cleanup}')
            raise
        if _state(root) != state:
            raise ValueError('Trial activation failed readback.')
        return state


def active(*, rollback=False, launch=False):
    root, launcher, desktop = _locations()
    with ExitStack() as stack:
        owner, versions, selected, state, _, verify = _selection(stack, root, launcher, desktop)
        wanted = state['previous'] if rollback else state['current']
        if not wanted:
            raise ValueError('No previous desktop trial to restore.')
        folder = stack.enter_context(versions.child(wanted))
        python, digest, pins = _verify(folder)

        def check():
            verify(state_check=not rollback)
            folder.check()
            guard.verify_tree(folder.fd, pins)

        check()
        if rollback:
            state.update(current=wanted, previous=None)
            owner.write('state.json', _json(state), expected=selected, check=check)
            if _state(root) != state:
                raise ValueError('Trial rollback failed readback.')
        if launch:
            with _interpreter(python) as (fd, observed):
                if observed != digest:
                    raise ValueError('Desktop dependency identity changed.')
                check()
                os.fchdir(folder.fd)
                os.execve(fd, [str(python), '-I', '-B', '-c', _RUN, str(folder.path)], dict(os.environ))
        return state


def main():
    if _PACKAGED:
        if len(sys.argv) != 1:
            raise ValueError('The desktop launcher does not accept arguments.')
        return active(launch=True)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('install').add_argument('--python', type=Path, default=Path('/usr/bin/python3.14'))
    commands.add_parser('verify')
    commands.add_parser('rollback')
    args = parser.parse_args()
    result = install(args.python) if args.action == 'install' else active(rollback=args.action == 'rollback')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f'Desktop trial: {exc}') from exc
